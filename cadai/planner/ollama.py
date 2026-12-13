"""Local Ollama adapter. Loopback only, structured output, no cloud models.

The guard from :mod:`cadai.netguard` is checked before every request, the HTTP
opener ignores proxies and refuses redirects, and the response size is capped.
"""
from __future__ import annotations

import json
import re
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .. import netguard
from ..specification import schema, schema_patterns
from .base import PlanRequest, PlannerError, PlannerResult, system_prompt

NAME = "ollama"
MODEL_RE = re.compile(r"[A-Za-z0-9._:\-/]{1,120}\Z")
MAX_RESPONSE = 256 * 1024


def schema_compat() -> dict:
    """Report whether every schema pattern is anchored the way Ollama requires."""
    patterns = schema_patterns()
    unanchored = [pattern for pattern in patterns if not (pattern.startswith("^") and pattern.endswith("$"))]
    return {"patterns": len(patterns), "anchored": not unanchored, "unanchored": unanchored}


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401 - urllib hook
        return None


class OllamaPlanner:
    name = NAME

    def __init__(self, *, host: str = "127.0.0.1", port: int = 11434, model: str = "", timeout: int = 120) -> None:
        self.host = host
        self.port = int(port)
        self.model = model
        self.timeout = int(timeout)

    # -- validation ----------------------------------------------------
    def _endpoint(self) -> str:
        if not 1 <= self.port <= 65535:
            raise PlannerError("the local model port is invalid")
        url = f"http://{self.host}:{self.port}/api/chat"
        netguard.require_loopback(url, purpose="local model")
        return url

    def _model(self, model: str) -> str:
        if not model or not MODEL_RE.match(model):
            raise PlannerError("pick a local model tag from `ollama list`")
        lowered = model.lower()
        if lowered.endswith("-cloud") or ":cloud" in lowered or lowered.endswith(":latest-cloud"):
            raise PlannerError("cloud model tags are refused; the pipeline only runs local weights")
        return model

    # -- compatibility probe -------------------------------------------
    def probe(self, *, model: str = "", timeout: int | None = None) -> dict:
        """Check the schema and, when a model is named, that it answers at all.

        This is the diagnostic an engineer runs after an HTTP 400: it separates
        "the schema the server received is invalid" from "the model or server is
        not running", and it never draws anything.
        """
        report: dict = {"schema": schema_compat(), "host": self.host, "port": self.port}
        model_tag = model or self.model
        if not model_tag:
            report.update(model_requested=False, ok=report["schema"]["anchored"])
            return report
        try:
            report["model"] = self._model(model_tag)
            url = self._endpoint()
        except PlannerError as exc:
            report.update(model_requested=True, ok=False, error=str(exc))
            return report
        tags_url = url.rsplit("/", 1)[0] + "/tags"
        opener = build_opener(ProxyHandler({}), _NoRedirect())
        try:
            with opener.open(Request(tags_url, method="GET"), timeout=int(timeout or min(self.timeout, 20))) as response:
                listed = json.loads(response.read(256 * 1024) or b"{}")
            names = [item.get("name") for item in listed.get("models", []) if isinstance(item, dict)]
            report["available_models"] = sorted(name for name in names if isinstance(name, str))
            report["model_installed"] = report["model"] in report["available_models"]
        except (URLError, OSError, ValueError, json.JSONDecodeError) as exc:
            report.update(model_requested=True, ok=False, error=f"the local server did not answer ({exc})")
            return report
        payload = json.dumps({
            "model": report["model"],
            "stream": False,
            "format": schema(),
            "options": {"temperature": 0, "num_predict": 16},
            "messages": [
                {"role": "system", "content": "Reply with JSON only."},
                {"role": "user", "content": 'Return {"operations": []} and nothing else.'},
            ],
        }).encode("utf-8")
        try:
            with opener.open(Request(url, data=payload, headers={"Content-Type": "application/json"}, method="POST"),
                             timeout=int(timeout or min(self.timeout, 60))) as response:
                status = int(getattr(response, "status", 200))
                response.read(256 * 1024)
            report["request_accepted"] = 200 <= status < 300
        except HTTPError as exc:
            detail = exc.read(4096).decode("utf-8", "replace")
            report.update(model_requested=True, ok=False, request_accepted=False,
                          error=f"the server refused the request with HTTP {exc.code}: {detail[:400]}")
            return report
        except URLError as exc:
            report.update(model_requested=True, ok=False, error=f"the local model did not answer ({exc})")
            return report
        report.update(model_requested=True, ok=bool(report["schema"]["anchored"] and report["request_accepted"]))
        return report

    # -- call ----------------------------------------------------------
    def plan(self, request: PlanRequest, *, model: str | None = None, feedback: str = "") -> PlannerResult:
        model_tag = self._model(model or self.model)
        url = self._endpoint()
        user = f"Units: {request.units}.\nRequest: {request.prompt}"
        if feedback:
            user += f"\nThe previous attempt was rejected: {feedback}\nReturn a corrected spec."
        payload = json.dumps({
            "model": model_tag,
            "stream": False,
            "format": schema(),
            "options": {"temperature": 0},
            "messages": [
                {"role": "system", "content": system_prompt(request)},
                {"role": "user", "content": user},
            ],
        }).encode("utf-8")
        http_request = Request(url, data=payload, headers={"Content-Type": "application/json"}, method="POST")
        opener = build_opener(ProxyHandler({}), _NoRedirect())
        try:
            with opener.open(http_request, timeout=self.timeout) as response:
                body = response.read(MAX_RESPONSE + 1)
        except URLError as exc:
            raise PlannerError(f"the local model did not answer ({exc}). Check that Ollama is running locally.") from exc
        if len(body) > MAX_RESPONSE:
            raise PlannerError("the local model reply was too large")
        try:
            reply: Any = json.loads(body)
            content = reply["message"]["content"]
        except (json.JSONDecodeError, KeyError, TypeError) as exc:
            raise PlannerError("the local model returned an unexpected reply") from exc
        if not isinstance(content, str):
            raise PlannerError("the local model returned non-text content")
        try:
            raw = json.loads(content)
        except json.JSONDecodeError as exc:
            raise PlannerError(f"the local model did not return JSON: {exc.msg}") from exc
        return PlannerResult(raw=raw, planner=NAME, model=model_tag, notes=[f"model {model_tag} on {self.host}"])
