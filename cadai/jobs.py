"""Job lifecycle: plan -> validate -> rules -> preview -> backend -> receipts -> log.

One job is one folder under ``jobs/``. Everything needed to explain what
happened lives there: the request, the spec, the plan handed to the CAD
program, receipts, the preview and the log. Successful jobs are also indexed
into the historical store, so the office's own drawings become the retrieval
context for later prompts.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import threading
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping
from uuid import uuid4

from .backends import Artifact, BackendError, RenderContext, build_backend
from .geometry import bbox, compile_spec, counts
from .knowledge import RuleReport, apply_rules, load_rules
from .learned import LearnedRules
from .netguard import OfflineViolation
from .coverage import audit as audit_coverage
from .requirements import split_items, states_geometry
from .coverage import summary as coverage_summary
from .planner import PlannerCancelled, PlannerError, PlannerPipeline, build_planner
from .planner.repair import complete as repair_plan
from .retrieval import ProjectRecord, open_store
from .runlog import RunLog
from .specification import Spec, SpecError

STATES = ("planned", "running", "succeeded", "partial", "cancelled", "failed")
# Planners that lay a sheet out from the text alone: they read numbers, not
# intent, so a request that states no coordinates cannot go to them.
NO_MODEL_PLANNERS = ("rule_based", "rules", "offline")
ROUTE_LABELS = {"requirement_executor": "deterministic", "rule_based": "deterministic",
                "ollama": "local_model", "openai_compatible": "local_model",
                "supplied_spec": "supplied spec"}


def route_request(request: "JobRequest", config) -> dict:
    """Which planner draws this request, and what happens if it cannot.

    The router used to key on one question: does the prompt contain an
    enumerated item? That answers "can the requirement executor read this", and
    it says nothing about "can anything here be laid out from numbers". A prose
    request with no coordinate in it was handed to the parser that reads
    numbers, which drew what it could and left the rest looking like a pile of
    lines.

    A numbered request is the engineer saying "execute these items", so it keeps
    its old path: the requirement executor, or a named failure with the item
    that could not be read. A request that states no geometry at all and is not
    numbered has no such path: the no-model parser is tried once, and when it
    cannot read the request the app sends it to the local model itself and says
    so on the card, instead of leaving the engineer to move a dropdown.
    """
    planner = (request.planner or config.get("planner.default", "rule_based")).strip().lower()
    numbered = bool(split_items(request.prompt))
    geometry = states_geometry(request.prompt)
    decision = {"planner": planner, "numbered": numbered, "geometry": geometry,
                "detect_numbered": True, "fallback_model": "", "hint": "", "model_items": 0}
    if numbered:
        # A numbered request is not all-or-nothing any more. Items that state
        # their own geometry are drawn from their numbers; the ones that state an
        # intention are handed to the local model, and the card names both. A
        # request with no model tag keeps the old, fast, named failure.
        from .auto import drawable_ops, items_of
        pending = [item for item in items_of(request.prompt)
                   if not drawable_ops(item["text"], item["index"])[0]]
        decision["model_items"] = len(pending)
        model = (request.model or config.get("project.model") or "").strip()
        if pending and model:
            decision["fallback_model"] = model
            decision["structure"] = True
        elif pending and not model:
            decision["hint"] = (
                f" {len(pending)} of these numbered item(s) state no geometry, and no local model tag is set: "
                "give each of them its own numbers, or type a model tag from `ollama list` in Draw.")
        return decision
    if geometry:
        return decision
    if planner in ("ollama", "openai_compatible", "openai-compatible", "local_http"):
        # A prose brief still goes through Auto even when the engineer picked a
        # model planner: Auto uses that same model, but asks it for the elements
        # and their connections instead of coordinates it cannot produce.
        model = (request.model or config.get("project.model") or "").strip()
        if model:
            decision.update(planner="auto", fallback_model=model, structure=True)
        return decision
    if planner not in NO_MODEL_PLANNERS:
        return decision
    model = (request.model or config.get("project.model") or "").strip()
    decision["fallback_model"] = model
    if model:
        # A prose request with a model tag goes to Auto, which asks the model for
        # the elements and computes the placement here. Handing it to a planner
        # that wants coordinates is what produced 920 x 192 mm plans from a 7B
        # model: it cannot place anything, and the gate then rejects the result.
        decision["planner"] = "auto"
        decision["structure"] = True
        return decision
    if not model:
        decision["hint"] = (
            " This request states no coordinates, so the no-model parser cannot lay it out, and no local "
            "model tag is set either: type a model tag from `ollama list` in Draw, or give each item its "
            "own geometry, for example: rectangle 90x60 at (30,300).")
    return decision


class JobCancelled(RuntimeError):
    """The engineer stopped this run. Not a failure and not a timeout."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


