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
from ..executor import JobPool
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

MAX_BODY = 2 * 1024 * 1024
JOB_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}\Z")
SECTION_RE = re.compile(r"[A-Za-z0-9_\-\u0600-\u06FF]{1,64}\Z")
CONTENT_TYPES = {".svg": "image/svg+xml", ".json": "application/json", ".dgn": "application/octet-stream",
                 ".dxf": "application/dxf", ".md": "text/markdown", ".txt": "text/plain"}
# The endpoints that hold a secret or open an egress path also need the custom header.
SENSITIVE_PREFIXES = ("/api/provider", "/api/online/", "/api/library", "/api/history/refresh",
                      "/api/demo/run")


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
        self.send_header("Allow", "GET, HEAD, POST")
        self.send_header("Content-Length", "0")
        self.end_headers()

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

    # -- GET -----------------------------------------------------------
    def _api_get(self, path: str, query: dict) -> None:
        if path == "/api/health":
            online = self.online.state()
            self._json(200, {"status": "ok", "version": __version__, "network": guard_status(),
                             "backends": describe_backends(), "storage": self.manager.store_stats(),
                             "pool": self.pool.stats(),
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
                jobs.append({key: row.get(key) for key in ("job_id", "state", "stage", "backend", "planner", "title",
                                                           "created_at", "kind", "queue", "routing_summary")})
            self._json(200, {"jobs": jobs})
            return
        if path.startswith("/api/jobs/"):
            rest = [part for part in path[len("/api/jobs/"):].split("/") if part]
            job_id = rest[0]
            tail = rest[1] if len(rest) > 1 else ""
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
        if path == "/api/model/probe":
            model = (query.get("model") or [""])[0].strip()
            local = self.config.get("network.local_model") or {}
            planner = OllamaPlanner(host=local.get("host", "127.0.0.1"), port=int(local.get("port", 11434)),
                                    model=model, timeout=int(self.config.get("planner.timeout", 120)))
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
        wants_async = (query.get("async") or ["0"])[0] in ("1", "true", "yes")
        if path == "/api/jobs":
            payload = self._read_json()
            try:
                request = JobRequest.coerce(payload)
            except ValueError as exc:
                raise ApiError(str(exc)) from exc
            if not request.prompt and request.spec is None:
                raise ApiError("send a prompt or a spec")
            if request.prompt and len(request.prompt) > 4000:
                raise ApiError("prompt must be 4000 characters or fewer")
            status = self.manager.submit_async(request, self.pool) if wants_async else self.manager.submit(request)
            self._json(202 if wants_async else (200 if status["state"] in ("succeeded", "planned") else 422), status)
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
        raw_path = str(payload.get("path") or "").strip()
        if not raw_path:
            raise ApiError("give the path of a folder inside an approved root")
        approved = self._approved_roots()
        root, real = approved.locate(raw_path)
        if not real.is_dir():
            raise ApiError(f"{real} is not a folder", 400)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        out_dir = Path(self.manager.jobs_root) / f"intake-{stamp}"
        limits = dict(self.config.get("intake.limits") or {})
        manifest = run_intake([{"label": root.label, "path": str(real)}], limits=limits, out_dir=out_dir,
                              title=str(payload.get("title") or ""))
        brief = manifest["brief"]
        self.manager.log.event("intake", "approved folder read", path=str(real), root=root.label,
                               files_read=len(manifest["sources"]))
        return {"intake": str(out_dir), "root": {"label": root.label, "path": str(root.path)},
                "folder": str(real), "files_listed": len(manifest["scan"]["files"]),
                "files_read": len(manifest["sources"]), "skipped": manifest["scan"]["skipped"],
                "title": brief["title"], "units": brief["units"], "requirements": len(brief["requirements"]),
                "sections": [{"id": item["id"], "title": item["title"],
                              "requirements": len(item.get("requirement_ids") or [])} for item in brief["sections"]],
                "errors": manifest["errors"][:10], "notes": brief["notes"], "limits": manifest["limits"]}

    def _run_project(self, wants_async: bool) -> dict:
        payload = self._read_json()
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
        status = runner.submit(
            ProjectBrief.load(brief_path), title=str(payload.get("title") or ""),
            units=str(payload.get("units") or "") or None, backend=str(payload.get("backend") or "svg"),
            planner_names=planners, learning_ids=learning, dry_run=bool(payload.get("dry_run", True)),
            model=str(payload.get("model") or ""), async_run=wants_async,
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
    pool = pool or JobPool(max_workers=int(config.get("api.max_workers", 4) or 4), log=manager.log)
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
