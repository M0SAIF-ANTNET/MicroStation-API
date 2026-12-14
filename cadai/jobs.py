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

from .backends import BackendError, RenderContext, build_backend
from .geometry import bbox, compile_spec, counts
from .knowledge import RuleReport, apply_rules, load_rules
from .netguard import OfflineViolation
from .coverage import audit as audit_coverage
from .coverage import summary as coverage_summary
from .planner import PlannerCancelled, PlannerError, PlannerPipeline, build_planner
from .planner.repair import complete as repair_plan
from .retrieval import ProjectRecord, open_store
from .runlog import RunLog
from .specification import Spec, SpecError

STATES = ("planned", "running", "succeeded", "partial", "cancelled", "failed")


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
            return self._planner_override
        planner = build_planner(name or self.config.get("planner.default", "rule_based"), self.config)
        if model and hasattr(planner, "model"):
            planner.model = model
        if timeout and hasattr(planner, "timeout"):
            planner.timeout = max(5, min(1800, int(timeout)))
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
        from .requirements import split_items
        if split_items(request.prompt):
            return "local"
        if planner == "ollama":
            return "ollama"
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
        planner_name = (request.planner or self.config.get("planner.default", "rule_based")).strip().lower()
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
            "model": request.model or None,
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

    def submit_async(self, raw: "JobRequest | Mapping[str, Any]", pool: Any) -> dict:
        self._pool = pool
        """Queue the job and return its queued status immediately."""
        request = JobRequest.coerce(raw)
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
        job_id, job_dir, status = self.create(request)
        status["state"] = "running"
        status["queue"]["state"] = "running"
        status["queue"]["started_at"] = _now()
        self._write_status(job_dir, status)
        return self.run_job(job_id, job_dir, request, status)

    def run_job(self, job_id: str, job_dir: Path, request: "JobRequest", status: dict) -> dict:
        backend_name = status["backend"]
        planner_name = status["planner"]

        milestones = {"parse": 20, "validate": 20, "plan": 25, "compiled": 70, "render": 85}

        def stage(name: str, detail: str = "", **fields: Any) -> None:
            if self.cancel_event(job_id).is_set():
                raise JobCancelled("cancelled")
            status["stage"] = name
            if name in milestones:
                status["progress"] = {"percent": milestones[name], "label": name, "ceiling": 95}
            status["stages"].append({"stage": name, "at": _now(), "detail": detail})
            self._write_status(job_dir, status)
            self.log.event("stage", detail or name, job_id=job_id, **fields)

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
                from .requirements import split_items
                if split_items(request.prompt):
                    stage("parse", "Reading numbered requirements (no model)")
                else:
                    stage("plan", f"Planning with {planner_name}")
                planner = self._planner_for(planner_name, request.model, request.timeout)
                if hasattr(planner, "cancel_event"):
                    planner.cancel_event = self.cancel_event(job_id)
                pipeline = PlannerPipeline(
                    planner,
                    rules=self.rules,
                    store=self.store,
                    max_attempts=int(self.config.get("planner.max_attempts", 2)),
                    retrieval_results=int(self.config.get("planner.retrieval_results", 2)),
                    log=self.log,
                    library=self.library,
                )
                job_plan = pipeline.plan(
                    request.prompt,
                    units=request.units,
                    sheet=dict(request.sheet) if request.sheet else None,
                    capabilities=capabilities,
                    job_id=job_id,
                )
                spec, primitives, rules_report = job_plan.spec, job_plan.primitives, job_plan.rules
                plan_summary = job_plan.summary()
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
                coverage_report = audit_coverage(request.prompt, spec)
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
            actual = {"requirement_executor": "deterministic", "rule_based": "deterministic",
                      "ollama": "local_model", "openai_compatible": "local_model",
                      "supplied_spec": "supplied spec"}.get(plan_summary.get("planner"), "not recorded")
            items = {row["index"]: row["text"] for row in coverage_report.get("items", [])}
            subtasks = []
            for row in coverage_report.get("requirements", []):
                state = row["status"]
                route = "not run" if state == "needs_input" else actual
                reason = next((assertion["detail"] for assertion in row.get("assertions", [])
                               if not assertion["ok"]), "")
                subtasks.append({"id": row["id"], "item": row["item"], "title": row["kind"].replace("_", " "),
                                 "state": state, "route": route, "reason": reason or items.get(row["item"], "")})
            if subtasks:
                status["subtasks"] = subtasks
                (job_dir / "subtasks.json").write_text(json.dumps(subtasks, ensure_ascii=False, indent=2) + "\n",
                                                      encoding="utf-8")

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
            label = "artifact written" if not not_drawn else (
                f"artifact written, {not_drawn} requested item(s) not drawn")
            status["progress"] = {"percent": 100, "label": label, "ceiling": 100, "verified": True}
            status["state"] = "partial" if not_drawn else "succeeded"
            status["stage"] = "done"
            status["finished_at"] = _now()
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
            self._write_status(job_dir, status)
            self.log.event("job", "job cancelled", job_id=job_id, artifact_written=written)
            return status
        except (PlannerError, SpecError, BackendError, OfflineViolation, ValueError, OSError) as exc:
            status["state"] = "failed"
            status["stage"] = "failed"
            status["error"] = str(exc)
            status["finished_at"] = _now()
            self._write_status(job_dir, status)
            self.log.event("job", f"job failed: {exc}", job_id=job_id, level="error")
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