@dataclass
class JobRequest:
    prompt: str = ""
    spec: Mapping[str, Any] | None = None
    units: str = "unitless"
    sheet: Mapping[str, Any] | None = None
    backend: str = ""
    planner: str = ""
    model: str = ""
    title: str = ""
    dry_run: bool = False
    meta: dict = field(default_factory=dict)
    # A per-request deadline in seconds for the local model. 0 means "use
    # planner.timeout". Raising it is the remedy for a slow run, so it has to be
    # reachable from the page and from a job, not only from the config file.
    timeout: int = 0
    # A request that continues an existing job says so; the card then shows
    # "edit of ..." instead of "new", and the base job is recorded, not changed.
    base_job_id: str = ""
    # Higher runs first when several are waiting; the pool drains by priority.
    priority: int = 0

    @staticmethod
    def coerce(raw: "JobRequest | Mapping[str, Any]") -> "JobRequest":
        if isinstance(raw, JobRequest):
            return raw
        if not isinstance(raw, Mapping):
            raise ValueError("job request must be an object")
        known = {field.name for field in JobRequest.__dataclass_fields__.values()}
        unknown = sorted(set(raw) - known)
        if unknown:
            raise ValueError(f"unknown job fields: {', '.join(unknown)}")
        return JobRequest(**dict(raw))


