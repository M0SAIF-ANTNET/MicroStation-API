"""Loopback HTTP API for the engineer web page.

Default bind is 127.0.0.1: nothing is exposed to the network. Binding to a
non-loopback address requires ``api.allow_remote: true`` plus a shared token,
because that is a deliberate change of exposure the company must own.
"""
from __future__ import annotations

import json
import mimetypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from .. import __version__
from ..backends import describe_backends
from ..jobs import JobManager, JobRequest
from ..netguard import OfflineViolation, guard_status, is_loopback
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
            raise ApiError("not found", 404)
        except ApiError as exc:
            self._json(exc.status, {"error": str(exc)})
        except Exception as exc:  # pragma: no cover - defensive
            self._json(500, {"error": f"internal error: {exc}"})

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
