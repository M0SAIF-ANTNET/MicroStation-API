"""The dashboard's outbound path: one reviewed payload, one approval, one send.

This is the only code in the build that can put company-adjacent material in
front of a provider, and every step is a refusal by default:

* **prepare** builds the exact bytes from the section's own approved text, writes
  a review record, and stops. It refuses a section that was drawn locally, a
  section whose routing says no (company content, an engine limit, a missing
  dimension, an unreachable local model), and any request in company mode.
* **approve** names one digest and one request id. The bytes are re-hashed, so a
  record edited after review cannot be approved.
* **send** happens only for an approved request id, once. The approval is spent
  by the send; sending again needs a new prepare and a new approval. Nothing is
  retried automatically, and there is a hard cap on sends per server run.
* **apply** folds a validated provider reply back into the project as an
  already-approved section spec and rebuilds the sheet. It never contacts a
  provider.

The key never appears in a record, a response, a log line or a payload: the
client reads it from :class:`cadai.online.credentials.ProviderSession` at the
moment of sending.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
from pathlib import Path
from typing import Any, Mapping

from .. import netguard
from ..config import Config
from ..geometry import compile_spec
from ..intake.brief import ProjectBrief
from ..knowledge import apply_rules
from ..learning import chosen, load_catalog
from ..planner.base import PlannerError
from ..project.runner import ProjectRunner
from ..specification import Spec, SpecError
from . import approval as approval_module
from .catalog import CHAT_PATH, listing
from .client import OnlinePlanProvider
from .credentials import ProviderSession
from .payload import Payload, build_section_payload
from .policy import OnlinePolicy, OnlineRefused, digest_bytes, root_contents
from .public import PublicRequest, PublicSourceFetcher, build_fetch_request

JOB_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}\Z")
SECTION_RE = re.compile(r"[A-Za-z0-9_-]{1,64}\Z")
MAX_SENDS_PER_RUN = 20


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _sanitize_page(text: str, limit: int = 12_000) -> str:
    """Keep readable text from a fetched page; drop markup, scripts and styles."""
    import html
    import re as _re
    body = _re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", text)
    body = _re.sub(r"(?s)<!--.*?-->", " ", body)
    body = _re.sub(r"(?s)<[^>]+>", " ", body)
    body = html.unescape(body)
    body = _re.sub(r"[ \t\r\f\v]+", " ", body)
    body = _re.sub(r"\n{3,}", "\n\n", body)
    return body.strip()[:limit]


class OnlineService:
    def __init__(self, config: Config, *, session: ProviderSession | None = None, transport: Any = None,
                 log: Any = None, references: Any = None) -> None:
        self.config = config
        self.session = session or ProviderSession()
        self.transport = transport
        self.log = log
        self.references = references
        self.jobs_root = Path(config.get("paths.jobs"))
        self._send_lock = threading.Lock()
        self._sends = 0

    # -- state ---------------------------------------------------------
    def _base_policy(self) -> OnlinePolicy:
        return OnlinePolicy.from_config(self.config)

    def _provider_state(self) -> dict:
        described = self.session.describe()
        try:
            policy = self._base_policy()
        except OnlineRefused:
            return {"provider_configured": False, "key_configured": False, "host_allowed": False}
        return {"provider_configured": bool(described["provider"] and described["model"]),
                "key_configured": bool(described["key_configured"]),
                "host_allowed": bool(described["host"]) and described["host"] in policy.allowed_hosts}

    def state(self) -> dict:
        try:
            policy = self._base_policy()
            mode_error = ""
        except OnlineRefused as exc:
            policy = OnlinePolicy()
            mode_error = str(exc)
        described = self.session.describe()
        guard = netguard.guard_status()
        blockers: list[dict] = []
        if policy.mode != "public_demo":
            blockers.append({"code": "company_mode",
                             "text": "company mode: online.mode is not public_demo, so no outbound path exists"})
        if not described["provider"]:
            blockers.append({"code": "provider_missing", "text": "choose a provider and a model in settings"})
        elif not described["key_configured"]:
            blockers.append({"code": "key_missing",
                             "text": "no key is held in this server run; enter it in settings"})
        if described["provider"] and described["host"] not in policy.allowed_hosts:
            blockers.append({"code": "host_not_allowed",
                             "text": f"add {described['host']} to online.allowed_hosts in config/cadai.config.json"})
        if described["provider"] and not (guard["allow_outbound"] and described["host"] in guard["allowed_hosts"]):
            blockers.append({"code": "network_blocked",
                             "text": "network.allow_outbound is off or does not list this host; an operator must "
                                     "allow it in the local config"})
        return {"mode": policy.mode, "company_mode": policy.mode != "public_demo",
                "mode_error": mode_error, "provider": described, "catalog": listing(),
                "network": guard, "send_path": {"available": not blockers, "blockers": blockers},
                "limits": {"one_approval_one_send": True, "max_sends_per_run": MAX_SENDS_PER_RUN,
                           "sends_used": self._sends, "max_payload_bytes": policy.max_payload_bytes},
                "note": "a key is held in this process's memory only; restarting the server forgets it"}

    # -- job access ----------------------------------------------------
    def _job_dir(self, job_id: str) -> Path:
        text = str(job_id or "")
        if not JOB_RE.match(text) or ".." in text:
            raise OnlineRefused("bad job id")
        root = self.jobs_root.resolve()
        job_dir = (root / text).resolve()
        if job_dir.parent != root or not job_dir.is_dir():
            raise OnlineRefused("no such job")
        return job_dir

    def _section(self, job_dir: Path, section_id: str) -> tuple[dict, dict, ProjectBrief, dict]:
        if not SECTION_RE.match(str(section_id or "")):
            raise OnlineRefused("bad section id")
        project_path = job_dir / "project.json"
        brief_path = job_dir / "brief.json"
        if not project_path.is_file() or not brief_path.is_file():
            raise OnlineRefused("this job has no project record; run the project again")
        try:
            project = json.loads(project_path.read_text(encoding="utf-8"))
            learning = json.loads((job_dir / "learning.json").read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise OnlineRefused(f"the job record is not readable ({exc})") from exc
        section = next((item for item in project.get("sections") or [] if item.get("id") == section_id), None)
        if section is None:
            raise OnlineRefused("no such section in this project")
        brief = ProjectBrief.load(brief_path)
        return section, project, brief, learning

    def _draft(self, brief: ProjectBrief, section_id: str):
        return next((draft for draft in brief.sections if draft.id == section_id), None)

    def _contents(self, job_dir: Path) -> dict:
        """Content classes for this job: config first, then a bundled demo's own declaration.

        A brief cannot promote its own content class. Only a root declared in the
        config, or a root recorded by the bundled demo runner (``roots.json`` with
        ``origin: bundled demo``), can be public. Anything else stays company.
        """
        contents = root_contents(self.config)
        roots_file = job_dir / "roots.json"
        if roots_file.is_file():
            try:
                declared = json.loads(roots_file.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                declared = {}
            if isinstance(declared, dict) and declared.get("origin") == "bundled demo":
                label = str(declared.get("label") or "")
                content = str(declared.get("content") or "company")
                if label and label not in contents and content in ("public", "synthetic"):
                    contents[label] = content
        return contents

    def _record_path(self, job_dir: Path, section_id: str) -> Path:
        return job_dir / "online" / f"{section_id}.approval.json"

    # -- prepare / approve / send --------------------------------------
    def prepare(self, job_id: str, section_id: str) -> dict:
        policy = self._base_policy()
        policy.require_enabled()
        if not self.session.provider:
            raise OnlineRefused("choose a provider in settings first; nothing can be prepared without a destination")
        job_dir = self._job_dir(job_id)
        section, project, brief, learning = self._section(job_dir, section_id)
        if section.get("status") == "planned":
            raise OnlineRefused("this section was drawn locally; there is nothing to send")
        from ..routing.project import route_section
        route = route_section(self.config, section, self._provider_state())
        if route.get("action") != "offer_online":
            reasons = "; ".join(item["text"] for item in route.get("blockers") or []) or route.get("why", "")
            raise OnlineRefused(f"this section is not eligible for the online path: {reasons}")
        draft = self._draft(brief, section_id)
        if draft is None:
            raise OnlineRefused("the section is not in the brief")
        session_policy = self.session.policy(policy)
        payload = build_section_payload(
            {"id": section["id"], "title": section["title"]}, policy=session_policy, units=project.get("units") or "unitless",
            sources=section.get("sources") or [], contents=self._contents(job_dir),
            conventions=learning.get("online_conventions") or [], section_text=brief.section_text(draft),
            response_format=session_policy.response_format,
        )
        record_path = self._record_path(job_dir, section_id)
        request_id = "req-" + _sha(f"{job_id}:{section_id}:{payload.digest}:{payload.body!r}")[:16]
        record = approval_module.create_request(
            payload, record_path, kind="online_section",
            note="one section of one project; review the exact body before approving",
            extra={"request_id": request_id, "provider": session_policy.provider_kind,
                   "model": session_policy.model, "sent_at": "", "send_count": 0},
        )
        self._log("online", "payload prepared for review", job_id=job_id, section=section_id,
                  digest=payload.digest[:12], bytes=len(payload.body))
        return self._public_record(job_dir, section_id, record, route=route,
                                   can_send=self.state()["send_path"])

    def _public_record(self, job_dir: Path, section_id: str, record: Mapping[str, Any], *,
                       route: Mapping[str, Any] | None = None, can_send: Mapping[str, Any] | None = None) -> dict:
        body = str(record.get("body") or "")
        return {
            "job": job_dir.name, "section": section_id, "request_id": record.get("request_id") or "",
            "status": record.get("status") or "unknown", "digest": record.get("digest") or "",
            "bytes": int(record.get("bytes") or len(body)), "content_class": record.get("content_class") or "",
            "url": record.get("url") or "", "host": record.get("host") or "",
            "provider": record.get("provider") or "", "model": record.get("model") or "",
            "created_at": record.get("created_at") or "", "approved_at": record.get("approved_at") or "",
            "approved_by": record.get("approved_by") or "", "sent_at": record.get("sent_at") or "",
            "send_count": int(record.get("send_count") or 0),
            "preview": record.get("preview") or {}, "body": body,
            "body_sha256": _sha(body),
            "routing": dict(route or {}), "send_path": dict(can_send or {}),
        }

    def _load_record(self, job_dir: Path, section_id: str) -> dict:
        path = self._record_path(job_dir, section_id)
        if not path.is_file():
            raise OnlineRefused("nothing has been prepared for this section yet")
        record = approval_module.load(path)
        return record

    def approve(self, job_id: str, section_id: str, *, request_id: str, digest: str,
                approved_by: str = "engineer at the dashboard") -> dict:
        policy = self._base_policy()
        policy.require_enabled()
        job_dir = self._job_dir(job_id)
        record = self._load_record(job_dir, section_id)
        if str(record.get("request_id") or "") != str(request_id or ""):
            raise OnlineRefused("this approval is for a different request; prepare the payload again")
        if str(digest or "").strip().lower() != str(record.get("digest") or "").lower():
            raise OnlineRefused("the digest does not match this request; nothing was approved")
        if _sha(str(record.get("body") or "")) != str(record.get("digest") or ""):
            raise OnlineRefused("the review record changed after it was written; nothing was approved")
        if record.get("content_class") not in ("public", "synthetic"):
            raise OnlineRefused("only public or synthetic content can be approved")
        if record.get("status") == "sent":
            raise OnlineRefused("this payload was already sent; prepare it again to review a new send")
        name = " ".join(str(approved_by or "").split())[:80] or "engineer at the dashboard"
        updated = approval_module.approve(self._record_path(job_dir, section_id), record["digest"], approved_by=name)
        self._log("online", "payload approved", job_id=job_id, section=section_id,
                  digest=str(record["digest"])[:12], approved_by=name)
        return self._public_record(job_dir, section_id, updated, can_send=self.state()["send_path"])

    def send(self, job_id: str, section_id: str, *, request_id: str, digest: str) -> dict:
        with self._send_lock:
            policy = self._base_policy()
            policy.require_enabled()
            if self._sends >= MAX_SENDS_PER_RUN:
                raise OnlineRefused(f"this server run has reached its send limit ({MAX_SENDS_PER_RUN})")
            state = self.state()["send_path"]
            if not state["available"]:
                raise OnlineRefused("the send path is not open: " + "; ".join(item["text"] for item in state["blockers"]))
            job_dir = self._job_dir(job_id)
            record = self._load_record(job_dir, section_id)
            if str(record.get("request_id") or "") != str(request_id or ""):
                raise OnlineRefused("this send is for a different request; prepare the payload again")
            if str(record.get("digest") or "").lower() != str(digest or "").strip().lower():
                raise OnlineRefused("the digest does not match this request; nothing was sent")
            if record.get("status") != "approved":
                raise OnlineRefused("this payload has no approval yet; approve its exact digest first")
            if _sha(str(record.get("body") or "")) != str(record.get("digest") or ""):
                raise OnlineRefused("the review record changed after approval; nothing was sent")
            session_policy = self.session.policy(policy)
            url = str(record.get("url") or "")
            session_policy.require_host(url)
            netguard.require_allowed(url, purpose="online provider")
            payload = Payload(url=url, host=str(record.get("host") or ""), model=str(record.get("model") or ""),
                              body=str(record.get("body") or "").encode("utf-8"), digest=str(record.get("digest") or ""),
                              preview=dict(record.get("preview") or {}), content_class=str(record.get("content_class") or ""))
            provider = OnlinePlanProvider(session_policy, transport=self.transport)
            try:
                raw = provider.plan(payload, record)
            except OnlineRefused as exc:
                self._mark_send(job_dir, section_id, record, status="failed", error=str(exc))
                raise OnlineRefused(f"the provider call failed and was not retried: {exc}") from exc
            try:
                spec = Spec.from_dict(raw, max_operations=int(self.config.get("planner.max_operations", 500)))
                adjusted, report = apply_rules(spec, self._rules())
                if not report.ok:
                    raise SpecError("; ".join(report.errors))
                primitives = compile_spec(adjusted, library={})
            except (SpecError, PlannerError) as exc:
                self._mark_send(job_dir, section_id, record, status="failed", error=str(exc))
                raise OnlineRefused(f"the provider reply was not a valid drawing and was not retried: {exc}") from exc
            section_dir = job_dir / "sections" / section_id
            section_dir.mkdir(parents=True, exist_ok=True)
            (section_dir / "online-spec.json").write_text(json.dumps(adjusted.to_dict(), ensure_ascii=False, indent=2) + "\n",
                                                          encoding="utf-8")
            from ..backends.svg_backend import render_svg
            (section_dir / "online-preview.svg").write_text(
                render_svg(primitives, title=f"{job_dir.name}/{section_id} (provider)", units=adjusted.units),
                encoding="utf-8")
            self._sends += 1
            updated = self._mark_send(job_dir, section_id, record, status="sent")
            self._log("online", "approved payload sent once", job_id=job_id, section=section_id,
                      host=payload.host, bytes=len(payload.body), digest=payload.digest[:12])
            return {"job": job_dir.name, "section": section_id, "status": "sent",
                    "digest": payload.digest, "sent_at": updated.get("sent_at"),
                    "operations": adjusted.kinds(), "op_count": adjusted.op_count,
                    "preview": f"/api/jobs/{job_dir.name}/sections/{section_id}/online-preview",
                    "spec": adjusted.to_dict(),
                    "note": "validated and previewed; apply it to rebuild the project sheet"}

    def _rules(self) -> dict:
        from ..knowledge import load_rules
        rules_path = self.config.get("paths.rules")
        return dict(load_rules(rules_path if rules_path and Path(rules_path).exists() else None))

    def _mark_send(self, job_dir: Path, section_id: str, record: Mapping[str, Any], *, status: str,
                   error: str = "") -> dict:
        path = self._record_path(job_dir, section_id)
        updated = dict(record)
        updated["status"] = status
        updated["error"] = error
        if status == "sent":
            from datetime import datetime, timezone
            updated["sent_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
            updated["send_count"] = int(record.get("send_count") or 0) + 1
        temp = path.with_suffix(".json.tmp")
        temp.write_text(json.dumps(updated, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temp.replace(path)
        return updated

    # -- apply a validated reply ---------------------------------------
    def apply(self, job_id: str, section_id: str) -> dict:
        job_dir = self._job_dir(job_id)
        self._section(job_dir, section_id)
        precomputed: dict[str, dict] = {}
        for candidate in sorted((job_dir / "sections").glob("*/online-spec.json")):
            try:
                precomputed[candidate.parent.name] = {"spec": json.loads(candidate.read_text(encoding="utf-8")),
                                                     "planner": "online-approved",
                                                     "model": self.session.model or None}
            except json.JSONDecodeError:
                continue
        if section_id not in precomputed:
            raise OnlineRefused("this section has no validated provider reply to apply yet")
        run_path = job_dir / "run.json"
        if not run_path.is_file():
            raise OnlineRefused("this job has no run settings; run the project again")
        settings = json.loads(run_path.read_text(encoding="utf-8"))
        brief = ProjectBrief.load(job_dir / "brief.json")
        runner = ProjectRunner(self.config, log=self.log, references=self.references)
        status = runner.submit(
            brief, title=str(settings.get("title") or ""), units=settings.get("units") or None,
            sheet=settings.get("sheet") or None, backend=str(settings.get("backend") or "svg"),
            planner_names=settings.get("planners") or ["rule_based"], learning_ids=settings.get("learning") or [],
            dry_run=bool(settings.get("dry_run")), model=str(settings.get("model") or ""),
            precomputed_specs=precomputed,
        )
        status["applied_sections"] = sorted(precomputed)
        status["source_job"] = job_dir.name
        return status

    # -- public page import (public demo only) -------------------------
    def _fetch_record_path(self, url: str) -> Path:
        return self.jobs_root / "online-fetch" / f"{_sha(url)[:16]}.approval.json"

    def fetch_prepare(self, url: str) -> dict:
        policy = self._base_policy()
        policy.require_enabled()
        text = str(url or "").strip()
        allowed = {source.url: source for source in load_catalog()}
        if text not in allowed:
            raise OnlineRefused("a live page can only be imported from the curated learning catalog; "
                                "add the file locally instead")
        source = allowed[text]
        request = build_fetch_request(source, policy)
        record = approval_module.create_request(request, self._fetch_record_path(text), kind="public_fetch",
                                               note="one curated public page; the text is stored as a reference")
        return {"url": text, "title": source.name, "digest": request.digest,
                "status": record.get("status"), "host": request.host,
                "note": "approve the digest, then import once"}

    def fetch_approve(self, url: str, digest: str) -> dict:
        self._base_policy().require_enabled()
        record = approval_module.approve(self._fetch_record_path(str(url).strip()), digest, approved_by="engineer")
        return {"url": url, "status": record["status"], "digest": record["digest"]}

    def fetch_run(self, url: str, digest: str) -> dict:
        policy = self._base_policy()
        policy.require_enabled()
        text = str(url or "").strip()
        path = self._fetch_record_path(text)
        record = approval_module.load(path)
        approval_module.check(record, digest)
        if record.get("status") == "imported":
            raise OnlineRefused("this page was already imported; approve it again for another import")
        source = {item.url: item for item in load_catalog()}[text]
        request = build_fetch_request(source, policy)
        netguard.require_allowed(request.url, purpose="public source fetch")
        fetcher = PublicSourceFetcher(policy, transport=self.transport)
        result = fetcher.fetch(request, record)
        clean = _sanitize_page(result["text"])
        stored = None
        if self.references is not None:
            stored = self.references.add_imported_page(text, title=source.name, text=clean,
                                                      sha256=result["sha256"])
        record["status"] = "imported"
        temp = path.with_suffix(".json.tmp")
        temp.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temp.replace(path)
        self._log("online", "curated public page imported as a reference", url=text, sha256=result["sha256"][:12])
        return {"url": text, "bytes": result["bytes"], "sha256": result["sha256"], "chars": len(clean),
                "reference": stored, "note": "stored as public reference text; the page is never attached to a "
                                             "company payload"}

    def _log(self, stage: str, message: str, **fields: Any) -> None:
        if self.log is not None:
            self.log.event(stage, message, **fields)
