"""The online boundary: off by default, public-or-synthetic content only.

Company mode never leaves this machine. A separate demo mode exists for
independently sourced public or synthetic material, and even there three gates
must pass before a byte is sent:

1. the mode is explicitly ``public_demo`` and the destination host is on the
   allow-list;
2. every source behind the request is marked public or synthetic; one company
   file in the context refuses the whole request;
3. one exact payload has been reviewed and approved by digest, and the bytes
   about to be sent hash to that digest.

There is no automatic fallback: if the gate refuses, the section is reported
unsupported and nothing is retried against another provider. Keys are read from
an environment variable at send time and are never written to a job folder, a
log line or a payload.
"""
from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass, field
from typing import Any, Mapping
from urllib.parse import urlsplit

PUBLIC = "public"
SYNTHETIC = "synthetic"
COMPANY = "company"
CONTENT_CLASSES = (PUBLIC, SYNTHETIC, COMPANY)
SAFE_CONTENT = (PUBLIC, SYNTHETIC)
MODES = ("disabled", "public_demo")


class OnlineRefused(RuntimeError):
    """Raised when the online boundary refuses a request. Never a warning."""


@dataclass(frozen=True)
class OnlinePolicy:
    mode: str = "disabled"
    provider_kind: str = "openai_compatible"
    base_url: str = ""
    model: str = ""
    api_key_env: str = ""
    allowed_hosts: tuple[str, ...] = ()
    max_payload_bytes: int = 32768
    timeout: int = 60
    response_format: str = "json_schema"

    @staticmethod
    def from_config(config: Any) -> "OnlinePolicy":
        get = config.get if hasattr(config, "get") else (lambda key, default=None: default)
        mode = str(get("online.mode", "disabled") or "disabled").strip().lower()
        if mode not in MODES:
            raise OnlineRefused(f"online.mode must be one of {', '.join(MODES)}, got {mode!r}")
        hosts = get("online.allowed_hosts", []) or []
        if isinstance(hosts, str):
            hosts = [hosts]
        return OnlinePolicy(
            mode=mode,
            provider_kind=str(get("online.provider.kind", "openai_compatible") or "openai_compatible"),
            base_url=str(get("online.provider.base_url", "") or ""),
            model=str(get("online.provider.model", "") or ""),
            api_key_env=str(get("online.provider.api_key_env", "") or ""),
            allowed_hosts=tuple(str(host).strip().lower() for host in hosts if str(host).strip()),
            max_payload_bytes=int(get("online.max_payload_bytes", 32768) or 32768),
            timeout=int(get("online.timeout", 60) or 60),
            response_format=str(get("online.response_format", "json_schema") or "json_schema"),
        )

    @property
    def enabled(self) -> bool:
        return self.mode == "public_demo"

    def require_enabled(self) -> None:
        if not self.enabled:
            raise OnlineRefused(
                "the online provider is disabled. Company mode is offline by design; "
                "only a separate public/synthetic demo can enable it (online.mode = public_demo)."
            )

    def require_host(self, url: str) -> str:
        """Prove the destination is https and on the allow-list. Returns the host."""
        parts = urlsplit(url)
        if parts.scheme != "https":
            raise OnlineRefused(f"an online destination must be https, got {parts.scheme or 'no scheme'!r}")
        host = (parts.hostname or "").lower()
        if not host:
            raise OnlineRefused("the online destination has no host")
        if host not in self.allowed_hosts:
            raise OnlineRefused(
                f"host {host!r} is not on online.allowed_hosts ({', '.join(self.allowed_hosts) or 'none'})"
            )
        return host

    def api_key(self) -> str:
        if not self.api_key_env:
            return ""
        value = os.environ.get(self.api_key_env, "")
        if not value:
            raise OnlineRefused(
                f"the provider key is missing: set {self.api_key_env} in the environment of the process that sends"
            )
        return value

    def to_dict(self) -> dict:
        """A view safe to show and log: no key, only the name of its variable."""
        return {"mode": self.mode, "provider_kind": self.provider_kind, "base_url": self.base_url,
                "model": self.model, "api_key_env": self.api_key_env,
                "key_present": bool(self.api_key_env and os.environ.get(self.api_key_env)),
                "allowed_hosts": list(self.allowed_hosts), "max_payload_bytes": self.max_payload_bytes}


@dataclass
class RootContent:
    """What kind of content an approved intake root holds. Company by default."""

    label: str
    content: str = COMPANY

    def __post_init__(self) -> None:
        if self.content not in CONTENT_CLASSES:
            raise OnlineRefused(f"root {self.label!r} has content {self.content!r}; use one of {', '.join(CONTENT_CLASSES)}")


def root_contents(config: Any) -> dict[str, str]:
    """Read ``intake.roots[].content``, keyed by label and by resolved path.

    A root that does not say stays company. The path key lets a brief that was
    produced with a different label still classify correctly.
    """
    get = config.get if hasattr(config, "get") else (lambda key, default=None: default)
    mapping: dict[str, str] = {}
    for index, raw in enumerate(get("intake.roots", []) or []):
        if isinstance(raw, Mapping):
            label = str(raw.get("label") or f"root{index + 1}")
            content = str(raw.get("content") or COMPANY).strip().lower()
            path = str(raw.get("path") or "")
        else:
            label, content, path = f"root{index + 1}", COMPANY, str(raw)
        if content not in CONTENT_CLASSES:
            raise OnlineRefused(f"root {label!r} has content {content!r}; use one of {', '.join(CONTENT_CLASSES)}")
        mapping[label] = content
        if path:
            mapping[os.path.abspath(path)] = content
    return mapping


def _content_for(source: Mapping[str, Any], contents: Mapping[str, str]) -> str:
    root = str(source.get("root") or source.get("root_label") or "")
    if root in contents:
        return contents[root]
    path = str(source.get("path") or "")
    for key, value in contents.items():
        if path and (path == key or path.startswith(key.rstrip("/") + "/")):
            return value
    return COMPANY


def classify(sources: list[Mapping[str, Any]], contents: Mapping[str, str]) -> tuple[str, list[str]]:
    """Classify a request by its sources. One company source makes it private.

    A source whose root is not described stays company content: an unlabelled
    file is never assumed to be safe to send.
    """
    if not sources:
        # No source at all means unlabelled text (a typed prompt, for instance).
        # It is never assumed to be safe to send.
        return COMPANY, ["no source: unlabelled text"]
    private: list[str] = []
    for source in sources:
        root = str(source.get("root") or source.get("root_label") or "")
        content = _content_for(source, contents)
        if content not in SAFE_CONTENT:
            private.append(f"{root or 'unlabelled source'}:{source.get('path') or ''}")
    if private:
        return COMPANY, private
    return PUBLIC, []


def digest_bytes(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()
