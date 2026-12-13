"""Loopback HTTP API for the engineer web page.

Default bind is 127.0.0.1: nothing is exposed to the network. Binding to a
non-loopback address requires ``api.allow_remote: true`` plus a shared token,
because that is a deliberate change of exposure the company must own.

The web page drives three things beyond a single request: a check of the local
model (so an HTTP 400 arrives with the server's own words), reading an approved
folder into a traced brief, and running that brief as a project. Every one of
them is a loopback call. The online provider is not reachable from here: the
approval gate stays on the command line, where one exact payload digest is
reviewed and approved.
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
from ..intake import run_intake
from ..intake.brief import ProjectBrief
from ..intake.policy import ApprovedRoots, IntakeError
from ..jobs import JobManager, JobRequest
from ..learning import available_tags, load_catalog, select
from ..netguard import OfflineViolation, guard_status, is_loopback
from ..planner.ollama import OllamaPlanner
from ..project import ProjectRunner
from ..runlog import RunLog
from ..specification import UNITS, schema

MAX_BODY = 512 * 1024
CONTENT_TYPES = {".svg": "image/svg+xml", ".json": "application/json", ".dgn": "application/octet-stream",
                 ".dxf": "application/dxf", ".md": "text/markdown", ".txt": "text/plain"}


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

    def log_message(self, fmt: str, *args: Any) -> None:
        if getattr(self, "manager", None) is not None:
            self.manager.log.event("http", fmt % args, level="debug")

    def _send(self, status: int, body: bytes, content_type: str, extra: dict | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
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

    # -- project helpers ----------------------------------------------
    def _approved_roots(self) -> ApprovedRoots:
        try:
            return ApprovedRoots.from_config(self.config)
        except IntakeError as exc:
            raise ApiError(
                f"{exc}. Approve it first with `python3 -m cadai.cli approve-root --path <folder> "
                "--label <name>` (or add it under intake.roots in config/cadai.config.json) and restart "
                "the server; a folder is never read without being approved first.",
                409,
            ) from exc

    def _configured_roots(self) -> list[dict]:
        raw = self.config.get("intake.roots") or []
        rows: list[dict] = []
        for index, entry in enumerate(raw):
            if isinstance(entry, str):
                label, path, content = "", entry, "company"
            elif isinstance(entry, dict):
                label = str(entry.get("label") or "")
                path = str(entry.get("path") or "")
                content = str(entry.get("content") or "company")
            else:
                continue
            candidate = Path(path).expanduser()
            rows.append({"label": label or f"root{index + 1}", "path": str(candidate),
                         "exists": candidate.is_dir(), "content": content})
        return rows

    def _authorised(self) -> bool:
        if not self.token:
            return True
        return self.headers.get("X-Cadai-Token") == self.token

    def do_GET(self) -> None:  # noqa: N802 - http.server API
        parts = urlsplit(self.path)
        path = unquote(parts.path)
        query = parse_qs(parts.query)
        try:
            if path.startswith("/api/"):
                if not self._authorised():
                    raise ApiError("missing or wrong X-Cadai-Token", 401)
                self._api_get(path, query)
                return
            self._static(path)
        except ApiError as exc:
            self._json(exc.status, {"error": str(exc)})
        except OfflineViolation as exc:
            self._json(403, {"error": str(exc)})
        except Exception as exc:  # pragma: no cover - defensive
            self._json(500, {"error": f"internal error: {exc}"})

    def do_HEAD(self) -> None:  # noqa: N802
        self.do_GET()

    def do_POST(self) -> None:  # noqa: N802
        path = unquote(urlsplit(self.path).path)
        try:
            if not path.startswith("/api/"):
                raise ApiError("not found", 404)
            if not self._authorised():
                raise ApiError("missing or wrong X-Cadai-Token", 401)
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
                status = self.manager.submit(request)
                self._json(200 if status["state"] in ("succeeded", "planned") else 422, status)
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
            if path.startswith("/api/online/"):
                raise ApiError("approving or sending a payload is command-line only: run "
                               "`python3 -m cadai.cli online --approval <file> --digest <digest>` after "
                               "reading the exact body. This page never contacts a provider.", 403)
            if path == "/api/project/intake":
                self._json(200, self._intake())
                return
            if path == "/api/project/run":
                self._json(200, self._run_project())
                return
            raise ApiError("not found", 404)
        except ApiError as exc:
            self._json(exc.status, {"error": str(exc)})
        except IntakeError as exc:
            self._json(403, {"error": str(exc)})
        except Exception as exc:  # pragma: no cover - defensive
            self._json(500, {"error": f"internal error: {exc}"})

    # -- project actions -----------------------------------------------
    # -- online review files (read only) -------------------------------
    def _online_drafts(self) -> list[dict]:
        root = Path(self.manager.jobs_root).resolve()
        rows: list[dict] = []
        if not root.is_dir():
            return rows
        for job_dir in sorted((item for item in root.iterdir() if item.is_dir()), reverse=True):
            online = job_dir / "online"
            if not online.is_dir():
                continue
            for record in sorted(online.glob("*.approval.json")):
                try:
                    raw = json.loads(record.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    continue
                if not isinstance(raw, dict):
                    continue
                rows.append({"job": job_dir.name,
                             "section": record.name[: -len(".approval.json")],
                             "status": raw.get("status") or "unknown",
                             "digest": raw.get("digest") or "",
                             "bytes": raw.get("bytes") or 0,
                             "host": raw.get("host") or "",
                             "url": raw.get("url") or "",
                             "content_class": raw.get("content_class") or "",
                             "created_at": raw.get("created_at") or ""})
        return rows[:50]

    def _online_draft(self, job: str, section: str) -> dict:
        for name in (job, section):
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}", name) or ".." in name:
                raise ApiError("bad draft id", 400)
        path_obj = Path(self.manager.jobs_root).resolve() / job / "online" / f"{section}.approval.json"
        if not path_obj.is_file():
            raise ApiError("no such draft", 404)
        try:
            raw = json.loads(path_obj.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ApiError(f"the review file is not valid JSON ({exc.msg})", 500) from exc
        if not isinstance(raw, dict):
            raise ApiError("the review file is not a review record", 500)
        return {"job": job, "section": section, "record": raw,
                "approve_command": (f"python3 -m cadai.cli online --approval {path_obj} "
                                    f"--digest {raw.get('digest', '')}"),
                "note": "review only: this page cannot approve or send anything"}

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
        return {
            "intake": str(out_dir),
            "root": {"label": root.label, "path": str(root.path)},
            "folder": str(real),
            "files_listed": len(manifest["scan"]["files"]),
            "files_read": len(manifest["sources"]),
            "skipped": manifest["scan"]["skipped"],
            "title": brief["title"],
            "units": brief["units"],
            "requirements": len(brief["requirements"]),
            "sections": [{"id": item["id"], "title": item["title"],
                          "requirements": len(item.get("requirement_ids") or [])} for item in brief["sections"]],
            "errors": manifest["errors"][:10],
            "notes": brief["notes"],
            "limits": manifest["limits"],
        }

    def _run_project(self) -> dict:
        payload = self._read_json()
        raw_intake = str(payload.get("intake") or "").strip()
        if not raw_intake:
            raise ApiError("read a folder first; the run needs the intake folder it produced")
        if payload.get("online_sections"):
            raise ApiError("the online path is not available here: it needs one exact payload reviewed and "
                           "approved on the command line (cadai online --digest ...)", 403)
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
            raise ApiError("only rule_based and ollama run here; an online provider is a separate, "
                           "approved path", 403)
        learning = [str(item) for item in (payload.get("learning") or []) if str(item).strip()]
        runner = ProjectRunner(self.config, log=self.manager.log, store=self.manager.store,
                               library=self.manager.library, rules=self.manager.rules)
        status = runner.submit(
            ProjectBrief.load(brief_path),
            title=str(payload.get("title") or ""),
            units=str(payload.get("units") or "") or None,
            backend=str(payload.get("backend") or "svg"),
            planner_names=planners,
            learning_ids=learning,
            dry_run=bool(payload.get("dry_run", True)),
            model=str(payload.get("model") or ""),
            max_sections=int(payload["max_sections"]) if payload.get("max_sections") else None,
        )
        return status

    def _api_get(self, path: str, query: dict) -> None:
        if path == "/api/health":
            self._json(200, {
                "status": "ok",
                "version": __version__,
                "network": guard_status(),
                "backends": describe_backends(),
                "storage": self.manager.store_stats(),
            })
            return
        if path == "/api/config":
            self._json(200, {
                "config": self.config.to_dict(),
                "units": list(UNITS),
                "backends": describe_backends(),
                "planners": ["rule_based", "ollama", "openai_compatible"],
                "network": guard_status(),
                "storage": self.manager.store_stats(),
            })
            return
        if path == "/api/schema":
            self._json(200, schema())
            return
        if path == "/api/jobs":
            limit = int((query.get("limit") or ["20"])[0])
            self._json(200, {"jobs": self.manager.list(limit)})
            return
        if path.startswith("/api/jobs/"):
            rest = path[len("/api/jobs/"):].strip("/").split("/")
            job_id = rest[0]
            tail = rest[1] if len(rest) > 1 else ""
            if not tail:
                status = self.manager.get(job_id)
                if status is None:
                    raise ApiError("job not found", 404)
                self._json(200, status)
                return
            if tail == "sections" and len(rest) >= 4 and rest[3] == "preview":
                section = rest[2]
                if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", section):
                    raise ApiError("bad section id", 400)
                path_obj = self.manager.jobs_root / job_id / "sections" / section / "preview.svg"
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
                             "planners": ["rule_based", "ollama"],
                             "model": self.config.get("project.model") or "",
                             "jobs": str(self.manager.jobs_root)})
            return
        if path == "/api/learning":
            if query.get("tags"):
                self._json(200, {"tags": available_tags()})
                return
            text = (query.get("q") or [""])[0].strip()
            tag = (query.get("tag") or [""])[0].strip()
            limit = max(1, min(int((query.get("limit") or ["6"])[0]), 30))
            try:
                entries = select(text, tags=[tag] if tag else [], limit=limit) if (text or tag) else load_catalog()[:limit]
            except Exception as exc:
                raise ApiError(f"the learning catalog could not be read: {exc}", 500) from exc
            self._json(200, {"query": text, "tag": tag, "tags": available_tags(),
                             "sources": [entry.to_dict() for entry in entries]})
            return
        if path == "/api/online/drafts":
            self._json(200, {"drafts": self._online_drafts(),
                             "note": "review only: approving a payload is command-line only"})
            return
        if path.startswith("/api/online/drafts/"):
            rest = [part for part in path[len("/api/online/drafts/"):].split("/") if part]
            if len(rest) != 2:
                raise ApiError("not found", 404)
            self._json(200, self._online_draft(rest[0], rest[1]))
            return
        if path == "/api/knowledge/search":
            text = (query.get("q") or [""])[0]
            limit = int((query.get("limit") or ["3"])[0])
            self._json(200, {"query": text, "results": self.manager.search(text, limit=limit),
                             "store": self.manager.store_stats()})
            return
        raise ApiError("not found", 404)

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


def create_server(config, *, manager: JobManager | None = None, host: str | None = None, port: int | None = None) -> ThreadingHTTPServer:
    host = host or config.get("api.host", "127.0.0.1")
    port = int(port if port is not None else config.get("api.port", 8765))
    allow_remote = bool(config.get("api.allow_remote", False))
    token = config.get("api.token") or None
    if not is_loopback(host) and not (allow_remote and token):
        raise OfflineViolation(
            f"refusing to bind {host}: the API is loopback-only. Set api.allow_remote and api.token "
            "in the config only if the company decides to expose it."
        )
    manager = manager or JobManager(config)
    web_root = Path(config.get("paths.web")) if config.get("paths.web") else None
    handler = type("BoundHandler", (Handler,), {"manager": manager, "config": config, "web_root": web_root,
                                                "token": token if not is_loopback(host) else None})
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
