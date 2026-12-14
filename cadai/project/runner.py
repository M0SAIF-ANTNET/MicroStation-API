"""Run a whole project: intake brief -> sections -> composition -> one drawing.

One project is one job folder, with the same shape an engineer already knows:
``status.json``, ``spec.json``, ``preview.svg``, an artifact and a log. What is
new is that the job also carries ``project.json`` (what each section was, which
planner drew it, where its facts came from), ``routing.json`` (why a section did
not draw, and whether a provider could be asked), ``run.json`` (the exact
settings, so an approved provider reply can be folded back in) and a folder of
per-section specs.

The runner never sends anything to an online provider on its own. It writes the
exact payload and an approval file, marks the section ``online_pending``, and
waits for an approved digest.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence
from uuid import uuid4

from ..backends import BackendError, RenderContext, build_backend
from ..backends.svg_backend import render_svg
from ..config import Config
from ..geometry import bbox, compile_spec, counts
from ..intake.brief import ProjectBrief, SectionDraft
from ..knowledge import apply_rules, load_rules
from ..learning import LearningError, Selection, chosen, conventions, selection_document
from ..netguard import OfflineViolation
from ..online import (OnlinePlanProvider, OnlinePolicy, OnlineRefused, approve as approve_payload,
                      build_section_payload, check as check_approval, create_request, load as load_approval,
                      root_contents)
from ..planner import PlannerCancelled, PlannerError, build_planner
from ..planner.rule_based import SectionRuleBasedPlanner
from ..retrieval import ProjectRecord, open_store
from ..routing import summary as routing_summary
from ..routing.project import provider_state_from, route_sections
from ..runlog import RunLog
from ..specification import Sheet, Spec, SpecError, UNITS_TO_MM
from .compose import compose
from .orchestrator import ProjectOrchestrator
from .section import SectionResult
from .validate import validate_project


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


class ProjectRunner:
    def __init__(self, config: Config, *, log: RunLog | None = None, store: Any = None,
                 library: Mapping[str, Any] | None = None, rules: Mapping[str, Any] | None = None,
                 planners: Mapping[str, Any] | None = None, online_provider: Any = None,
                 session: Any = None, references: Any = None, pool: Any = None) -> None:
        self.config = config
        self.jobs_root = Path(config.get("paths.jobs"))
        self.jobs_root.mkdir(parents=True, exist_ok=True)
        self.log = log or RunLog(config.get("paths.logs"), jobs_root=self.jobs_root,
                                 max_bytes=int(config.get("logging.max_bytes", 8 * 1024 * 1024)))
        self.log.set_jobs_root(self.jobs_root)
        rules_path = config.get("paths.rules")
        self.rules = dict(rules) if rules is not None else load_rules(
            rules_path if rules_path and Path(rules_path).exists() else None)
        self.library = dict(library or {})
        self.store = store
        self._store_error: str | None = None
        if self.store is None:
            try:
                self.store = open_store(config.get("paths.storage") or "memory://")
            except OfflineViolation as exc:
                self._store_error = str(exc)
        self._planners = dict(planners or {})
        self.online_provider = online_provider
        self.session = session
        self.references = references
        self.pool = pool

    # -- planners ------------------------------------------------------
    def _planner(self, name: str, model: str = "", timeout: int = 0) -> Any:
        if name in self._planners:
            return self._planners[name]
        if name == "rule_based":
            # Sections mix drawing lines with prose, so the section planner reads
            # line by line and reports what it could not read.
            return SectionRuleBasedPlanner()
        planner = build_planner(name, self.config)
        if model and hasattr(planner, "model"):
            planner.model = model
        if timeout and hasattr(planner, "timeout"):
            planner.timeout = max(5, min(1800, int(timeout)))
        return planner

    def _planner_names(self, requested: Sequence[str] | None) -> list[str]:
        if requested:
            return [str(name).strip().lower() for name in requested]
        configured = self.config.get("project.planners") or ["rule_based"]
        if isinstance(configured, str):
            configured = [configured]
        return [str(name).strip().lower() for name in configured]

    # -- job helpers ---------------------------------------------------
    def _job_dir(self) -> tuple[str, Path]:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        job_id = f"proj-{stamp}-{uuid4().hex[:6]}"
        job_dir = self.jobs_root / job_id
        job_dir.mkdir(parents=True, exist_ok=False)
        return job_id, job_dir

    def _write(self, path: Path, payload: Any) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(path.suffix + ".tmp")
        temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temp.replace(path)

    def _write_status(self, job_dir: Path, status: dict) -> None:
        status["updated_at"] = _now()
        self._write(job_dir / "status.json", status)

    def _provider_state(self) -> dict | None:
        if self.session is None:
            return None
        try:
            policy = OnlinePolicy.from_config(self.config)
            described = self.session.describe()
            return provider_state_from(policy, provider=described["provider"], model=described["model"],
                                       key_configured=described["key_configured"], host=described["host"])
        except OnlineRefused:
            return None

    # -- online path (command line) ------------------------------------
    def _online_sections(self, brief: ProjectBrief, drafts: Mapping[str, SectionDraft], results: list[SectionResult],
                         wanted: Sequence[str], *, job_dir: Path, approval_dir: Path | None,
                         conventions_lines: Sequence[str]) -> list[dict]:
        records: list[dict] = []
        if not wanted:
            return records
        try:
            policy = OnlinePolicy.from_config(self.config)
            contents = root_contents(self.config)
        except OnlineRefused as exc:
            return [{"section": section_id, "status": "refused", "error": str(exc)} for section_id in wanted]
        provider = self.online_provider or OnlinePlanProvider(policy)
        for section_id in wanted:
            draft = drafts.get(section_id)
            result = next((item for item in results if item.id == section_id), None)
            if draft is None or result is None:
                records.append({"section": section_id, "status": "unknown_section",
                                "error": "no such section in this project"})
                continue
            try:
                payload = build_section_payload(
                    {"id": draft.id, "title": draft.title}, policy=policy, units=brief.units,
                    sources=result.sources, contents=contents, conventions=conventions_lines,
                    section_text=brief.section_text(draft),
                )
            except OnlineRefused as exc:
                result.status = "unsupported"
                result.error = str(exc)
                records.append({"section": section_id, "status": "refused", "error": str(exc)})
                continue
            # The review file always lands in the job folder. An approved record is
            # read from the separate approval folder, never overwritten by a new request.
            request_path = job_dir / "online" / f"{section_id}.approval.json"
            create_request(payload, request_path, kind="online_section",
                           note="one section of one project; review the body before approving")
            entry = {"section": section_id, "status": "approval_pending", "approval_file": str(request_path),
                     "digest": payload.digest, "bytes": len(payload.body), "host": payload.host}
            approved_record = None
            if approval_dir is not None:
                candidate = Path(approval_dir) / f"{section_id}.approval.json"
                entry["approved_record"] = str(candidate)
                if candidate.is_file():
                    approved_record = load_approval(candidate)
            if approved_record is None:
                result.status = "online_pending"
                result.error = f"approval required for exactly this payload: {request_path}"
                records.append(entry)
                continue
            try:
                check_approval(approved_record, payload.digest)
                raw = provider.plan(payload, approved_record)
                spec = Spec.from_dict(raw, max_operations=int(self.rules.get("max_operations", 500)))
                if spec.units == "unitless":
                    spec = spec.with_units(brief.units)
                adjusted, rule_report = apply_rules(spec, self.rules)
                if not rule_report.ok:
                    raise SpecError("; ".join(rule_report.errors))
                primitives = compile_spec(adjusted, library=self.library)
            except (OnlineRefused, SpecError, PlannerError, OfflineViolation) as exc:
                result.status = "unsupported"
                result.error = f"online provider: {exc}"
                records.append({**entry, "status": "failed", "error": str(exc)})
                continue
            result.status = "planned"
            result.planner = "online"
            result.model = policy.model or None
            result.spec = adjusted.to_dict()
            result.primitives = primitives
            result.op_count = adjusted.op_count
            result.failure = "local_ok"
            result.notes.append(f"drawn by the online provider after an approved payload ({payload.digest[:12]})")
            records.append({**entry, "status": "sent"})
            self.log.event("online", "approved section sent to the online provider", job_id=job_dir.name,
                           section=section_id, host=payload.host, bytes=len(payload.body), digest=payload.digest[:12])
        return records

    # -- main entry ----------------------------------------------------
    def resource_for(self, backend: str, planner_names: Sequence[str]) -> str:
        if str(backend or "").strip().lower() in ("microstation_v8i", "v8i", "microstation", "microstation-v8i"):
            return "v8i"
        if any(str(name).strip().lower() == "ollama" for name in planner_names):
            return "ollama"
        return "local"

    def submit(self, brief: ProjectBrief, *, title: str = "", units: str | None = None,
               sheet: Mapping[str, Any] | None = None, backend: str = "", planner_names: Sequence[str] | None = None,
               learning_ids: Sequence[str] = (), online_sections: Sequence[str] = (),
               approval_dir: str | Path | None = None, dry_run: bool = False,
               max_sections: int | None = None, model: str = "",
               precomputed_specs: Mapping[str, Mapping[str, Any]] | None = None,
               async_run: bool = False, timeout: int = 0, prompt: str = "",
               intake_path: str = "", base_job_id: str = "") -> dict:
        job_id, job_dir = self._job_dir()
        started = _now()
        backend_name = (backend or self.config.get("backend.default", "svg")).strip().lower()
        names = self._planner_names(planner_names)
        section_limit = int(max_sections or self.config.get("project.max_sections", 8) or 8)
        # One composer, two inputs: the approved folders supply the requirements,
        # and the prompt is an instruction section of the same job. The prompt is
        # never merged into a file's text, and a prompt section has no source, so
        # it can never be classified as public content.
        prompt_lines = [line.strip() for line in str(prompt or "").splitlines() if line.strip()]
        instruction = None
        if prompt_lines:
            instruction = SectionDraft(
                id="sec-00-prompt", title="Your instruction", source="",
                line=0, requirement_ids=[], hint_ops=[], excerpt=prompt_lines)
        ordered = ([instruction] if instruction is not None else []) + list(brief.sections)
        section_drafts = list(ordered[:section_limit])
        drafts = {draft.id: draft for draft in section_drafts}
        # Sections past the limit are not run, and that is recorded here rather
        # than dropped: the page, project.json and the notes all name them.
        skipped = [{"id": draft.id, "title": draft.title,
                    "reason": f"not run: this run is limited to {section_limit} sections "
                              f"(project.max_sections); raise it and run again"}
                   for draft in ordered[section_limit:]]
        # Sections the intake itself left out of the brief are just as visible.
        skipped += [{"id": "", "title": str(item.get("title") or ""),
                     "reason": str(item.get("reason") or "not in the brief")}
                    for item in (brief.dropped_sections or [])]
        chosen_units = units or brief.units or "unitless"
        run_settings = {"title": title or brief.title, "units": chosen_units,
                        "sheet": dict(sheet) if sheet else None, "backend": backend_name,
                        "planners": names, "model": model,
                        "learning": list(learning_ids), "dry_run": bool(dry_run),
                        "max_sections": int(max_sections) if max_sections else None,
                        "timeout": int(timeout) if timeout else None,
                        "precomputed": {key: dict(value) for key, value in (precomputed_specs or {}).items()}}
        status: dict[str, Any] = {
            "job_id": job_id, "kind": "project", "edits": base_job_id or None, "state": "queued" if async_run else "running",
            "stage": "queued" if async_run else "created",
            "queue": {"resource": self.resource_for(backend_name, names),
                      "state": "queued" if async_run else "running", "queued_at": started,
                      "reason": "queued" if async_run else "running"},
            "backend": backend_name, "planner": "project", "model": None, "units": chosen_units,
            "title": title or brief.title, "created_at": started, "finished_at": None, "artifact": None,
            "preview": None, "spec_summary": None, "rules": None, "notes": [], "context_used": [],
            "error": None, "stages": [], "sections": [], "validation": None, "online": [],
            "routing": {}, "routing_summary": {},
            "sections_skipped": skipped,
            "progress": {"percent": 0, "done": 0, "total": len(section_drafts), "label": "queued",
                         "ceiling": 95} if async_run else {"percent": 2, "done": 0,
                                                           "total": len(section_drafts),
                                                           "label": "starting", "ceiling": 95},
            "composer": {"prompt_chars": len(str(prompt or "")),
                         "prompt_section": "sec-00-prompt" if instruction else "",
                         "folders": [str(source.get("root") or "") for source in brief.sources][:8],
                         "sources": len(brief.sources)},
            "limits": {"max_sections": section_limit,
                       "max_ops_per_section": int(self.config.get("project.max_ops_per_section", 200) or 200),
                       "max_ops": int(self.config.get("project.max_ops", 2000) or 2000),
                       "planner_timeout": int(timeout) if timeout else int(self.config.get("planner.timeout", 120) or 120)},
        }
        self._write_status(job_dir, status)
        self._write(job_dir / "run.json", run_settings)
        if intake_path:
            self._write(job_dir / "brief.json", brief.to_dict())
            self._write(job_dir / "request.json", {**run_settings, "prompt": prompt,
                                                   "intake": str((job_dir / "brief.json").resolve())})
        self.log.event("project", "project created", job_id=job_id, backend=backend_name,
                       sections=len(section_drafts), units=chosen_units, queued=bool(async_run),
                       skipped=len(skipped))
        if skipped:
            self.log.event("project", f"{len(skipped)} section(s) were not run because of the section limit",
                           job_id=job_id, level="warning",
                           sections=[item["id"] for item in skipped])

        work = lambda: self._run(job_id, job_dir, status, brief, section_drafts, drafts, run_settings,
                                 online_sections=online_sections, approval_dir=approval_dir,
                                 precomputed_specs=precomputed_specs or {}, skipped=skipped)
        if async_run and self.pool is not None:
            self.pool.submit(job_id, work, resource=status["queue"]["resource"],
                             on_start=lambda: self._mark_running(job_dir, status))
            return dict(status, state="queued", stage="queued", queue=dict(status.get("queue") or {}))
        return work()

    # Milestones, not guesses. A queued job has no percentage at all; a running
    # job reports finished sections out of planned sections; 100% is reserved for
    # a run whose artifact is on disk.
    def _set_progress(self, status: dict, *, done: int, total: int, label: str, ceiling: int = 95) -> None:
        percent = 0 if not total else min(ceiling, int(round(100.0 * done / total)))
        status["progress"] = {"percent": percent, "done": done, "total": total, "label": label,
                              "ceiling": ceiling}

    def _mark_running(self, job_dir: Path, status: dict) -> None:
        status["state"] = "running"
        status["stage"] = "created"
        status.setdefault("queue", {})["state"] = "running"
        status["queue"]["started_at"] = _now()
        self._write_status(job_dir, status)

    def _run(self, job_id: str, job_dir: Path, status: dict, brief: ProjectBrief,
             section_drafts: list[SectionDraft], drafts: Mapping[str, SectionDraft],
             run_settings: Mapping[str, Any], *, online_sections: Sequence[str],
             approval_dir: str | Path | None, precomputed_specs: Mapping[str, Mapping[str, Any]],
             skipped: Sequence[Mapping[str, str]] = ()) -> dict:
        backend_name = str(run_settings["backend"])
        names = list(run_settings["planners"])
        chosen_units = str(run_settings["units"])
        model = str(run_settings["model"])

        cancel = self.pool.cancel_event(job_id) if self.pool else None
        def check_cancel():
            if cancel is not None and cancel.is_set():
                raise PlannerCancelled("Cancelled before the project artifact was written.")

        def stage(name: str, detail: str = "", **fields: Any) -> None:
            check_cancel()
            status["stage"] = name
            status["stages"].append({"stage": name, "at": _now(), "detail": detail})
            self._write_status(job_dir, status)
            self.log.event("stage", detail or name, job_id=job_id, **fields)

        try:
            learning_ids = list(run_settings["learning"])
            catalog_ids = [item for item in learning_ids if not str(item).startswith("ref:")]
            ref_ids = [str(item)[4:] for item in learning_ids if str(item).startswith("ref:")]
            selection = Selection(ids=catalog_ids, reason="selected for this project")
            learning = selection_document(selection) if selection.ids else {
                "reason": "", "sources": [], "conventions": [], "convention_items": []}
            reference_notes: list[str] = []
            public_reference_notes: list[str] = []
            resolved_refs: list[dict] = []
            if ref_ids and self.references is not None:
                resolved_refs = [ref.to_dict() for ref in self.references.resolve(ref_ids)]
                reference_notes = self.references.notes(ref_ids)
                public_reference_notes = self.references.public_notes(ref_ids)
            online_conventions = [item["text"] for item in learning.get("convention_items", [])
                                  if item.get("content_class") in ("public", "synthetic")]
            online_conventions += public_reference_notes
            learning.update(references=resolved_refs, reference_notes=reference_notes,
                            online_conventions=online_conventions)
            self._write(job_dir / "brief.json", brief.to_dict())
            self._write(job_dir / "learning.json", learning)

            stage("plan", f"planning {len(section_drafts)} section(s)")
            self._set_progress(status, done=0, total=len(section_drafts), label="planning sections")
            self._write_status(job_dir, status)
            backend_obj = build_backend(backend_name, self.config)
            capabilities = sorted(getattr(backend_obj, "capabilities", ()))
            planners = {name: self._planner(name, model or self.config.get("project.model", "") or "",
                                            int(run_settings.get("timeout") or 0)) for name in names}
            for planner in planners.values():
                if hasattr(planner, "cancel_event"):
                    planner.cancel_event = cancel
            orchestrator = ProjectOrchestrator(
                planners=planners,
                rules=self.rules, library=self.library, store=self.store, log=self.log,
                max_attempts=int(self.config.get("planner.max_attempts", 2)),
                retrieval_results=int(self.config.get("planner.retrieval_results", 0) or 0),
                capabilities=capabilities,
                max_ops_per_section=int(self.config.get("project.max_ops_per_section", 200) or 200),
                job_id=job_id,
                precomputed=precomputed_specs,
                reference_notes=reference_notes,
            )
            def _on_section(index: int, total: int, result: Any) -> None:
                check_cancel()
                status["sections"].append(result.to_dict())
                self._set_progress(status, done=index, total=total,
                                   label=f"{index}/{total} sections planned ({result.id}: {result.status})")
                self._write_status(job_dir, status)

            results = orchestrator.run(brief, planner_names=names, sections=section_drafts,
                                       on_result=_on_section)

            if online_sections:
                stage("online", "checking the online path for requested sections")
                status["online"] = self._online_sections(
                    brief, drafts, results, online_sections, job_dir=job_dir,
                    approval_dir=Path(approval_dir) if approval_dir else None,
                    conventions_lines=online_conventions)

            routes = route_sections(self.config, [item.to_dict() for item in results], self._provider_state())
            for item in results:
                item.routing = dict(routes.get(item.id) or {})
            status["routing"] = routes
            status["routing_summary"] = routing_summary(routes.values())
            self._write(job_dir / "routing.json", routes)

            planned = [item for item in results if item.planned]
            for item in results:
                section_dir = job_dir / "sections" / item.id
                section_dir.mkdir(parents=True, exist_ok=True)
                self._write(section_dir / "section.json", item.to_dict())
                if item.spec is not None:
                    (section_dir / "spec.json").write_text(
                        json.dumps(item.spec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                if item.primitives:
                    (section_dir / "preview.svg").write_text(
                        render_svg(item.primitives, title=f"{job_id}/{item.id}", units=chosen_units),
                        encoding="utf-8")
            status["sections"] = [item.to_dict() for item in results]
            status["notes"] = [f"{item.id}: {item.status}" + (f" ({item.error})" if item.error else "")
                               for item in results]
            status["notes"] += [f"{item['id']}: {item['reason']}" for item in skipped]

            if not planned:
                raise SpecError("no section could be drawn: " + "; ".join(
                    f"{item.id}: {item.error or item.status}" for item in results))

            stage("compose", f"composing {len(planned)} section(s) onto one sheet")
            self._set_progress(status, done=len(results), total=len(results), label="composing the sheet",
                               ceiling=90)
            self._write_status(job_dir, status)
            text_mm = max(3.5, float(self.rules.get("min_text_height_mm", 2.0) or 2.0))
            composed = compose(
                [{"id": item.id, "title": item.title, "spec": item.spec, "primitives": item.primitives}
                 for item in planned],
                units=chosen_units, sheet=run_settings.get("sheet"), text_height=text_mm / UNITS_TO_MM[chosen_units],
            )
            adjusted, rule_report = apply_rules(composed.spec, self.rules)
            if not rule_report.ok:
                raise SpecError("; ".join(rule_report.errors))
            primitives = compile_spec(adjusted, library=self.library)
            missing = {prim["kind"] for prim in primitives} - set(capabilities)
            if missing:
                raise BackendError(f"the {backend_name} backend cannot draw: {', '.join(sorted(missing))}")

            validation = validate_project(sections=results, composed=composed, brief=brief,
                                          max_project_ops=int(self.config.get("project.max_ops", 2000) or 2000))
            self._write(job_dir / "validation.json", validation)
            status["validation"] = validation
            if not validation["ok"]:
                raise SpecError("; ".join(validation["errors"]))

            (job_dir / "spec.json").write_text(adjusted.to_json(), encoding="utf-8")
            preview = job_dir / "preview.svg"
            preview.write_text(render_svg(primitives, title=job_id, units=chosen_units), encoding="utf-8")
            status["preview"] = "preview.svg"
            status["spec_summary"] = {
                "planner": "project", "model": None, "units": adjusted.units,
                "operations": adjusted.kinds(), "op_count": adjusted.op_count,
                "sections": {item.id: item.status for item in results},
                "panels": composed.report.get("panels"), "sheet": composed.report.get("sheet_used"),
                "context_used": [],
            }
            status["rules"] = rule_report.to_dict()
            stage("compiled", f"{len(primitives)} primitives across {composed.report.get('panels')} panel(s)",
                  primitives=counts(primitives), bounds=bbox(primitives))

            project_record = {
                "job_id": job_id, "title": status["title"], "units": adjusted.units,
                "sections": [item.to_dict() for item in results],
                "panels": [panel.to_dict() for panel in composed.panels],
                "composition": composed.report, "validation": validation,
                "learning": learning, "online": status["online"], "routing": status["routing"],
                "routing_summary": status["routing_summary"],
                "intake": {"sources": brief.sources, "requirements": len(brief.requirements),
                           "errors": brief.errors, "notes": brief.notes},
                "sections_skipped": skipped, "limits": status.get("limits"),
                "composer": status.get("composer"),
                "backend": backend_name,
            }
            self._write(job_dir / "project.json", project_record)
            self._write(job_dir / "split.json", {
                "job_id": job_id,
                "mode": "sections",
                "layout": {"mode": "panel_grid", "shared_coordinates": False, "scaled": False,
                           "note": "each section keeps its own coordinates and is placed in its own panel; "
                                   "the sheet is a layout of panels, not one merged coordinate model"},
                "units": chosen_units,
                "section_limit": status.get("limits", {}).get("max_sections"),
                "sections": [{"id": item.id, "title": item.title, "status": item.status,
                              "planner": item.planner, "op_count": item.op_count,
                              "requirements": list(item.requirement_ids),
                              "spec_sha256": __import__("hashlib").sha256(
                                  json.dumps(item.spec, sort_keys=True).encode("utf-8")).hexdigest()[:16]
                              if item.spec else "",
                              "failure": item.failure, "truncated": item.truncated} for item in results],
                "panels": [panel.to_dict() for panel in composed.panels],
                "skipped": [dict(item) for item in skipped],
            })

            if run_settings.get("dry_run"):
                status["progress"] = {"percent": 100, "done": len(results), "total": len(results),
                                      "label": "dry run: plan only, no artifact", "ceiling": 100,
                                      "verified": False}
                status.update(state="planned", stage="dry_run", finished_at=_now())
                status.setdefault("queue", {})["state"] = "finished"
                self._write_status(job_dir, status)
                self.log.event("project", "dry run finished, nothing drawn", job_id=job_id)
                return status

            stage("render", f"drawing with {backend_name}")
            self._set_progress(status, done=len(results), total=len(results), label="writing the artifact",
                               ceiling=98)
            self._write_status(job_dir, status)
            artifact = backend_obj.render(RenderContext(job_dir=job_dir, job_id=job_id, spec=adjusted,
                                                        primitives=primitives, log=self.log))
            if not artifact.path.is_file():
                raise BackendError("the backend reported success but no file exists")
            status["artifact"] = {"name": artifact.path.name, "kind": artifact.kind, "mime": artifact.mime,
                                  "bytes": artifact.path.stat().st_size, "sha256": _hash_file(artifact.path),
                                  "details": artifact.details}
            status["progress"] = {"percent": 100, "done": len(results), "total": len(results),
                                  "label": "artifact written", "ceiling": 100, "verified": True}
            partial = (any(item.status != "planned" for item in results) or bool(skipped)
                       or any(item.truncated for item in results))
            status["state"] = "partial" if partial else "succeeded"
            status["stage"] = "done"
            status["finished_at"] = _now()
            status.setdefault("queue", {})["state"] = "finished"
            self._write_status(job_dir, status)
            self.log.event("project", "project finished", job_id=job_id, state=status["state"],
                           sections=len(results), artifact=artifact.path.name)
            self._index(job_id, brief, adjusted, status)
            return status
        except PlannerCancelled as exc:
            status.update(state="cancelled", stage="cancelled", error=str(exc), finished_at=_now())
            status.setdefault("queue", {})["state"] = "finished"
            self._write_status(job_dir, status)
            return status
        except (SpecError, BackendError, PlannerError, OfflineViolation, OSError, LearningError) as exc:
            previous = status.get("progress") or {}
            status["progress"] = {**previous, "percent": previous.get("percent", 0),
                                  "label": f"stopped: {status.get('stage') or 'failed'}", "verified": False}
            status.update(state="failed", stage="failed", error=str(exc), finished_at=_now())
            status.setdefault("queue", {})["state"] = "finished"
            # A failed run still leaves a project record: the page has to be able to
            # say why each section failed, including an engine limit that is not routable.
            if not (job_dir / "project.json").exists():
                self._write(job_dir / "project.json", {
                    "job_id": job_id, "title": status.get("title"), "units": chosen_units,
                    "state": "failed", "error": str(exc),
                    "sections": status.get("sections") or [], "routing": status.get("routing") or {},
                    "routing_summary": status.get("routing_summary") or {},
                    "sections_skipped": status.get("sections_skipped") or [],
                    "limits": status.get("limits") or {},
                    "backend": backend_name, "online": status.get("online") or [],
                })
            self._write_status(job_dir, status)
            self.log.event("project", f"project failed: {exc}", job_id=job_id, level="error")
            return status

    def _index(self, job_id: str, brief: ProjectBrief, spec: Spec, status: dict) -> None:
        if not self.store:
            return
        try:
            self.store.index(ProjectRecord(
                id=job_id, title=status.get("title") or brief.title,
                prompt=" ".join([brief.title] + [section.title for section in brief.sections]),
                spec=spec.to_dict(), tags=["project", spec.units, str(status.get("backend") or "")],
                created_at=str(status.get("created_at") or ""), source="project",
                outcome=str(status.get("state") or "unknown")))
            self.log.event("retrieval", "project indexed for future reference", job_id=job_id)
        except Exception as exc:  # indexing must never fail a finished drawing
            self.log.event("retrieval", f"project indexing failed: {exc}", job_id=job_id, level="warning")
