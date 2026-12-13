"""The user's provider choice and key, held in this process's memory only.

The key is entered in the local dashboard, travels over loopback in one request,
and lives in this object until the server stops. It is never written to a config
file, a job folder, a log line, a response, an error message or a payload; the
only thing ever reported about it is that it is present and when it was set.

Persistence is deliberately not implemented. A key on disk is a key that
survives a stolen laptop; the operator can still set one in the environment
(``online.provider.api_key_env``) when a machine must start unattended.
"""
from __future__ import annotations

import re
import threading
from dataclasses import replace
from datetime import datetime, timezone
from typing import Any

from . import catalog
from .policy import OnlinePolicy, OnlineRefused

KEY_RE = re.compile(r"[A-Za-z0-9\-_\.:=+/]{8,512}\Z")
MAX_MODEL = 80


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


class ProviderSession:
    """One provider, one model, one key, for the lifetime of this server run."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._provider = ""
        self._model = ""
        self._key = ""
        self._set_at = ""

    # -- writing -------------------------------------------------------
    def configure(self, *, provider: str, model: str, key: str) -> dict:
        entry = catalog.resolve(provider)
        clean_model = catalog.check_model(model)
        value = str(key or "").strip()
        if not value:
            raise OnlineRefused("a key is required to configure a provider")
        if not KEY_RE.match(value):
            # The value itself is never echoed, not even its length.
            raise OnlineRefused(
                "that key does not look like an API key (8-512 characters, no spaces or control characters)"
            )
        with self._lock:
            self._provider = entry.id
            self._model = clean_model
            self._key = value
            self._set_at = _now()
        return self.describe()

    def clear(self) -> dict:
        with self._lock:
            self._provider = ""
            self._model = ""
            self._key = ""
            self._set_at = ""
        return self.describe()

    # -- reading -------------------------------------------------------
    @property
    def provider(self) -> str:
        return self._provider

    @property
    def model(self) -> str:
        return self._model

    def entry(self) -> catalog.ProviderEntry | None:
        return catalog.BY_ID.get(self._provider)

    def key(self) -> str:
        with self._lock:
            value = self._key
        if not value:
            raise OnlineRefused("no provider key is configured in this server run; enter it in the dashboard")
        return value

    def describe(self) -> dict:
        entry = self.entry()
        return {
            "provider": self._provider,
            "label": entry.label if entry else "",
            "model": self._model,
            "host": entry.host if entry else "",
            "chat_url": entry.base_url + catalog.CHAT_PATH if entry else "",
            "key_configured": bool(self._key),
            "key_source": "process memory (this server run only)" if self._key else "",
            "set_at": self._set_at,
            "response_format": entry.response_format if entry else "",
            "docs": entry.docs if entry else "",
            "models_doc": entry.models_doc if entry else "",
            "compat": entry.compat if entry else "",
            "example_models": list(entry.example_models) if entry else [],
        }

    def policy(self, base: OnlinePolicy) -> OnlinePolicy:
        """The base policy with the dashboard's destination and model applied."""
        entry = self.entry()
        if entry is None:
            raise OnlineRefused("choose a provider in the dashboard first")
        return replace(base, provider_kind=entry.id, base_url=entry.base_url, model=self._model,
                       api_key_env="", response_format=entry.response_format)

    def to_dict(self) -> dict[str, Any]:
        return self.describe()
