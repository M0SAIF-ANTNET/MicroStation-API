"""Local Ollama adapter. Loopback only, structured output, no cloud models.

The guard from :mod:`cadai.netguard` is checked before every request, the HTTP
opener ignores proxies and refuses redirects, and the response size is capped.

Two behaviours here exist because of a real HTTP 400 seen in the field:

* The server's own explanation is never thrown away. An HTTP error carries a
  body naming what it refused; :class:`PlannerError` quotes that body, so an
  engineer reads the server's words instead of a generic "check that Ollama is
  running".
* The model-facing schema has a fallback. If the server refuses the full
  schema, the same drawing shape is retried once with the plain profile from
  :func:`cadai.specification.schema`, and the profile that worked is recorded
  on the planner, in the job notes and in ``cadai probe``. Validation in
  :mod:`cadai.specification` is unchanged by the profile.

A read timeout is its own failure, not a missing service: the server took the
request and the model did not finish. :class:`PlannerTimeout` carries the model,
the deadline and the time actually waited, so the page can say "slow run" and
name the remedy instead of "check that Ollama is running".
"""
from __future__ import annotations

import http.client
import json
import socket
import threading
import re
import time
from typing import Any
from urllib.error import URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from urllib.parse import urlsplit

from .. import netguard
from ..specification import SCHEMA_PROFILES, schema, schema_patterns
from .base import (PlanRequest, PlannerCancelled, PlannerError, PlannerInvalidReply, PlannerRefused,
                   PlannerResult, PlannerTimeout, PlannerUnavailable, system_prompt)

NAME = "ollama"
MODEL_RE = re.compile(r"[A-Za-z0-9._:\-/]{1,120}\Z")
MAX_RESPONSE = 256 * 1024
MAX_ERROR_TEXT = 400
# The order a server is asked in: the tightest schema first, then the plain one.
SCHEMA_ATTEMPTS = tuple(SCHEMA_PROFILES)


def _clean(text: Any, limit: int = MAX_ERROR_TEXT) -> str:
    return " ".join(str(text).split())[:limit]


