"""The only destinations this build can offer.

A provider is chosen from this fixed catalog. Its base URL and host come from
here, never from the page, a job, a request body or a config file, so there is
no field anywhere that accepts a URL: "no arbitrary destinations" is a property
of the shape of the settings, not a check that can be forgotten.

Adding a provider is a code change with a review, which is the point. A new
entry must speak the OpenAI chat-completions shape this client already sends.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .policy import OnlineRefused

MODEL_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/\-]{0,79}\Z")
CHAT_PATH = "/v1/chat/completions"


@dataclass(frozen=True)
class ProviderEntry:
    id: str
    label: str
    base_url: str
    host: str
    example_models: tuple[str, ...]
    docs: str
    note: str

    def to_dict(self) -> dict:
        return {"id": self.id, "label": self.label, "host": self.host, "docs": self.docs,
                "example_models": list(self.example_models), "note": self.note,
                "chat_url": self.base_url + CHAT_PATH}


CATALOG: tuple[ProviderEntry, ...] = (
    ProviderEntry(
        id="openai",
        label="OpenAI",
        base_url="https://api.openai.com",
        host="api.openai.com",
        example_models=("gpt-4.1-mini", "gpt-4o-mini"),
        docs="https://platform.openai.com/docs/api-reference/chat",
        note="Chat Completions with a JSON Schema response_format.",
    ),
    ProviderEntry(
        id="openrouter",
        label="OpenRouter",
        base_url="https://openrouter.ai/api",
        host="openrouter.ai",
        example_models=("openai/gpt-4.1-mini", "anthropic/claude-3.5-sonnet"),
        docs="https://openrouter.ai/docs",
        note="One key, many vendors. Model ids are vendor-prefixed.",
    ),
)

BY_ID = {entry.id: entry for entry in CATALOG}


def resolve(provider_id: str) -> ProviderEntry:
    """Return the catalog entry, or refuse. There is no custom URL path."""
    key = str(provider_id or "").strip().lower()
    if key not in BY_ID:
        raise OnlineRefused(
            f"provider {provider_id!r} is not in this build's catalog ({', '.join(BY_ID)}). "
            "A destination is never typed in: add it to cadai/online/catalog.py and rebuild."
        )
    return BY_ID[key]


def check_model(model: str) -> str:
    text = str(model or "").strip()
    if not MODEL_RE.match(text):
        raise OnlineRefused("a model id is 1-80 characters: letters, digits, dot, dash, colon, slash or underscore")
    return text


def listing() -> list[dict]:
    return [entry.to_dict() for entry in CATALOG]