class JobManager:
    def __init__(self, config, *, log: RunLog | None = None, store=None, rules: Mapping[str, Any] | None = None,
                 library: Mapping[str, Any] | None = None, planner=None, backend=None) -> None:
        self.config = config
        self.jobs_root = Path(config.get("paths.jobs"))
        self.jobs_root.mkdir(parents=True, exist_ok=True)
        self.log = log or RunLog(config.get("paths.logs"), jobs_root=self.jobs_root,
                                 max_bytes=int(config.get("logging.max_bytes", 8 * 1024 * 1024)))
        self.log.set_jobs_root(self.jobs_root)
        rules_path = config.get("paths.rules")
        self.rules = dict(rules) if rules is not None else load_rules(rules_path if rules_path and Path(rules_path).exists() else None)
        learned_path = config.get("paths.learned") or str(self.jobs_root.parent / "learned-rules.json")
        self.learned = LearnedRules(learned_path)
        self.library = dict(library or {})
        self.include_content = bool(config.get("logging.include_content", False))
        self._lock = threading.Lock()
        self._cancel: dict[str, threading.Event] = {}
        self._pool = None
        self._planner_override = planner
        self._backend_override = backend
        self.store = store
        self._store_error: str | None = None
        if self.store is None:
            try:
                self.store = open_store(config.get("paths.storage") or "memory://")
            except OfflineViolation as exc:
                self._store_error = str(exc)
                self.log.event("retrieval", f"historical store unavailable: {exc}", level="warning")
        self.log.event("startup", "job manager ready", backend_default=config.get("backend.default"),
                       planner_default=config.get("planner.default"), storage=self.store.stats() if self.store else None)

    # -- helpers -------------------------------------------------------
    def _new_job_id(self) -> str:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        return f"job-{stamp}-{uuid4().hex[:6]}"

    def _write_status(self, job_dir: Path, status: dict) -> None:
        status["updated_at"] = _now()
        if status.get("finished_at"):
            status.setdefault("queue", {}).update(state="finished", finished_at=status["finished_at"])
        temp = job_dir / "status.json.tmp"
        temp.write_text(json.dumps(status, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temp.replace(job_dir / "status.json")

    def _planner_for(self, name: str, model: str, timeout: int = 0):
        if self._planner_override is not None:
            if isinstance(self._planner_override, Mapping):
                chosen = self._planner_override.get((name or "").strip().lower())
                if chosen is not None:
                    return chosen
            else:
                return self._planner_override
        planner = build_planner(name or self.config.get("planner.default", "rule_based"), self.config)
        if model and hasattr(planner, "model"):
            planner.model = model
        if timeout and hasattr(planner, "timeout"):
            planner.timeout = max(5, min(1800, int(timeout)))
        if timeout and hasattr(planner, "structure_timeout"):
            # A deadline typed on the request covers the model phase of a mixed
            # request too: each item gets that long, the phase three times that.
            planner.structure_timeout = max(5, min(1800, int(timeout)))
            planner.structure_budget = max(5, 3 * min(1800, int(timeout)))
        return planner

    def _backend_for(self, name: str):
        if self._backend_override is not None:
            return self._backend_override
        return build_backend(name or self.config.get("backend.default", "svg"), self.config)

    def _log_prompt(self, job_id: str, prompt: str) -> None:
        if not prompt:
            return
        digest = hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:16]
        if self.include_content:
            self.log.event("plan", "request received", job_id=job_id, chars=len(prompt), prompt=prompt)
        else:
            self.log.event("plan", "request received", job_id=job_id, chars=len(prompt), prompt_sha256=digest,
                           note="prompt text is not logged by default")

    # -- reading -------------------------------------------------------
    def get(self, job_id: str) -> dict | None:
        job_dir = self.jobs_root / job_id
        status_path = job_dir / "status.json"
        if not status_path.exists():
            return None
        try:
            return json.loads(status_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return None

    def list(self, limit: int = 20) -> list[dict]:
        if not self.jobs_root.is_dir():
            return []
        entries = sorted((path for path in self.jobs_root.iterdir() if path.is_dir()), reverse=True)
        return [status for status in (self.get(path.name) for path in entries[: max(1, int(limit))]) if status]

    def delete(self, job_id: str) -> dict:
        """Delete a job's folder and everything in it, on purpose and out loud."""
        status = self.get(job_id)
        if status is None:
            return {"deleted": False, "job_id": job_id, "reason": "no such job"}
        if status.get("state") in ("queued", "running"):
            return {"deleted": False, "job_id": job_id,
                    "reason": "this job is still running; cancel it first, then delete"}
        job_dir = (self.jobs_root / job_id).resolve()
        if self.jobs_root.resolve() not in job_dir.parents:
            return {"deleted": False, "job_id": job_id, "reason": "that folder is not inside the jobs folder"}
        removed = []
        if job_dir.is_dir():
            for path in sorted(job_dir.rglob("*"), reverse=True):
                removed.append(path.name)
            shutil.rmtree(job_dir)
        self.log.event("job", "job deleted", job_id=job_id, files=len(removed),
                       artifact=bool(status.get("artifact")))
        return {"deleted": True, "job_id": job_id, "files_removed": len(removed),
                "artifact_removed": bool(status.get("artifact")),
                "reason": "the job folder and its artifact were deleted"}

    def artifact(self, job_id: str) -> Path | None:
        status = self.get(job_id)
        if not status or not status.get("artifact"):
            return None
        path = self.jobs_root / job_id / status["artifact"]["name"]
        return path if path.is_file() else None

    def preview(self, job_id: str) -> Path | None:
        path = self.jobs_root / job_id / "preview.svg"
        return path if path.is_file() else None

    # -- writing -------------------------------------------------------
    def resource_for(self, request: "JobRequest") -> str:
        """Which scarce thing this job needs: the V8i app, the local model, or nothing."""
        backend = (request.backend or self.config.get("backend.default", "svg")).strip().lower()
        planner = (request.planner or self.config.get("planner.default", "rule_based")).strip().lower()
        if backend in ("microstation_v8i", "v8i", "microstation", "microstation-v8i"):
            return "v8i"
        routed = route_request(request, self.config)
        if routed["planner"] == "auto":
            return "ollama" if str(request.model or self.config.get("project.model") or "").strip() else "local"
        if routed["planner"] == "ollama":
            return "ollama"
        if routed["numbered"] and routed["geometry"]:
            return "local"
        return "local"

    def cancel_event(self, job_id: str) -> threading.Event:
        with self._lock:
            return self._cancel.setdefault(job_id, threading.Event())

    def cancel(self, job_id: str) -> dict:
        """Stop a run on purpose. The slot is released, and the artifact state is stated."""
        status = self.get(job_id)
        if status is None:
            return {"cancelled": False, "job_id": job_id, "reason": "no such job"}
        if status.get("state") not in ("queued", "running"):
            return {"cancelled": False, "job_id": job_id,
                    "reason": f"the job already finished as {status.get('state')}"}
        self.cancel_event(job_id).set()
        pool_note = {}
        if self._pool is not None:
            pool_note = self._pool.cancel(job_id)
        job_dir = self.jobs_root / job_id
        if pool_note.get("state") == "queued":
            status.update(state="cancelled", stage="cancelled", finished_at=_now(),
                          error="cancelled before it started; nothing was drawn")
            status.setdefault("progress", {})
            status["progress"].update(label="cancelled before it started")
            self._write_status(job_dir, status)
        self.log.event("job", "cancel requested", job_id=job_id, detail=pool_note.get("reason", ""))
        return {"cancelled": True, "job_id": job_id, "state": pool_note.get("state", "running"),
                "reason": pool_note.get("reason") or "the run stops at its next stage"}

    def create(self, request: "JobRequest") -> tuple[str, Path, dict]:
        """Make the job folder and a queued status, without running anything."""
        with self._lock:
            job_id = self._new_job_id()
        job_dir = self.jobs_root / job_id
        job_dir.mkdir(parents=True, exist_ok=False)
        started = _now()
        backend_name = (request.backend or self.config.get("backend.default", "svg")).strip().lower()
        routed = route_request(request, self.config)
        planner_name = routed["planner"]
        status: dict[str, Any] = {
            "job_id": job_id,
            "state": "queued",
            "stage": "queued",
            "intent": "edit" if request.base_job_id else "new",
            "edits": request.base_job_id or None,
            "priority": int(request.priority or 0),
            "queue": {"resource": self.resource_for(request), "state": "queued", "queued_at": started,
                      "reason": "queued"},
            "progress": {"percent": 0, "label": "queued", "ceiling": 95},
            "backend": backend_name,
            "planner": planner_name,
            "model": routed.get("model") or request.model or None,
            "route": {"numbered": routed["numbered"], "geometry": routed["geometry"],
                      "detect_numbered": routed["detect_numbered"],
                      "fallback_model": routed["fallback_model"], "hint": routed["hint"],
                      "model_items": routed.get("model_items", 0)},
            "route_note": "",
            "planner_timeout": int(request.timeout) if request.timeout else None,
            "units": request.units,
            "title": request.title or "",
            "created_at": started,
            "finished_at": None,
            "artifact": None,
            "preview": None,
            "spec_summary": None,
            "rules": None,
            "notes": [],
            "context_used": [],
            "error": None,
            "stages": [],
        }
        self._write_status(job_dir, status)
        self.log.event("job", "job created", job_id=job_id, backend=backend_name, planner=planner_name,
                       units=request.units, dry_run=request.dry_run)
        self._log_prompt(job_id, request.prompt)
        return job_id, job_dir, status

    def apply_learned_rules(self) -> dict:
        """Fold feedback rules into the rule set this job is drawn under.

        Later feedback wins, and the merge happens before the job is created so
        every planner, the gate and the writer read one rule set.
        """
        overrides = self.learned.overrides()
        if overrides:
            self.rules.update(overrides)
        return overrides

    def submit_async(self, raw: "JobRequest | Mapping[str, Any]", pool: Any) -> dict:
        self._pool = pool
        """Queue the job and return its queued status immediately."""
        request = JobRequest.coerce(raw)
        self.apply_learned_rules()
        job_id, job_dir, status = self.create(request)
        pool.submit(job_id, lambda: self.run_job(job_id, job_dir, request, status),
                    resource=self.resource_for(request),
                    on_start=lambda: self._mark_running(job_dir, status),
                    priority=int(request.priority or 0))
        # The worker may start at once; the caller still gets the queued snapshot.
        return dict(status, state="queued", stage="queued", queue=dict(status.get("queue") or {}))

    def _mark_running(self, job_dir: Path, status: dict) -> None:
        status["state"] = "running"
        status["stage"] = "created"
        status.setdefault("queue", {})["state"] = "running"
        status["queue"]["started_at"] = _now()
        self._write_status(job_dir, status)

    def submit(self, raw: "JobRequest | Mapping[str, Any]") -> dict:
        """Run one job to completion on this thread (the command line path)."""
        request = JobRequest.coerce(raw)
        self.apply_learned_rules()
        job_id, job_dir, status = self.create(request)
        status["state"] = "running"
        status["queue"]["state"] = "running"
        status["queue"]["started_at"] = _now()
        self._write_status(job_dir, status)
        return self.run_job(job_id, job_dir, request, status)

    def _write_steps(self, job_dir: Path, status: dict, requirement_rows: list[dict] | None = None) -> None:
        """One step list for every job, whichever planner drew it.

        A job that drew from requirements lists them, one row each. A job that
        went to a model has no requirement rows and used to show an empty card:
        it lists the stages it actually ran, each with the route that ran it and
        its own state, so both paths read the same way.
        """
        rows = list(requirement_rows or [])
        if not rows:
            actual = ROUTE_LABELS.get((status.get("spec_summary") or {}).get("planner"), "not recorded")
            for row in status.get("stages") or []:
                name = str(row.get("stage") or "")
                detail = str(row.get("detail") or "")
                rows.append({"id": f"stage:{name}", "item": None,
                             "title": f"{name}: {detail}".strip(": "),
                             "state": "done", "route": row.get("route") or actual, "reason": ""})
            if rows and status.get("state") in ("failed", "cancelled"):
                rows[-1]["state"] = status["state"]
                rows[-1]["reason"] = str(status.get("error") or "")[:200]
        if not rows and status.get("state") == "failed":
            rows.append({"id": "stage:route", "item": None,
                         "title": "route: no planner could lay this request out",
                         "state": "failed", "route": "not run",
                         "reason": str(status.get("error") or "")[:200]})
        if rows:
            status["subtasks"] = rows
            (job_dir / "subtasks.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2) + "\n",
                                                  encoding="utf-8")

    def run_job(self, job_id: str, job_dir: Path, request: "JobRequest", status: dict) -> dict:
        backend_name = status["backend"]
        planner_name = status["planner"]

        # Progress is work done, not a stage index. A job that routes item by item
        # reports items drawn out of items; anything else counts the steps it has
        # actually taken and holds at 95 until the artifact exists.
        steps_taken = {"count": 0}

        def stage(name: str, detail: str = "", **fields: Any) -> None:
            if self.cancel_event(job_id).is_set():
                raise JobCancelled("cancelled")
            status["stage"] = name
            steps_taken["count"] += 1
            if not (status.get("progress") or {}).get("total"):
                percent = min(95, 10 + 25 * (steps_taken["count"] - 1))
                status["progress"] = {"percent": percent, "label": detail or name, "ceiling": 95}
            status["stages"].append({"stage": name, "at": _now(), "detail": detail,
                                     "route": ROUTE_LABELS.get(status.get("planner"), "not recorded")})
            self._write_status(job_dir, status)
            self.log.event("stage", detail or name, job_id=job_id, **fields)

        requirement_rows: list[dict] = []
        try:
            request_payload = {
                "timeout": request.timeout,
                "prompt": request.prompt,
                "units": request.units,
                "sheet": dict(request.sheet) if request.sheet else None,
                "backend": backend_name,
                "planner": planner_name,
                "model": request.model or None,
                "title": request.title,
                "dry_run": request.dry_run,
                "meta": dict(request.meta),
                "spec_supplied": request.spec is not None,
            }
            (job_dir / "request.json").write_text(json.dumps(request_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

            backend = self._backend_for(backend_name)
            capabilities = sorted(getattr(backend, "capabilities", ()))

            if request.spec is not None:
                stage("validate", "validating the supplied spec")
                spec = Spec.from_dict(dict(request.spec), max_operations=int(self.rules.get("max_operations", 500)))
                if spec.units == "unitless" and request.units != "unitless":
                    spec = spec.with_units(request.units)
                spec, rules_report = apply_rules(spec, self.rules)
                if not rules_report.ok:
                    raise SpecError("; ".join(rules_report.errors))
                primitives = compile_spec(spec, library=self.library)
                plan_summary = {"planner": "supplied_spec", "model": None, "attempts": 0, "units": spec.units,
                                "operations": spec.kinds(), "op_count": spec.op_count, "notes": [],
                                "rules": rules_report.to_dict(), "context_used": []}
            else:
                route = dict(status.get("route") or {})
                numbered_geometry = bool(route.get("numbered") and route.get("geometry"))
                if numbered_geometry:
                    stage("parse", "Reading numbered requirements (no model)")
                else:
                    stage("plan", f"Planning with {planner_name}")

                def item_progress(done: int, total: int) -> None:
                    # A count can never exceed what it is counting: the card used
                    # to read "18 of 10 items, 167%" because two counters were
                    # added together. Clamp both, so the worst case is 95% and
                    # done never passes total.
                    total = max(1, int(total))
                    done = max(0, min(int(done), total))
                    status["progress"] = {"percent": min(95, 5 + int(90 * done / total)),
                                          "label": f"{done} of {total} items", "done": done,
                                          "total": total, "ceiling": 95}
                    self._write_status(job_dir, status)

                def build_pipeline(name: str, model_tag: str) -> PlannerPipeline:
                    chosen = self._planner_for(name, model_tag, request.timeout)
                    if hasattr(chosen, "progress"):
                        chosen.progress = item_progress
                    if hasattr(chosen, "on_stage"):
                        # The planner says when it stops reading numbers and
                        # starts asking a model, so the card's stage is never a
                        # label for work that is not happening any more.
                        chosen.on_stage = stage
                    if hasattr(chosen, "cancel_event"):
                        chosen.cancel_event = self.cancel_event(job_id)
                    return PlannerPipeline(
                        chosen,
                        rules=self.rules,
                        store=self.store,
                        max_attempts=int(self.config.get("planner.max_attempts", 2)),
                        retrieval_results=int(self.config.get("planner.retrieval_results", 2)),
                        log=self.log,
                        library=self.library,
                    )

                def plan_with(name: str, model_tag: str, detect: bool):
                    return build_pipeline(name, model_tag).plan(
                        request.prompt,
                        units=request.units,
                        sheet=dict(request.sheet) if request.sheet else None,
                        capabilities=capabilities,
                        job_id=job_id,
                        detect_numbered=detect,
                    )

                model_tag = request.model or status.get("model") or ""
                try:
                    job_plan = plan_with(planner_name, model_tag,
                                         bool(route.get("detect_numbered", True)))
                except PlannerCancelled:
                    raise
                except PlannerError as exc:
                    fallback = str(route.get("fallback_model") or "")
                    if not fallback:
                        raise PlannerError(f"{exc}{route.get('hint') or ''}") from exc
                    # The requirement executor cannot read part of this request.
                    # Hand the whole request to Auto here: it draws every item
                    # that states its own numbers without a model, and asks the
                    # model only for the items that state an intention. Say which
                    # is which on the card, and keep both reasons if the model
                    # cannot draw its items either.
                    # Two lengths on purpose: the card gets one readable line, the
                    # step list keeps the parser's own reason for the failed try.
                    pending = int(route.get("model_items") or 0)
                    if route.get("numbered"):
                        note = (f"{pending} numbered item(s) state no geometry, so those went to the "
                                f"local model {fallback}; the rest are drawn from their own numbers")
                        retry = "auto"
                    else:
                        note = f"no coordinates in the request, so it went to the local model {fallback}"
                        retry = "ollama"
                    planner_name = retry
                    status["planner"] = planner_name
                    status["model"] = fallback
                    stage("route", note)
                    status["route_note"] = note
                    self.log.event("route", f"{note} (the no-model parser said: {exc})", job_id=job_id)
                    try:
                        job_plan = plan_with(retry, fallback, False)
                    except PlannerCancelled:
                        raise
                    except PlannerError as second:
                        raise PlannerError(
                            f"the local model {fallback} could not draw this request either: {second}. "
                            f"The no-model parser had already failed on it: {exc}") from second
                spec, primitives, rules_report = job_plan.spec, job_plan.primitives, job_plan.rules
                requirement_rows.extend(job_plan.steps or [])
                plan_summary = job_plan.summary()
                if status.get("route_note"):
                    plan_summary["notes"] = [status["route_note"]] + list(plan_summary.get("notes") or [])
                status["notes"] = list(job_plan.notes)
                status["context_used"] = [item.get("id") for item in job_plan.context]

            missing = {prim["kind"] for prim in primitives} - set(capabilities)
            if missing:
                raise BackendError(f"the {backend_name} backend cannot draw: {', '.join(sorted(missing))}")

            # A plan can satisfy every rule and still leave requested items off
            # the sheet. Audit the request item by item, put back the details
            # the request itself fixes, and record what is still not drawn.
            coverage_report: dict = {"applicable": False}
            coverage_repairs: list[dict] = []
            try:
                # A planner that routed the request item by item already wrote the
                # rows, including which route drew each one: auditing the prompt a
                # second time would list the same items under a different rule.
                coverage_report = ({"applicable": False} if requirement_rows
                                   else audit_coverage(request.prompt, spec))
                if coverage_report.get("applicable"):
                    repaired, coverage_repairs = repair_plan(request.prompt, spec, coverage_report)
                    if coverage_repairs:
                        repaired, rules_again = apply_rules(repaired, self.rules)
                        if rules_again.ok:
                            spec, rules_report = repaired, rules_again
                            primitives = compile_spec(spec, library=self.library)
                            coverage_report = audit_coverage(request.prompt, spec)
                            stage("repair", f"put back {sum(len(row['actions']) for row in coverage_repairs)} "
                                             "requested detail(s) the plan dropped")
                            plan_summary["notes"] = list(plan_summary.get("notes") or []) + [
                                action for row in coverage_repairs for action in row["actions"]]
                    (job_dir / "coverage.json").write_text(json.dumps(
                        {**coverage_report, "repairs": coverage_repairs}, ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8")
                    status["coverage"] = coverage_summary(coverage_report, coverage_repairs)
            except (SpecError, ValueError) as exc:  # the audit must never fail a drawing
                coverage_report = {"applicable": False, "error": str(exc)}
                self.log.event("coverage", f"the item audit did not run: {exc}", job_id=job_id, level="warning")

            # Use the audit's atomic results and actual planner receipt, not a
            # suggested route. No subtask is counted as independently queued.
            actual = ROUTE_LABELS.get(plan_summary.get("planner"), "not recorded")
            items = {row["index"]: row["text"] for row in coverage_report.get("items", [])}
            for row in coverage_report.get("requirements", []):
                state = row["status"]
                route = "not run" if state == "needs_input" else actual
                reason = next((assertion["detail"] for assertion in row.get("assertions", [])
                               if not assertion["ok"]), "")
                requirement_rows.append({"id": row["id"], "item": row["item"],
                                         "title": row["kind"].replace("_", " "),
                                         "state": state, "route": route,
                                         "reason": reason or items.get(row["item"], "")})

            (job_dir / "spec.json").write_text(spec.to_json(), encoding="utf-8")
            status["spec_summary"] = plan_summary
            status["rules"] = rules_report.to_dict()
            status["units"] = spec.units
            stage("compiled", f"{len(primitives)} primitives", primitives=counts(primitives), bounds=bbox(primitives))

            from .backends.svg_backend import render_svg
            preview_path = job_dir / "preview.svg"
            preview_path.write_text(render_svg(primitives, title=job_id, units=spec.units), encoding="utf-8")
            status["preview"] = "preview.svg"

            if request.dry_run:
                status["progress"] = {"percent": 100, "label": "dry run: plan only, no artifact",
                                      "ceiling": 100, "verified": False}
                status["state"] = "planned"
                status["stage"] = "dry_run"
                status["finished_at"] = _now()
                self._write_steps(job_dir, status, requirement_rows)
                self._write_status(job_dir, status)
                self.log.event("job", "dry run finished, nothing drawn", job_id=job_id, primitives=len(primitives))
                return status

            stage("render", f"Drawing with {backend_name}")
            artifact = backend.render(RenderContext(job_dir=job_dir, job_id=job_id, spec=spec,
                                                    primitives=primitives, log=self.log))
            if not artifact.path.is_file():
                raise BackendError("the backend reported success but no file exists")
            status["artifact"] = {
                "name": artifact.path.name,
                "kind": artifact.kind,
                "mime": artifact.mime,
                "bytes": artifact.path.stat().st_size,
                "sha256": _hash_file(artifact.path),
                "details": artifact.details,
            }
            not_drawn = int((status.get("coverage") or {}).get("not_drawn") or 0)
            # A planner that routed item by item reports its own rows; those
            # failures count the same way the audit's do.
            step_total = len(requirement_rows)
            # "verified" is the audit's word for a requirement that was drawn;
            # "drawn" is the auto planner's. Both count as drawn here.
            step_drawn = sum(1 for row in requirement_rows
                             if row.get("state") in ("drawn", "verified"))
            step_failed = step_total - step_drawn
            if step_total:
                not_drawn = max(not_drawn, step_failed)
                status["items"] = {"total": step_total, "drawn": step_drawn, "failed": step_failed}
            partial = bool(not_drawn)
            if partial:
                # The sheet is written and kept, and its file name says what it
                # is: a partial drawing is worth more than no drawing, as long
                # as nobody mistakes it for the finished sheet.
                name = artifact.path.name
                stem, dot, suffix = name.rpartition(".")
                partial_name = f"{stem}-partial.{suffix}" if dot else f"{name}-partial"
                target = job_dir / partial_name
                shutil.copy2(artifact.path, target)
                artifact = Artifact(path=target, kind=artifact.kind, mime=artifact.mime,
                                    details=artifact.details)
                status["artifact"]["name"] = partial_name
                status["artifact"]["partial"] = True
            if step_total:
                label = (f"partial sheet written, {step_drawn} of {step_total} items drawn"
                         if partial else
                         f"artifact written, {step_drawn} of {step_total} items drawn")
            else:
                label = ("partial sheet written" if partial else "artifact written") + (
                    "" if not not_drawn else f", {not_drawn} requested item(s) not drawn")
            status["progress"] = {"percent": 100, "label": label, "ceiling": 100, "verified": True}
            status["state"] = "partial" if partial else "succeeded"
            status["partial"] = partial
            status["stage"] = "done"
            status["finished_at"] = _now()
            self._write_steps(job_dir, status, requirement_rows)
            self._write_status(job_dir, status)
            self.log.event("job", "job succeeded", job_id=job_id, artifact=artifact.path.name,
                           bytes=status["artifact"]["bytes"])
            self._index(job_id, job_dir, request, spec, status)
            return status
        except (JobCancelled, PlannerCancelled):
            status["state"] = "cancelled"
            status["stage"] = "cancelled"
            written = bool(status.get("artifact"))
            status["error"] = ("cancelled by the engineer; " +
                               ("the artifact from this run is on disk and stays as it is"
                                if written else "no artifact was written"))
            status.setdefault("progress", {})
            status["progress"]["label"] = ("cancelled after the artifact was written" if written
                                           else "cancelled before any artifact was written")
            status["finished_at"] = _now()
            self._write_steps(job_dir, status, requirement_rows)
            self._write_status(job_dir, status)
            self.log.event("job", "job cancelled", job_id=job_id, artifact_written=written)
            return status
        except (PlannerError, SpecError, BackendError, OfflineViolation, ValueError, OSError) as exc:
            status["state"] = "failed"
            status["stage"] = "failed"
            status["error"] = str(exc)
            # A failed job must not sit at the percentage of the stage it died in.
            written = bool(status.get("artifact"))
            status["progress"] = {"percent": 100 if written else 0,
                                  "label": ("failed after the artifact was written" if written
                                            else "failed: nothing was written"),
                                  "ceiling": 100, "verified": written}
            status["finished_at"] = _now()
            self._write_steps(job_dir, status, requirement_rows)
            self._write_status(job_dir, status)
            self.log.event("job", f"job failed: {exc}", job_id=job_id, level="error")
            return status
        except Exception as exc:  # noqa: BLE001 - a job must never sit at running for ever
            # Anything the pipeline did not name is still a failure the engineer
            # has to see. Leaving the status at "running" holds the queue slot
            # and tells him nothing, which is the worst of both.
            status["state"] = "failed"
            status["stage"] = "failed"
            status["error"] = f"the run stopped on an unexpected error: {type(exc).__name__}: {exc}"
            status["progress"] = {"percent": 0, "label": "failed: nothing was written",
                                  "ceiling": 100, "verified": False}
            status["finished_at"] = _now()
            self._write_steps(job_dir, status, requirement_rows)
            self._write_status(job_dir, status)
            self.log.event("job", status["error"], job_id=job_id, level="error")
            return status

    def _index(self, job_id: str, job_dir: Path, request: JobRequest, spec: Spec, status: dict) -> None:
        if not self.store:
            return
        try:
            self.store.index(ProjectRecord(
                id=job_id,
                title=request.title or (request.prompt[:60] if request.prompt else job_id),
                prompt=request.prompt,
                spec=spec.to_dict(),
                tags=[status.get("backend") or "", spec.units],
                created_at=status.get("created_at") or "",
                source="job",
                outcome=str(status.get("state") or "unknown"),
            ))
            self.log.event("retrieval", "job indexed for future reference", job_id=job_id)
        except Exception as exc:  # indexing must never fail a finished drawing
            self.log.event("retrieval", f"indexing failed: {exc}", job_id=job_id, level="warning")

    # -- search --------------------------------------------------------
    def search(self, query: str, limit: int = 3) -> list[dict]:
        if not self.store:
            return []
        return self.store.search(query, limit=limit)

    def store_stats(self) -> dict:
        if not self.store:
            return {"adapter": "none", "error": self._store_error}
        return self.store.stats()
