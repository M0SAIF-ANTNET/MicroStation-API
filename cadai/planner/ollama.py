"""Local Ollama adapter. Loopback only, structured output, no cloud models.

The guard from :mod:`cadai.netguard` is checked before every request, the HTTP
opener ignores proxies and refuses redirects, and the response size is capped.
"""
from __future__ import annotations

import json
import re
from typing import Any
from urllib.error import URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .. import netguard
from ..specification import schema
from .base import PlanRequest, PlannerError, PlannerResult, system_prompt

NAME = "ollama"
MODEL_RE = re.compile(r"[A-Za-z0-9._:\-/]{1,120}\Z")
MAX_RESPONSE = 256 * 1024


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
