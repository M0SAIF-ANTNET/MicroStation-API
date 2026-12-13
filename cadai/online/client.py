"""The sending side of the online demo: gated, bounded, and fail-closed.

The client has no fallback path. If the mode is off, the host is not allowed,
the content is not public, the approval is missing, or the reply does not match
the drawing schema, the section fails and stays failed.
"""
from __future__ import annotations

import json
from typing import Any, Callable, Mapping
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .. import netguard
from . import approval as approval_module
from .payload import Payload
from .policy import OnlinePolicy, OnlineRefused

MAX_REPLY = 256 * 1024
Transport = Callable[[str, bytes, Mapping[str, str]], bytes]


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401 - urllib hook
        return None


def _post_json(url: str, body: bytes, headers: Mapping[str, str], *, timeout: int = 60) -> bytes:
    netguard.require_allowed(url, purpose="online provider")
    request = Request(url, data=body, headers=dict(headers), method="POST")
    opener = build_opener(ProxyHandler({}), _NoRedirect())
    try:
        with opener.open(request, timeout=timeout) as response:
            payload = response.read(MAX_REPLY + 1)
    except HTTPError as exc:
        detail = exc.read(4096).decode("utf-8", "replace")
        raise OnlineRefused(f"the provider refused the request with HTTP {exc.code}: {detail[:300]}") from exc
    except URLError as exc:
        raise OnlineRefused(f"the provider did not answer ({exc})") from exc
    if len(payload) > MAX_REPLY:
        raise OnlineRefused("the provider reply was too large")
    return payload


class OnlinePlanProvider:
    """Sends one approved public/synthetic section and returns its raw spec."""

    def __init__(self, policy: OnlinePolicy, *, transport: Transport | None = None) -> None:
        self.policy = policy
        self.transport = transport or (lambda url, body, headers: _post_json(url, body, headers, timeout=policy.timeout))
        self.sent = 0

    def plan(self, payload: Payload, approval: Mapping[str, Any] | None) -> dict:
        self.policy.require_enabled()
        self.policy.require_host(payload.url)
        if approval is None:
            raise OnlineRefused("an approved payload is required before anything is sent")
        approval_module.check(approval, payload.digest)
        headers = {"Content-Type": "application/json"}
        key = self.policy.api_key()
        if key:
            headers["Authorization"] = f"Bearer {key}"
        raw = self.transport(payload.url, payload.body, headers)
        self.sent += 1
        try:
            reply = json.loads(raw)
            content = reply["choices"][0]["message"]["content"]
        except (json.JSONDecodeError, KeyError, IndexError, TypeError) as exc:
            raise OnlineRefused("the provider returned an unexpected reply") from exc
        try:
            spec = json.loads(content) if isinstance(content, str) else content
        except json.JSONDecodeError as exc:
            raise OnlineRefused(f"the provider did not return JSON: {exc.msg}") from exc
        if not isinstance(spec, dict):
            raise OnlineRefused("the provider returned JSON that is not a drawing spec")
        return spec