def _is_timeout(exc: BaseException) -> bool:
    """True when the socket gave up waiting, as opposed to refusing the connection."""
    if isinstance(exc, TimeoutError):
        return True
    reason = getattr(exc, "reason", None)
    if isinstance(reason, TimeoutError):
        return True
    text = str(exc).lower()
    return "timed out" in text or "timeout" in text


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
        # 0 means no deadline: the run waits for the model however long it takes.
        # A deadline that gives up is what the engineer asked to remove; the way
        # out of a run that will never finish is an explicit cancel, not a timer.
        self.timeout = int(timeout)
        self.cancel_event = None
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
    def _post(self, url: str, payload: dict, timeout: int) -> tuple[bytes | None, str, str, float]:
        """Return ``(body, failure, kind, elapsed)`` where kind is ok, http, timeout or network."""
        if self.cancel_event is not None and self.cancel_event.is_set():
            raise PlannerCancelled("the run was cancelled before the model was asked")
        data = json.dumps(payload).encode("utf-8")
        parts = urlsplit(url)
        # Bound only the loopback handshake by default, not generation. Keep a
        # reference to the actual socket even if HTTPResponse owns it later.
        started = time.monotonic()
        connection = http.client.HTTPConnection(parts.hostname, parts.port, timeout=min(timeout or 5, 5))
        finished = threading.Event()
        cancel = self.cancel_event
        watcher = None
        def elapsed():
            return time.monotonic() - started
        def check_cancel():
            if cancel is not None and cancel.is_set():
                raise PlannerCancelled("Cancelled while waiting for the local model; no reply was used.")
        try:
            connection.connect()
            sock = connection.sock
            sock.settimeout(timeout or None)
            check_cancel()
            if cancel is not None:
                def interrupt():
                    while not finished.wait(0.05):
                        if cancel.is_set():
                            try:
                                sock.shutdown(socket.SHUT_RDWR)
                            except OSError:
                                pass
                            return
                watcher = threading.Thread(target=interrupt, daemon=True)
                watcher.start()
            connection.request("POST", parts.path, data,
                               {"Content-Type": "application/json", "Connection": "close"})
            with connection.getresponse() as response:
                body = response.read((MAX_RESPONSE + 1) if response.status == 200 else 8192)
                check_cancel()
                if response.status != 200:
                    text = _clean(body.decode("utf-8", "replace"))
                    return None, f"HTTP {response.status}: {text}", "http", elapsed()
                return body, "", "ok", elapsed()
        except (OSError, http.client.HTTPException) as exc:
            check_cancel()
            return None, _clean(exc, 200), "timeout" if timeout and _is_timeout(exc) else "network", elapsed()
        finally:
            finished.set()
            connection.close()
            if watcher is not None:
                watcher.join()

    @staticmethod
    def _refused(attempts: list[str]) -> str:
        return ("the local model refused the request. " + "; ".join(attempts) +
                ". That text is the server's own reason. Repeat it with "
                "`python3 -m cadai.cli probe --model <tag>`.")

    @staticmethod
    def _unreachable(detail: str) -> str:
        return f"the local model did not answer ({detail}). Check that Ollama is running locally."

    def _slow(self, model_tag: str, timeout: int, elapsed: float, prompt_chars: int) -> str:
        """A timeout is a slow run, and the message has to make that plain."""
        size = f"{prompt_chars} characters" if prompt_chars else "this request"
        return (
            f"the local model did not finish within {timeout}s "
            f"(model {model_tag} on {self.host}:{self.port}, {size}, waited {elapsed:.0f}s). "
            "The server accepted the request, so this is a slow or busy run, not proof that Ollama is down. "
            "Raise the deadline (planner.timeout in config/cadai.config.json, or the timeout field on the "
            "request), use a smaller model, or send the work as a folder project so each section gets its own "
            "call. `python3 -m cadai.cli probe --model <tag>` checks the server itself."
        )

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

        def installed(url: str) -> list[str]:
            """The tags the server has pulled, or [] when it will not say."""
            tags_url = url.rsplit("/", 1)[0] + "/tags"
            opener = build_opener(ProxyHandler({}), _NoRedirect())
            with opener.open(Request(tags_url, method="GET"), timeout=int(timeout or min(self.timeout or 20, 20))) as response:
                listed = json.loads(response.read(256 * 1024) or b"{}")
            names = [item.get("name") for item in listed.get("models", []) if isinstance(item, dict)]
            return sorted(name for name in names if isinstance(name, str))

        if not model_tag:
            # No model named: still say what the server has, so the Models screen
            # can list the tags without guessing one first.
            report.update(model_requested=False, ok=bool(report["schema"]["anchored"]))
            try:
                report["available_models"] = installed(self._endpoint())
            except (PlannerError, URLError, OSError, ValueError, json.JSONDecodeError):
                report["available_models"] = []
            return report
        try:
            report["model"] = self._model(model_tag)
            url = self._endpoint()
        except PlannerError as exc:
            report.update(model_requested=True, ok=False, error=str(exc))
            return report
        try:
            report["available_models"] = installed(url)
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
            body, failure, kind, elapsed = self._post(url, payload, int(timeout or min(self.timeout or 60, 60)))
            entry: dict = {"profile": profile, "accepted": body is not None}
            if body is None:
                entry["detail"] = failure
                entry["kind"] = kind
                entry["elapsed_s"] = round(elapsed, 1)
            profiles.append(entry)
            if body is not None:
                accepted = profile
                break
        report["profiles"] = profiles
        report["accepted_profile"] = accepted
        report["request_accepted"] = bool(accepted)
        report["timeout_s"] = int(timeout or min(self.timeout or 60, 60))
        if not accepted and any(item.get("kind") == "timeout" for item in profiles):
            report["kind"] = "timeout"
            report["advice"] = ("the server took the request and did not answer in time; that is a slow run, "
                                "not a missing service. Raise planner.timeout or use a smaller model.")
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
            body, failure, kind, elapsed = self._post(url, payload, self.timeout)
            if body is not None:
                self.accepted_profile = profile
                return self._result(body, model_tag, profile, attempts)
            attempts.append(f"{profile} schema: {failure}")
            if kind == "timeout":
                raise PlannerTimeout(self._slow(model_tag, self.timeout, elapsed, len(user)),
                                     model=model_tag, timeout=self.timeout, elapsed=elapsed,
                                     prompt_chars=len(user))
            if kind == "network":
                raise PlannerUnavailable(self._unreachable(failure))
            if kind != "http" or not failure.startswith("HTTP 400"):
                raise PlannerRefused(self._refused(attempts))
        raise PlannerRefused(self._refused(attempts))
