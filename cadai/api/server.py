"""Loopback HTTP API and the dashboard it serves.

Default bind is 127.0.0.1: nothing is exposed to the network. Binding to a
non-loopback address requires ``api.allow_remote: true`` plus a shared token,
because that is a deliberate change of exposure the company must own.

The page can: draw one request, read an approved folder, run a project, run a
bundled synthetic demo, hold a provider key in this process's memory, prepare
and approve one exact payload, send it once, apply the reply, keep a bounded
reference library, and search the company's read-only history. It cannot:
approve by accident, send in company mode, reach a destination that is not in
the catalog, or send without an approval for the exact bytes.

Cross-origin defence, in layers:
* the ``Host`` header must be this loopback server (a DNS-rebinding request fails);
* ``Sec-Fetch-Site`` must be same-origin when a browser sends it;
* an ``Origin`` header must match this server;
* every POST must be ``application/json``, which a cross-site form cannot send;
* the credential and egress endpoints also require ``X-Cadai-Csrf: 1``;
* no CORS headers are ever emitted, and OPTIONS is refused, so a preflight fails.
"""
from __future__ import annotations

import json
import mimetypes
import re
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from .. import __version__
from ..backends import describe_backends
from ..demo_projects import DemoError, listing as demo_listing
from ..demo_projects import run as demo_run
from ..executor import JobPool, normalise_limits
from ..export import dxf_path, formats as export_formats, print_page, print_svg, spec_primitives
from ..history import CompanyArchive
from ..intake import run_intake
from ..intake.brief import ProjectBrief
from ..intake.policy import ApprovedRoots, IntakeError
from ..jobs import JobManager, JobRequest
from ..learning import available_tags, load_catalog, select
from ..library import LibraryError, ReferenceLibrary
from ..netguard import OfflineViolation, guard_status, is_loopback
from ..online.credentials import ProviderSession
from ..online.policy import OnlineRefused
from ..online.service import OnlineService
from ..planner.ollama import OllamaPlanner
from ..project import ProjectRunner
from ..routing import summary as routing_summary
from ..routing.project import route_sections
from ..runlog import RunLog
from ..specification import UNITS, schema
from ..knowledge import SpecError

MAX_BODY = 2 * 1024 * 1024
MAX_PROMPT_CHARS = 4000
MAX_INTAKE_FOLDERS = 4
JOB_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}\Z")
SECTION_RE = re.compile(r"[A-Za-z0-9_\-\u0600-\u06FF]{1,64}\Z")
CONTENT_TYPES = {".svg": "image/svg+xml", ".json": "application/json", ".dgn": "application/octet-stream",
                 ".dxf": "application/dxf", ".md": "text/markdown", ".txt": "text/plain"}
# The endpoints that hold a secret or open an egress path also need the custom header.
SENSITIVE_PREFIXES = ("/api/provider", "/api/online/", "/api/library", "/api/history/refresh",
                      "/api/demo/run", "/api/tree/move", "/api/company/archive", "/api/db/")


def _section_rows(job: dict) -> list[dict]:
    rows = []
    routes = {"rule_based": "deterministic", "requirement_executor": "deterministic",
              "ollama": "local_model", "online": "online", "online-approved": "online"}
    for section in job.get("sections") or []:
        decision = section.get("routing") or {}
        rows.append({"id": section["id"], "title": section.get("title"), "state": section.get("status"),
                     "route": routes.get(section.get("planner"), "not recorded" if section.get("attempts") else "not run"),
                     "reason": decision.get("why") or section.get("error") or ""})
    rows.extend({"id": row.get("id"), "title": row.get("title"), "state": "skipped", "route": "not run",
                 "reason": row.get("reason")} for row in job.get("sections_skipped") or [])
    return rows


class ApiError(Exception):
    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


def _json_default(value: Any):
    return str(value)


