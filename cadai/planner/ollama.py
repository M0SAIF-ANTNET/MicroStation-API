"""Local Ollama adapter. Loopback only, structured output, no cloud models.

The guard from :mod:`cadai.netguard` is checked before every request, the HTTP
opener ignores proxies and refuses redirects, and the response size is capped.

Two behaviours here exist because of a real HTTP 400 seen in the field:

* The server's own explanation is never thrown away. An ``HTTPError`` carries a
  body naming what it refused; :class:`PlannerError` quotes that body, so an
  engineer reads the server's words instead of a generic "check that Ollama is
  running".
* The model-facing schema has a fallback. If the server refuses the full
  schema, the same drawing shape is retried once with the plain profile from
  :func:`cadai.specification.schema`, and the profile that worked is recorded
  on the planner, in the job notes and in ``cadai probe``. Validation in
  :mod:`cadai.specification` is unchanged by the profile.
"""
from __future__ import annotations

import json
import re
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .. import netguard
from ..specification import SCHEMA_PROFILES, schema, schema_patterns
from .base import (PlanRequest, PlannerError, PlannerInvalidReply, PlannerRefused, PlannerResult,
                   PlannerUnavailable, system_prompt)

NAME = "ollama"
MODEL_RE = re.compile(r"[A-Za-z0-9._:\-/]{1,120}\Z")
MAX_RESPONSE = 256 * 1024
MAX_ERROR_TEXT = 400
# The order a server is asked in: the tightest schema first, then the plain one.
SCHEMA_ATTEMPTS = tuple(SCHEMA_PROFILES)


def _clean(text: Any, limit: int = MAX_ERROR_TEXT) -> str:
    return " ".join(str(text).split())[:limit]


def _http_detail(exc: HTTPError) -> str:
    """The status plus the server's own body, which is the part worth reading."""
    try:
        raw = exc.read(8192)
    except Exception:  # pragma: no cover - defensive
        raw = b""
    text = _clean(raw.decode("utf-8", "replace"))
    return f"HTTP {exc.code}: {text}" if text else f"HTTP {exc.code} with an empty body"


