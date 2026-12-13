"""Adapter for a local OpenAI-compatible server (llama.cpp, vLLM, LM Studio).

Same rules as the Ollama adapter: loopback only, no proxy, no redirects,
bounded response, structured JSON output when the server supports it.
"""
from __future__ import annotations

import json
import time
from urllib.error import URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .. import netguard
from ..specification import schema
from .base import (PlanRequest, PlannerError, PlannerInvalidReply, PlannerResult, PlannerTimeout,
                   PlannerUnavailable, system_prompt)

NAME = "openai_compatible"
MAX_RESPONSE = 256 * 1024


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401 - urllib hook
        return None


class OpenAICompatiblePlanner:
    name = NAME

    def __init__(self, *, base_url: str = "http://127.0.0.1:8080", model: str = "local", timeout: int = 120) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = int(timeout)

    def plan(self, request: PlanRequest, *, model: str | None = None, feedback: str = "") -> PlannerResult:
        url = f"{self.base_url}/v1/chat/completions"
        netguard.require_loopback(url, purpose="local model")
        model_tag = model or self.model
        user = f"Units: {request.units}.\nRequest: {request.prompt}"
        if feedback:
            user += f"\nThe previous attempt was rejected: {feedback}\nReturn a corrected spec."
        payload = json.dumps({
            "model": model_tag,
            "temperature": 0,
            "stream": False,
            "response_format": {"type": "json_schema", "json_schema": {"name": "cadai_spec", "schema": schema(), "strict": True}},
            "messages": [
                {"role": "system", "content": system_prompt(request)},
                {"role": "user", "content": user},
            ],
        }).encode("utf-8")
        http_request = Request(url, data=payload, headers={"Content-Type": "application/json"}, method="POST")
        opener = build_opener(ProxyHandler({}), _NoRedirect())
        started = time.monotonic()
        try:
            with opener.open(http_request, timeout=self.timeout) as response:
                body = response.read(MAX_RESPONSE + 1)
        except (URLError, OSError) as exc:
            elapsed = time.monotonic() - started
            timed_out = isinstance(exc, TimeoutError) or isinstance(getattr(exc, "reason", None), TimeoutError) \
                or "timed out" in str(exc).lower()
            if timed_out:
                raise PlannerTimeout(
                    f"the local model did not finish within {self.timeout}s (model {model_tag} at {self.base_url}, "
                    f"waited {elapsed:.0f}s). The server accepted the request, so this is a slow or busy run, not "
                    "proof that the service is down. Raise planner.timeout, use a smaller model, or send the work "
                    "as a folder project so each section gets its own call.",
                    model=model_tag, timeout=self.timeout, elapsed=elapsed, prompt_chars=len(user)) from exc
            raise PlannerUnavailable(f"the local model server did not answer ({exc}).") from exc
        if len(body) > MAX_RESPONSE:
            raise PlannerInvalidReply("the local model reply was too large")
        try:
            reply = json.loads(body)
            content = reply["choices"][0]["message"]["content"]
        except (json.JSONDecodeError, KeyError, IndexError, TypeError) as exc:
            raise PlannerInvalidReply("the local model server returned an unexpected reply") from exc
        try:
            raw = json.loads(content)
        except json.JSONDecodeError as exc:
            raise PlannerInvalidReply(f"the local model did not return JSON: {exc.msg}") from exc
        return PlannerResult(raw=raw, planner=NAME, model=model_tag, notes=[f"model {model_tag} at {self.base_url}"])