class Handler(BaseHTTPRequestHandler):
    server_version = f"cadai/{__version__}"
    protocol_version = "HTTP/1.1"
    manager: JobManager
    config: Any
    web_root: Path | None
    token: str | None
    online: OnlineService
    pool: JobPool
    references: ReferenceLibrary
    archive: CompanyArchive

    def log_message(self, fmt: str, *args: Any) -> None:
        if getattr(self, "manager", None) is not None:
            self.manager.log.event("http", fmt % args, level="debug")

    # -- responses -----------------------------------------------------
    def _send(self, status: int, body: bytes, content_type: str, extra: dict | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
                         "script-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; "
                         "form-action 'none'")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, status: int, payload: Any) -> None:
        self._send(status, json.dumps(payload, ensure_ascii=False, default=_json_default).encode("utf-8"),
                   "application/json; charset=utf-8")

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            raise ApiError("a JSON body is required")
        if length > MAX_BODY:
            raise ApiError("request body is too large", 413)
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ApiError(f"invalid JSON: {exc.msg}") from exc
        if not isinstance(data, dict):
            raise ApiError("body must be a JSON object")
        return data

    # -- request guards ------------------------------------------------
    def _port(self) -> int:
        return int(self.server.server_address[1])

    def _hosts(self) -> set[str]:
        port = self._port()
        return {f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}"}

    def _check_host(self) -> None:
        host = (self.headers.get("Host") or "").strip().lower()
        if host and host not in self._hosts():
            raise ApiError("this API only answers on its own loopback address", 403)

    def _check_origin(self) -> None:
        site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if site and site not in ("same-origin", "none"):
            raise ApiError("cross-site request refused", 403)
        origin = (self.headers.get("Origin") or "").strip()
        if not origin:
            return
        parts = urlsplit(origin)
        if parts.scheme not in ("http", "https") or f"{parts.netloc}".lower() not in self._hosts():
            raise ApiError("cross-origin request refused", 403)

    def _check_json(self) -> None:
        content_type = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if content_type != "application/json":
            raise ApiError("POST bodies must be application/json", 415)

    def _check_csrf(self, path: str) -> None:
        if path.startswith(SENSITIVE_PREFIXES) and self.headers.get("X-Cadai-Csrf") != "1":
            raise ApiError("this endpoint needs the dashboard's X-Cadai-Csrf header", 403)

    def _authorised(self) -> bool:
        if not self.token:
            return True
        return self.headers.get("X-Cadai-Token") == self.token

    # -- dispatch ------------------------------------------------------
    def do_GET(self) -> None:  # noqa: N802 - http.server API
        parts = urlsplit(self.path)
        path = unquote(parts.path)
        query = parse_qs(parts.query)
        try:
            self._check_host()
            if path.startswith("/api/"):
                if not self._authorised():
                    raise ApiError("missing or wrong X-Cadai-Token", 401)
                self._api_get(path, query)
                return
            self._static(path)
        except ApiError as exc:
            self._json(exc.status, {"error": str(exc)})
        except (OfflineViolation, LibraryError) as exc:
            self._json(403, {"error": str(exc)})
        except OnlineRefused as exc:
            self._json(400, {"error": str(exc)})
        except Exception as exc:  # pragma: no cover - defensive
            self._json(500, {"error": f"internal error: {exc}"})

    def do_HEAD(self) -> None:  # noqa: N802
        self.do_GET()

    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(405)
        self.send_header("Allow", "GET, HEAD, POST, DELETE")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_DELETE(self) -> None:  # noqa: N802
        path = unquote(urlsplit(self.path).path)
        try:
            self._check_host()
            if not path.startswith("/api/"):
                raise ApiError("not found", 404)
            if not self._authorised():
                raise ApiError("missing or wrong X-Cadai-Token", 401)
            self._check_origin()
            if self.headers.get("X-Cadai-Csrf") != "1":
                raise ApiError("this endpoint needs the dashboard's X-Cadai-Csrf header", 403)
            if path == "/api/rules":
                rule_id = (parse_qs(urlsplit(self.path).query).get("id") or [""])[0].strip()
                if not rule_id:
                    raise ApiError("send the rule id as ?id=", 400)
                removed = self.manager.learned.remove(rule_id)
                self.manager.rules.update(self.manager.learned.overrides())
                self._json(200 if removed else 404, {"removed": removed, "state": self.manager.learned.to_dict()})
                return
            if path.startswith("/api/jobs/"):
                job_id = path[len("/api/jobs/"):].strip("/")
                if not JOB_RE.fullmatch(job_id):
                    raise ApiError("bad job id", 400)
                result = self.manager.delete(job_id)
                self._json(200 if result.get("deleted") else 409, result)
                return
            raise ApiError("not found", 404)
        except ApiError as exc:
            self._json(exc.status, {"error": str(exc)})
        except Exception as exc:  # pragma: no cover - defensive
            self._json(500, {"error": f"internal error: {exc}"})

    def do_POST(self) -> None:  # noqa: N802
        path = unquote(urlsplit(self.path).path)
        try:
            self._check_host()
            if not path.startswith("/api/"):
                raise ApiError("not found", 404)
            if not self._authorised():
                raise ApiError("missing or wrong X-Cadai-Token", 401)
            self._check_origin()
            self._check_json()
            self._check_csrf(path)
            self._api_post(path, parse_qs(urlsplit(self.path).query))
        except ApiError as exc:
            self._json(exc.status, {"error": str(exc)})
        except IntakeError as exc:
            self._json(403, {"error": str(exc)})
        except (OfflineViolation, LibraryError) as exc:
            self._json(403, {"error": str(exc)})
        except OnlineRefused as exc:
            self._json(400, {"error": str(exc)})
        except Exception as exc:  # pragma: no cover - defensive
            self._json(500, {"error": f"internal error: {exc}"})

    # -- shared helpers ------------------------------------------------
    def _approved_roots(self) -> ApprovedRoots:
        try:
            return ApprovedRoots.from_config(self.config)
        except IntakeError as exc:
            raise ApiError(
                f"{exc}. Approve it first with `python3 -m cadai.cli approve-root --path <folder> "
                "--label <name>` (or add it under intake.roots in config/cadai.config.json) and restart "
                "the server; a folder is never read without being approved first.", 409) from exc

    def _configured_roots(self) -> list[dict]:
        rows: list[dict] = []
        for index, entry in enumerate(self.config.get("intake.roots") or []):
            if isinstance(entry, str):
                label, path, content = "", entry, "company"
            elif isinstance(entry, dict):
                label, path, content = str(entry.get("label") or ""), str(entry.get("path") or ""), str(entry.get("content") or "company")
            else:
                continue
            candidate = Path(path).expanduser()
            rows.append({"label": label or f"root{index + 1}", "path": str(candidate),
                         "exists": candidate.is_dir(), "content": content})
        return rows

    def _record_summary(self, job_id: str, section_id: str) -> dict | None:
        if not JOB_RE.match(job_id) or not SECTION_RE.match(section_id):
            return None
        path = Path(self.manager.jobs_root) / job_id / "online" / f"{section_id}.approval.json"
        if not path.is_file():
            return None
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        return {"status": raw.get("status"), "digest": raw.get("digest"), "request_id": raw.get("request_id"),
                "bytes": raw.get("bytes"), "content_class": raw.get("content_class"),
                "sent_at": raw.get("sent_at"), "send_count": raw.get("send_count"),
                "approved_at": raw.get("approved_at"), "host": raw.get("host"), "model": raw.get("model")}

    def _job_status(self, job_id: str) -> dict:
        status = self.manager.get(job_id)
        if status is None:
            raise ApiError("job not found", 404)
        info = self.pool.info(job_id)
        if info:
            status["queue"] = {**dict(status.get("queue") or {}), **info}
        if status.get("kind") == "project":
            provider_state = self.online._provider_state()
            routes = route_sections(self.config, status.get("sections") or [], provider_state)
            status["routing"] = routes
            status["routing_summary"] = routing_summary(routes.values())
            for section in status.get("sections") or []:
                section["routing"] = routes.get(section.get("id"), {})
                section["online_record"] = self._record_summary(job_id, str(section.get("id")))
            send_path = self.online.state()["send_path"]
            status["online_state"] = {"available": send_path["available"], "blockers": send_path["blockers"],
                                      "mode": self.online.state()["mode"]}
        return status

    # -- export --------------------------------------------------------
    def _export(self, job_id: str, what: str, query: dict) -> None:
        """Serve the exports this build really produces. Nothing here invents a format."""
        if not JOB_RE.match(job_id):
            raise ApiError("bad job id", 400)
        job_dir = Path(self.manager.jobs_root) / job_id
        status = self.manager.get(job_id)
        if status is None or not job_dir.is_dir():
            raise ApiError("job not found", 404)
        units = str(status.get("units") or "unitless")
        if what == "formats":
            self._json(200, export_formats(job_id, job_dir, units=units, library=self.manager.library))
            return
        if what == "print":
            try:
                _svg, page = print_svg(job_dir, units=units, library=self.manager.library,
                                       title=str(status.get("title") or job_id))
            except Exception as exc:
                raise ApiError(f"nothing to print: {exc}", 409) from exc
            auto = (query.get("auto") or ["1"])[0] not in ("0", "false", "no")
            page_html = print_page(_svg, page, title=str(status.get("title") or job_id), units=units,
                                   auto_print=auto)
            self._send(200, page_html.encode("utf-8"), "text/html; charset=utf-8")
            self.manager.log.event("export", "print page served", job_id=job_id, page_mm=page.get("width_mm"))
            return
        if what == "svg":
            if (query.get("sheet") or ["0"])[0] in ("1", "true", "yes"):
                # The exact sheet-sized drawing the print page embeds.
                try:
                    svg, _page = print_svg(job_dir, units=units, library=self.manager.library,
                                           title=str(status.get("title") or job_id))
                except Exception as exc:
                    raise ApiError(f"nothing to print: {exc}", 409) from exc
                self._send(200, svg.encode("utf-8"), "image/svg+xml; charset=utf-8")
                return
            source = self.manager.preview(job_id)
            if source is None:
                raise ApiError("this job has no preview to export", 404)
            self._send(200, source.read_bytes(), "image/svg+xml; charset=utf-8",
                       {"Content-Disposition": f'attachment; filename="{job_id}.svg"'})
            return
        if what == "dxf":
            spec, primitives = spec_primitives(job_dir, self.manager.library)
            if spec is None or not primitives:
                raise ApiError("this job has no drawing spec, so no DXF can be built from it", 409)
            try:
                target = dxf_path(job_dir, spec=spec, primitives=primitives, log=self.manager.log)
            except Exception as exc:
                raise ApiError(f"the DXF writer failed: {exc}", 500) from exc
            self._send(200, target.read_bytes(), "application/dxf",
                       {"Content-Disposition": f'attachment; filename="{job_id}.dxf"'})
            self.manager.log.event("export", "dxf exported from the job spec", job_id=job_id,
                                   bytes=target.stat().st_size)
            return
        raise ApiError("unknown export format", 404)

    # -- GET -----------------------------------------------------------
    def _api_get(self, path: str, query: dict) -> None:
        if self.command in ("GET", "HEAD") and path in (
                "/api/tree/move", "/api/db/test", "/api/db/query", "/api/plan", "/api/tree"):
            raise ApiError("use POST for this endpoint", 405)
        # Read-only routes live in the POST dispatcher below for historical
        # reasons; serve them here too, so a GET gets a GET.
        if path in ("/api/tree/roots", "/api/db/status", "/api/v8i"):
            return self._api_post(path, query)
        if path == "/api/company/archive" and self.command in ("GET", "HEAD"):
            from ..history import CompanyArchive
            self._json(200, CompanyArchive(self.manager.config, store=None).status())
            return
        if path == "/api/health":
            online = self.online.state()
            self._json(200, {"status": "ok", "version": __version__, "network": guard_status(),
                             "backends": describe_backends(), "storage": self.manager.store_stats(),
                             "pool": self.pool.stats(),
                             "limits": normalise_limits(self.config.get("api.limits")),
                             "online": {"mode": online["mode"], "send_path": online["send_path"]["available"],
                                        "provider": online["provider"]["provider"],
                                        "key_configured": online["provider"]["key_configured"]},
                             "history": {key: self.archive.status()[key] for key in ("state", "indexed_at", "files_indexed")},
                             "library": {"count": self.references.listing()["count"]}})
            return
        if path == "/api/config":
            self._json(200, {"config": self.config.to_dict(), "units": list(UNITS),
                             "backends": describe_backends(), "planners": ["rule_based", "ollama"],
                             "network": guard_status(), "storage": self.manager.store_stats()})
            return
        if path == "/api/schema":
            self._json(200, schema())
            return
        if path == "/api/jobs":
            limit = int((query.get("limit") or ["12"])[0])
            jobs = []
            for row in self.manager.list(limit):
                info = self.pool.info(row.get("job_id") or "")
                queue = {**dict(row.get("queue") or {}), **info}
                stage = (row.get("stages") or [{}])[-1]
                jobs.append({"stage_at": stage.get("at"), "stage_detail": stage.get("detail"), "job_id": row.get("job_id"), "state": row.get("state"), "stage": row.get("stage"),
                             "backend": row.get("backend"), "planner": row.get("planner"),
                             "title": row.get("title"), "created_at": row.get("created_at"),
                             "kind": row.get("kind"), "queue": queue,
                             "routing_summary": row.get("routing_summary"),
                             "sections": len(row.get("sections") or []),
                             "sections_skipped": len(row.get("sections_skipped") or []),
                             "progress": row.get("progress") or {},
                             "coverage": row.get("coverage"),
                             "route_note": row.get("route_note"),
                             "items": row.get("items"),
                             "edits": row.get("edits"),
                             "subtasks": row.get("subtasks") or _section_rows(row),
                             "error": row.get("error")})
            self._json(200, {"jobs": jobs})
            return
        if path.startswith("/api/jobs/"):
            rest = path[len("/api/jobs/"):].split("/")
            job_id = rest[0]
            if not JOB_RE.fullmatch(job_id):
                raise ApiError("bad job id", 400)
            tail = rest[1] if len(rest) > 1 else ""
            if tail == "request" and len(rest) == 2:
                status = self._job_status(job_id)
                root = self.manager.jobs_root.resolve()
                request_path = (root / job_id / "request.json").resolve()
                if request_path.parent != root / job_id or not request_path.is_file():
                    raise ApiError("no editable request is stored for that job", 404)
                data = json.loads(request_path.read_text(encoding="utf-8"))
                if data.get("spec_supplied") or (status.get("kind") == "project" and not data.get("intake")):
                    raise ApiError("this job has no editable composer inputs", 409)
                keys = ("prompt", "units", "backend", "title", "planner", "model", "timeout", "sheet",
                        "intake", "learning", "dry_run", "planners")
                self._json(200, {key: data[key] for key in keys if key in data})
                return
            if not tail:
                self._json(200, self._job_status(job_id))
                return
            if tail == "sections" and len(rest) >= 4 and rest[3] in ("preview", "online-preview"):
                section = rest[2]
                if not SECTION_RE.match(section):
                    raise ApiError("bad section id", 400)
                name = "preview.svg" if rest[3] == "preview" else "online-preview.svg"
                path_obj = Path(self.manager.jobs_root) / job_id / "sections" / section / name
                if not path_obj.is_file():
                    raise ApiError("no preview for this section", 404)
                self._send(200, path_obj.read_bytes(), "image/svg+xml; charset=utf-8")
                return
            if tail == "export" and len(rest) >= 3:
                self._export(job_id, rest[2], query)
                return
            if tail == "preview":
                path_obj = self.manager.preview(job_id)
                if path_obj is None:
                    raise ApiError("no preview for this job", 404)
                self._send(200, path_obj.read_bytes(), "image/svg+xml; charset=utf-8")
                return
            if tail == "artifact":
                path_obj = self.manager.artifact(job_id)
                if path_obj is None:
                    raise ApiError("no artifact for this job", 404)
                mime = CONTENT_TYPES.get(path_obj.suffix.lower(), "application/octet-stream")
                self._send(200, path_obj.read_bytes(), mime,
                           {"Content-Disposition": f'attachment; filename="{path_obj.name}"'})
                return
            if tail == "log":
                limit = int((query.get("limit") or ["80"])[0])
                self._json(200, {"events": self.manager.log.tail(limit, job_id=job_id)})
                return
            raise ApiError("not found", 404)
        if path == "/api/rules":
            self._json(200, self.manager.learned.to_dict())
            return
        if path == "/api/model/probe":
            model = (query.get("model") or [""])[0].strip()
            local = self.config.get("network.local_model") or {}
            deadline = int(self.config.get("planner.timeout", 120) or 120)
            planner = OllamaPlanner(host=local.get("host", "127.0.0.1"), port=int(local.get("port", 11434)),
                                    model=model, timeout=deadline)
            wait = int((query.get("timeout") or ["45"])[0])
            self._json(200, planner.probe(model=model, timeout=max(5, min(wait, 120))))
            return
        if path == "/api/project/roots":
            self._json(200, {"roots": self._configured_roots(),
                             "limits": dict(self.config.get("intake.limits") or {}),
                             "planners": ["rule_based", "ollama"], "model": self.config.get("project.model") or "",
                             "jobs": str(self.manager.jobs_root),
                             "demo": demo_listing()})
            return
        if path == "/api/demo/projects":
            self._json(200, {"projects": demo_listing(), "note": "bundled synthetic folders only; no path is accepted"})
            return
        if path == "/api/learning":
            if query.get("tags"):
                self._json(200, {"tags": available_tags()})
                return
            text = (query.get("q") or [""])[0].strip()
            tag = (query.get("tag") or [""])[0].strip()
            limit = max(1, min(int((query.get("limit") or ["6"])[0]), 30))
            entries = select(text, tags=[tag] if tag else [], limit=limit) if (text or tag) else load_catalog()[:limit]
            self._json(200, {"query": text, "tag": tag, "tags": available_tags(),
                             "sources": [entry.to_dict() for entry in entries]})
            return
        if path == "/api/library":
            self._json(200, self.references.listing())
            return
        if path == "/api/plan":
            payload = self._read_json()
            from ..requirements import extract
            from ..routing import route_requirements
            prompt = str(payload.get("prompt") or "")
            requirements = extract(prompt)
            state = self.online.state() if hasattr(self, "online") else {}
            provider = bool(state.get("configured") or state.get("provider"))
            routes = route_requirements(requirements,
                                        content=str(payload.get("content") or "company"),
                                        model_configured=bool(self.manager.config.get("project.model") or True),
                                        provider_configured=provider)
            self._json(200, {"applicable": bool(requirements), **routes})
            return
        if path == "/api/tree":
            from .. import files as tree_files
            payload = self._read_json()
            try:
                report = tree_files.tree(self.manager.config, str(payload.get("root") or ""),
                                         str(payload.get("path") or ""))
            except tree_files.FileError as exc:
                self._json(422, {"ok": False, "error": str(exc)})
                return
            self._json(200, {"ok": True, **report})
            return
        if path == "/api/tree/move":
            from .. import files as tree_files
            payload = self._read_json()
            try:
                result = tree_files.move(self.manager.config, str(payload.get("root") or ""),
                                         str(payload.get("from") or ""), str(payload.get("to") or ""))
            except (tree_files.FileError, OSError) as exc:
                self._json(422, {"ok": False, "error": str(exc)})
                return
            self._json(200, {"ok": True, **result})
            return
        if path == "/api/company/archive":
            from ..history import CompanyArchive
            payload = self._read_json()
            candidate = str(payload.get("path") or "").strip()
            archive = CompanyArchive(self.manager.config, store=None)
            if candidate:
                folder = Path(candidate).expanduser()
                if not folder.is_dir():
                    self._json(422, {"ok": False, "error": f"{folder} is not a folder on this machine"})
                    return
                approved = [Path(str(row.get("path"))).expanduser().resolve()
                            for row in (self.manager.config.get("intake.roots") or [])
                            if isinstance(row, dict) and row.get("path")]
                resolved = folder.resolve()
                if approved and not any(resolved == root or root in resolved.parents for root in approved):
                    self._json(422, {"ok": False,
                                     "error": "that folder is not inside an approved intake root; approve it first "
                                              "so nothing outside the approved folders is read"})
                    return
                state = archive._state()
                state["path"] = str(resolved)
                archive._save_state(state)
            self._json(200, {"ok": True, **archive.status()})
            return
        if path == "/api/db/test":
            from .. import db as company_db
            report = company_db.test(self.manager.config)
            self._json(200 if report.get("ok") else 422, report)
            return
        if path == "/api/db/query":
            from .. import db as company_db
            payload = self._read_json()
            try:
                result = company_db.query(self.manager.config, str(payload.get("sql") or ""),
                                          limit=int(payload.get("limit") or 0) or None)
            except (company_db.DbError, company_db.DbNotConfigured, OfflineViolation) as exc:
                self._json(422, {"ok": False, "error": str(exc)})
                return
            self._json(200, {"ok": True, **result})
            return
        if path == "/api/provider":
            self._json(200, self.online.state())
            return
        if path == "/api/online/state":
            self._json(200, self.online.state())
            return
        if path == "/api/history":
            self._json(200, {"status": self.archive.status()})
            return
        if path == "/api/history/search":
            text = (query.get("q") or [""])[0].strip()
            limit = max(1, min(int((query.get("limit") or ["5"])[0]), 20))
            self._json(200, self.archive.search(text, limit=limit))
            return
        if path == "/api/knowledge/search":
            text = (query.get("q") or [""])[0]
            limit = int((query.get("limit") or ["3"])[0])
            self._json(200, {"query": text, "results": self.manager.search(text, limit=limit),
                             "store": self.manager.store_stats()})
            return
        raise ApiError("not found", 404)

    # -- POST ----------------------------------------------------------
    def _api_post(self, path: str, query: dict) -> None:
        if path in ("/api/plan", "/api/tree", "/api/tree/move", "/api/db/test", "/api/db/query",
                    "/api/company/archive"):
            return self._api_get(path, query)
        wants_async = (query.get("async") or ["0"])[0] in ("1", "true", "yes")
        if path == "/api/rules":
            payload = self._read_json()
            rules = payload.get("rules") if isinstance(payload.get("rules"), dict) else {
                key: payload[key] for key in ("min_text_height_mm", "default_layer", "min_line_length_mm",
                                              "require_sheet", "units_allowed") if key in payload}
            try:
                entry = self.manager.learned.add(rules, job_id=str(payload.get("job_id") or ""),
                                                 rating=payload.get("rating"), note=str(payload.get("note") or ""),
                                                 item=str(payload.get("item") or ""))
            except SpecError as exc:
                raise ApiError(str(exc), 400) from exc
            self.manager.rules.update(self.manager.learned.overrides())
            self._json(200, {"saved": entry, "state": self.manager.learned.to_dict()})
            return
        if path == "/api/jobs":
            payload = self._read_json()
            try:
                request = JobRequest.coerce(payload)
            except ValueError as exc:
                raise ApiError(str(exc)) from exc
            if not request.prompt and request.spec is None:
                raise ApiError("send a prompt or a spec")
            if request.prompt and len(request.prompt) > MAX_PROMPT_CHARS:
                raise ApiError(
                    f"a single request is limited to {MAX_PROMPT_CHARS} characters (this one is "
                    f"{len(request.prompt)}). Nothing is trimmed: split it, or put the text in a folder and "
                    "run it as a project so each section gets its own call.")
            self._check_revision(request.base_job_id, project=False)
            status = self.manager.submit_async(request, self.pool) if wants_async else self.manager.submit(request)
            self._json(202 if wants_async else (200 if status["state"] in ("succeeded", "partial", "planned") else 422), status)
            return
        if path == "/api/tree/roots":
            from .. import files as tree_files
            self._json(200, {"roots": tree_files.roots(self.manager.config)})
            return
        if path == "/api/company/archive":
            from ..history import CompanyArchive
            self._json(200, CompanyArchive(self.manager.config, store=None).status())
            return
        if path == "/api/db/status":
            from .. import db as company_db
            self._json(200, company_db.status(self.manager.config))
            return
        if path == "/api/v8i":
            from .. import v8i as v8i_ready
            self._json(200, v8i_ready.probe(self.manager.config))
            return
        if path == "/api/knowledge/index":
            payload = self._read_json()
            fixtures = Path(str(payload.get("fixtures") or "")).resolve()
            root = Path(self.manager.config.root).resolve()
            if root not in fixtures.parents and fixtures != root:
                raise ApiError("fixtures must live inside the project folder", 403)
            from ..retrieval import index_fixtures
            count = index_fixtures(fixtures, self.manager.store) if self.manager.store else 0
            self._json(200, {"indexed": count, "store": self.manager.store_stats()})
            return
        if path.startswith("/api/jobs/") and path.endswith("/cancel"):
            job_id = path[len("/api/jobs/"):-len("/cancel")].strip("/")
            if not JOB_RE.fullmatch(job_id):
                raise ApiError("bad job id", 400)
            result = self.manager.cancel(job_id)
            self._json(200 if result.get("cancelled") else 409, result)
            return
        if path == "/api/project/intake":
            self._json(200, self._intake())
            return
        if path == "/api/project/run":
            self._json(200, self._run_project(wants_async))
            return
        if path == "/api/provider":
            payload = self._read_json()
            described = self.online.session.configure(provider=str(payload.get("provider") or ""),
                                                      model=str(payload.get("model") or ""),
                                                      key=str(payload.get("key") or ""))
            self._json(200, {"provider": described, "state": self.online.state(),
                             "note": "the key is held in this server run's memory only and never written to disk"})
            return
        if path == "/api/provider/clear":
            self.online.session.clear()
            self._json(200, {"provider": self.online.session.describe(), "state": self.online.state()})
            return
        if path.startswith("/api/online/"):
            payload = self._read_json()
            job_id = str(payload.get("job_id") or "")
            section_id = str(payload.get("section_id") or "")
            action = path[len("/api/online/"):]
            if action == "prepare":
                self._json(200, self.online.prepare(job_id, section_id))
                return
            if action == "approve":
                self._json(200, self.online.approve(job_id, section_id, request_id=str(payload.get("request_id") or ""),
                                                    digest=str(payload.get("digest") or ""),
                                                    approved_by=str(payload.get("approved_by") or "")))
                return
            if action == "send":
                self._json(200, self.online.send(job_id, section_id, request_id=str(payload.get("request_id") or ""),
                                                 digest=str(payload.get("digest") or "")))
                return
            if action == "apply":
                status = self.online.apply(job_id, section_id)
                self._json(200 if status.get("state") in ("succeeded", "partial", "planned") else 422, status)
                return
            raise ApiError("not found", 404)
        if path.startswith("/api/library"):
            payload = self._read_json()
            action = path[len("/api/library"):].strip("/")
            if action == "upload":
                result = self.references.add_uploads(payload.get("files") or [],
                                                     content_class=str(payload.get("content_class") or "company"))
                self._json(200, {**result, "listing": self.references.listing()})
                return
            if action == "paths":
                result = self.references.add_paths(payload.get("paths") or [], title=str(payload.get("title") or ""),
                                                   content_class=str(payload.get("content_class") or ""))
                self._json(200, {**result, "listing": self.references.listing()})
                return
            if action == "link":
                result = self.references.add_link(str(payload.get("url") or ""), title=str(payload.get("title") or ""),
                                                  note=str(payload.get("note") or ""))
                self._json(200, {"added": result, "listing": self.references.listing()})
                return
            if action == "remove":
                self._json(200, {**self.references.remove(str(payload.get("id") or "")),
                                 "listing": self.references.listing()})
                return
            if action == "fetch/prepare":
                self._json(200, self.online.fetch_prepare(str(payload.get("url") or "")))
                return
            if action == "fetch/approve":
                self._json(200, self.online.fetch_approve(str(payload.get("url") or ""),
                                                          str(payload.get("digest") or "")))
                return
            if action == "fetch/run":
                self._json(200, self.online.fetch_run(str(payload.get("url") or ""), str(payload.get("digest") or "")))
                return
            raise ApiError("not found", 404)
        if path == "/api/history/refresh":
            self._json(200, self.archive.refresh())
            return
        if path == "/api/demo/run":
            payload = self._read_json()
            name = str(payload.get("project") or "")
            try:
                status = demo_run(name, self.config, backend=str(payload.get("backend") or "svg"),
                                  planners=[str(payload.get("planner") or "rule_based")],
                                  model=str(payload.get("model") or ""),
                                  dry_run=bool(payload.get("dry_run", False)), log=self.manager.log,
                                  references=self.references, async_run=wants_async, pool=self.pool,
                                  session=self.online.session)
            except DemoError as exc:
                raise ApiError(str(exc), 404) from exc
            if wants_async:
                self._json(202, status)
                return
            self._json(200 if status.get("state") in ("succeeded", "partial", "planned") else 422,
                       self._job_status(status["job_id"]))
            return
        raise ApiError("not found", 404)

    # -- project actions -----------------------------------------------
    def _intake(self) -> dict:
        payload = self._read_json()
        # A folder may be named by path, and several folders may be named at once.
        # Every one of them has to sit inside an approved root, and the intake
        # limits are a single budget shared by all of them.
        raw_paths = [str(item).strip() for item in (payload.get("paths") or []) if str(item).strip()]
        if not raw_paths and str(payload.get("path") or "").strip():
            raw_paths = [str(payload.get("path")).strip()]
        if not raw_paths:
            raise ApiError("give the path of a folder inside an approved root")
        if len(raw_paths) > MAX_INTAKE_FOLDERS:
            raise ApiError(f"at most {MAX_INTAKE_FOLDERS} folders per project; {len(raw_paths)} were given. "
                           "The intake budget is shared, so more folders means less of each.", 400)
        approved = self._approved_roots()
        entries: list[dict] = []
        for raw_path in raw_paths:
            root, real = approved.locate(raw_path)
            if not real.is_dir():
                raise ApiError(f"{real} is not a folder", 400)
            entries.append({"label": root.label, "path": str(real)})
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        out_dir = Path(self.manager.jobs_root) / f"intake-{stamp}"
        limits = dict(self.config.get("intake.limits") or {})
        manifest = run_intake(entries, limits=limits, out_dir=out_dir,
                              title=str(payload.get("title") or ""))
        brief = manifest["brief"]
        self.manager.log.event("intake", "approved folder read", path=str(real), root=root.label,
                               files_read=len(manifest["sources"]))
        conflicts = self._source_conflicts(manifest["sources"])
        return {"intake": str(out_dir), "folders": entries,
                "root": {"label": entries[0]["label"], "path": entries[0]["path"]},
                "folder": entries[0]["path"],
                "conflicts": conflicts,
                "files_listed": len(manifest["scan"]["files"]),
                "files_read": len(manifest["sources"]), "skipped": manifest["scan"]["skipped"],
                "title": brief["title"], "units": brief["units"], "requirements": len(brief["requirements"]),
                "sections": [{"id": item["id"], "title": item["title"],
                              "requirements": len(item.get("requirement_ids") or [])} for item in brief["sections"]],
                "errors": manifest["errors"][:10], "notes": brief["notes"], "limits": manifest["limits"]}

    @staticmethod
    def _source_conflicts(sources: list[dict]) -> list[dict]:
        """The same relative file, from two folders, with different contents.

        Nothing is merged and nothing is picked: both are reported so the engineer
        decides. Identical duplicates are not a conflict.
        """
        seen: dict[str, list[dict]] = {}
        for source in sources:
            seen.setdefault(str(source.get("path") or ""), []).append(source)
        conflicts: list[dict] = []
        for rel, rows in seen.items():
            digests = {str(row.get("sha256") or "") for row in rows}
            if len(rows) > 1 and len(digests) > 1:
                conflicts.append({"path": rel,
                                  "roots": [str(row.get("root") or "") for row in rows],
                                  "digests": sorted(digest[:12] for digest in digests),
                                  "note": "the same relative file differs between folders; both were read, "
                                          "nothing was chosen for you"})
        return conflicts

    def _check_revision(self, job_id: str, *, project: bool) -> None:
        if not job_id:
            return
        if not JOB_RE.fullmatch(job_id):
            raise ApiError("invalid revision source", 400)
        source = self.manager.get(job_id)
        if not source or (source.get("kind") == "project") != project:
            raise ApiError("the source task is missing or is a different kind of job", 409)
        if source.get("state") in ("queued", "running"):
            raise ApiError("wait for the task to finish before making a revision", 409)

    def _run_project(self, wants_async: bool) -> dict:
        payload = self._read_json()
        if len(str(payload.get("prompt") or "")) > MAX_PROMPT_CHARS:
            raise ApiError(f"Project instructions are limited to {MAX_PROMPT_CHARS} characters. Split the instructions; nothing was trimmed.")
        raw_intake = str(payload.get("intake") or "").strip()
        if not raw_intake:
            raise ApiError("read a folder first; the run needs the intake folder it produced")
        if payload.get("online_sections"):
            raise ApiError("the online path from a project run is not available here: prepare the section after "
                           "the run, review the exact payload, approve its digest, then send", 403)
        jobs_root = Path(self.manager.jobs_root).resolve()
        try:
            resolved = Path(raw_intake).expanduser().resolve(strict=True)
        except OSError as exc:
            raise ApiError(f"{raw_intake} cannot be resolved ({exc})") from exc
        if resolved != jobs_root and jobs_root not in resolved.parents:
            raise ApiError("only a brief this server wrote into the jobs folder can be run", 403)
        brief_path = (resolved / "brief.json") if resolved.is_dir() else resolved
        if not brief_path.is_file():
            raise ApiError(f"{brief_path} not found; read the folder again", 400)
        planners = [str(name).strip().lower() for name in (payload.get("planners") or ["rule_based"]) if str(name).strip()]
        refused = sorted(set(planners) & {"openai_compatible", "openai-compatible", "local_http", "online"})
        if refused:
            raise ApiError("only rule_based and ollama run here; a provider is a separate, approved path", 403)
        learning = [str(item) for item in (payload.get("learning") or []) if str(item).strip()]
        runner = ProjectRunner(self.config, log=self.manager.log, store=self.manager.store,
                               library=self.manager.library, rules=self.manager.rules,
                               session=self.online.session, references=self.references, pool=self.pool)
        base_job_id = str(payload.get("base_job_id") or "")
        self._check_revision(base_job_id, project=True)
        if base_job_id and brief_path.resolve() != jobs_root / base_job_id / "brief.json":
            raise ApiError("a revision must use the original task's folder snapshot", 409)
        status = runner.submit(
            ProjectBrief.load(brief_path), intake_path=str(brief_path), base_job_id=base_job_id,
            sheet=payload.get("sheet"), title=str(payload.get("title") or ""),
            units=str(payload.get("units") or "") or None, backend=str(payload.get("backend") or "svg"),
            planner_names=planners, learning_ids=learning, dry_run=bool(payload.get("dry_run", True)),
            model=str(payload.get("model") or ""), async_run=wants_async,
            prompt=str(payload.get("prompt") or ""),
            timeout=int(payload.get("timeout") or 0),
            max_sections=int(payload["max_sections"]) if payload.get("max_sections") else None)
        return status if wants_async else self._job_status(status["job_id"])

    def _static(self, path: str) -> None:
        root = self.web_root
        if root is None or not root.is_dir():
            self._json(404, {"error": "the web page is not installed; use the API directly"})
            return
        relative = "index.html" if path in ("/", "") else path.lstrip("/")
        target = (root / relative).resolve()
        if root.resolve() not in target.parents and target != root.resolve():
            raise ApiError("path outside the web folder", 403)
        if target.is_dir():
            target = target / "index.html"
        if not target.is_file():
            self._json(404, {"error": "not found"})
            return
        mime = CONTENT_TYPES.get(target.suffix.lower()) or mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        if target.suffix in (".html", ".css", ".js"):
            mime = f"{mimetypes.guess_type(str(target))[0] or 'text/plain'}; charset=utf-8"
        self._send(200, target.read_bytes(), mime)


