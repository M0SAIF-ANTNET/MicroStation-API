"""Optional, approved fetch of one curated public source.

Same gates as the online provider: the demo mode must be on, the host must be
allowed, the URL must be one of the curated catalog entries, and one exact
request must be approved by digest. Fetched text is bounded and stored with its
URL, SHA-256 and fetch time so a note can always be traced back.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Mapping
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .. import netguard
from ..learning import LearningSource
from . import approval as approval_module
from .policy import OnlinePolicy, OnlineRefused, digest_bytes

MAX_FETCH = 512 * 1024
MAX_TEXT = 100_000
Transport = Callable[[str, Mapping[str, str]], bytes]


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401 - urllib hook
        return None


def _get(url: str, headers: Mapping[str, str], *, timeout: int = 30) -> bytes:
    netguard.require_allowed(url, purpose="public source fetch")
    opener = build_opener(ProxyHandler({}), _NoRedirect())
    try:
        with opener.open(Request(url, headers=dict(headers), method="GET"), timeout=timeout) as response:
            body = response.read(MAX_FETCH + 1)
    except HTTPError as exc:
        raise OnlineRefused(f"the source refused the request with HTTP {exc.code}") from exc
    except URLError as exc:
        raise OnlineRefused(f"the source did not answer ({exc})") from exc
    if len(body) > MAX_FETCH:
        raise OnlineRefused("the source reply was too large")
    return body


@dataclass(frozen=True)
class PublicRequest:
    url: str
    host: str
    digest: str
    body: bytes

    @property
    def preview(self) -> dict:
        return {"url": self.url, "purpose": "fetch one curated public learning source"}

    @property
    def content_class(self) -> str:
        return "public"


def build_fetch_request(source: LearningSource, policy: OnlinePolicy) -> PublicRequest:
    policy.require_enabled()
    host = policy.require_host(source.url)
    body = json.dumps({"url": source.url, "id": source.id}, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return PublicRequest(url=source.url, host=host, digest=digest_bytes(body), body=body)


class PublicSourceFetcher:
    def __init__(self, policy: OnlinePolicy, *, transport: Transport | None = None) -> None:
        self.policy = policy
        self.transport = transport or (lambda url, headers: _get(url, headers, timeout=self.policy.timeout))

    def fetch(self, request: PublicRequest, approval: Mapping[str, Any] | None) -> dict:
        self.policy.require_enabled()
        self.policy.require_host(request.url)
        if approval is None:
            raise OnlineRefused("an approved request is required before anything is fetched")
        approval_module.check(approval, request.digest)
        raw = self.transport(request.url, {"Accept": "text/html,text/plain;q=0.9,*/*;q=0.1"})
        text = raw.decode("utf-8", "replace")
        return {"url": request.url, "bytes": len(raw), "sha256": digest_bytes(raw),
                "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
                "text": text[:MAX_TEXT], "truncated": len(text) > MAX_TEXT}