def schema_compat() -> dict:
    """Report whether every schema pattern is anchored the way Ollama requires."""
    patterns = schema_patterns()
    unanchored = [pattern for pattern in patterns if not (pattern.startswith("^") and pattern.endswith("$"))]
    return {"patterns": len(patterns), "anchored": not unanchored, "unanchored": unanchored,
            "profiles": list(SCHEMA_ATTEMPTS)}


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
        # Which schema profile this server accepted last. Empty means untested,
        # so the tightest profile is tried first.
        self.accepted_profile: str = ""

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

    def _profiles(self) -> tuple[str, ...]:
        if self.accepted_profile in SCHEMA_ATTEMPTS:
            return (self.accepted_profile,) + tuple(p for p in SCHEMA_ATTEMPTS if p != self.accepted_profile)
        return SCHEMA_ATTEMPTS

    # -- transport -----------------------------------------------------
    def _post(self, url: str, payload: dict, timeout: int) -> tuple[bytes | None, str, str]:
        """Return ``(body, failure, kind)`` where kind is ok, http or network."""
        data = json.dumps(payload).encode("utf-8")
        request = Request(url, data=data, headers={"Content-Type": "application/json"}, method="POST")
        opener = build_opener(ProxyHandler({}), _NoRedirect())
        try:
            with opener.open(request, timeout=int(timeout)) as response:
                return response.read(MAX_RESPONSE + 1), "", "ok"
        except HTTPError as exc:
            return None, _http_detail(exc), "http"
        except URLError as exc:
            return None, _clean(exc, 200), "network"
        except OSError as exc:
            return None, _clean(exc, 200), "network"

    @staticmethod
    def _refused(attempts: list[str]) -> str:
        return ("the local model refused the request. " + "; ".join(attempts) +
                ". That text is the server's own reason. Repeat it with "
                "`python3 -m cadai.cli probe --model <tag>`.")

    @staticmethod
    def _unreachable(detail: str) -> str:
        return f"the local model did not answer ({detail}). Check that Ollama is running locally."

    def _result(self, body: bytes, model_tag: str, profile: str, attempts: list[str]) -> PlannerResult:
        if len(body) > MAX_RESPONSE:
            raise PlannerInvalidReply("the local model reply was too large")
        try:
            reply: Any = json.loads(body)
            content = reply["message"]["content"]
        except (json.JSONDecodeError, KeyError, TypeError) as exc:
            raise PlannerInvalidReply("the local model returned an unexpected reply") from exc
        if not isinstance(content, str):
            raise PlannerInvalidReply("the local model returned non-text content")
        try:
            raw = json.loads(content)
        except json.JSONDecodeError as exc:
            raise PlannerInvalidReply(f"the local model did not return JSON: {exc.msg}") from exc
        notes = [f"model {model_tag} on {self.host}", f"schema profile {profile}"]
        if attempts:
            notes.append("the full schema was refused (" + attempts[0] + "); the plain schema was accepted")
        return PlannerResult(raw=raw, planner=NAME, model=model_tag, notes=notes)

    # -- compatibility probe -------------------------------------------
    def probe(self, *, model: str = "", timeout: int | None = None) -> dict:
        """Check the schema and, when a model is named, that it answers at all.

        This is the diagnostic an engineer runs after an HTTP 400: it separates
        "the server refuses this request" from "the model or server is not
        running", reports which schema profile the server accepted, and quotes
        the server's own refusal text. It never draws anything.
        """
        report: dict = {"schema": schema_compat(), "host": self.host, "port": self.port}
        model_tag = model or self.model
        if not model_tag:
            report.update(model_requested=False, ok=bool(report["schema"]["anchored"]))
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
        profiles: list[dict] = []
        accepted = ""
        for profile in SCHEMA_ATTEMPTS:
            payload = {
                "model": report["model"],
                "stream": False,
                "format": schema(profile),
                "options": {"temperature": 0, "num_predict": 16},
                "messages": [
                    {"role": "system", "content": "Reply with JSON only."},
                    {"role": "user", "content": 'Return {"operations": []} and nothing else.'},
                ],
            }
            body, failure, _kind = self._post(url, payload, int(timeout or min(self.timeout, 60)))
            entry: dict = {"profile": profile, "accepted": body is not None}
            if body is None:
                entry["detail"] = failure
            profiles.append(entry)
            if body is not None:
                accepted = profile
                break
        report["profiles"] = profiles
        report["accepted_profile"] = accepted
        report["request_accepted"] = bool(accepted)
        if accepted:
            self.accepted_profile = accepted
            report["ok"] = bool(report["schema"]["anchored"])
        else:
            report["ok"] = False
            report["error"] = ("the server refused every schema profile: " +
                               "; ".join(f"{item['profile']}: {item.get('detail', '')}" for item in profiles))
        return report

    # -- call ----------------------------------------------------------
    def plan(self, request: PlanRequest, *, model: str | None = None, feedback: str = "") -> PlannerResult:
        model_tag = self._model(model or self.model)
        url = self._endpoint()
        user = f"Units: {request.units}.\nRequest: {request.prompt}"
        if feedback:
            user += f"\nThe previous attempt was rejected: {feedback}\nReturn a corrected spec."
        attempts: list[str] = []
        for profile in self._profiles():
            payload = {
                "model": model_tag,
                "stream": False,
                "format": schema(profile),
                "options": {"temperature": 0},
                "messages": [
                    {"role": "system", "content": system_prompt(request)},
                    {"role": "user", "content": user},
                ],
            }
            body, failure, kind = self._post(url, payload, self.timeout)
            if body is not None:
                self.accepted_profile = profile
                return self._result(body, model_tag, profile, attempts)
            attempts.append(f"{profile} schema: {failure}")
            if kind == "network":
                raise PlannerUnavailable(self._unreachable(failure))
            if kind != "http" or not failure.startswith("HTTP 400"):
                raise PlannerRefused(self._refused(attempts))
        raise PlannerRefused(self._refused(attempts))