def create_server(config, *, manager: JobManager | None = None, host: str | None = None, port: int | None = None,
                  online_transport: Any = None, pool: JobPool | None = None) -> ThreadingHTTPServer:
    host = host or config.get("api.host", "127.0.0.1")
    port = int(port if port is not None else config.get("api.port", 8765))
    allow_remote = bool(config.get("api.allow_remote", False))
    token = config.get("api.token") or None
    if not is_loopback(host) and not (allow_remote and token):
        raise OfflineViolation(
            f"refusing to bind {host}: the API is loopback-only. Set api.allow_remote and api.token "
            "in the config only if the company decides to expose it.")
    manager = manager or JobManager(config)
    pool = pool or JobPool(limits=config.get("api.limits"), log=manager.log)
    manager._pool = pool
    session = ProviderSession()
    references = ReferenceLibrary(config)
    online = OnlineService(config, session=session, transport=online_transport, log=manager.log,
                           references=references)
    archive = CompanyArchive(config, store=manager.store, log=manager.log)
    web_root = Path(config.get("paths.web")) if config.get("paths.web") else None
    handler = type("BoundHandler", (Handler,), {
        "manager": manager, "config": config, "web_root": web_root, "online": online, "pool": pool,
        "references": references, "archive": archive, "token": token if not is_loopback(host) else None})
    server = ThreadingHTTPServer((host, port), handler)
    server.daemon_threads = True
    manager.log.event("api", "http server listening", host=host, port=server.server_address[1],
                      loopback_only=is_loopback(host))
    return server


def serve(config, *, host: str | None = None, port: int | None = None) -> None:
    server = create_server(config, host=host, port=port)
    log = RunLog(config.get("paths.logs"))
    log.event("api", "serving", host=server.server_address[0], port=server.server_address[1])
    print(f"cadai api on http://{server.server_address[0]}:{server.server_address[1]}/  (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        log.event("api", "stopped")
