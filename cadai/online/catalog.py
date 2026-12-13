"""The only destinations this build can offer.

A provider is chosen from this fixed catalog. Its base URL and host come from
here, never from the page, a job, a request body or a config file, so there is
no field anywhere that accepts a URL: "no arbitrary destinations" is a property
of the shape of the settings, not a check that can be forgotten.

Every entry is here because its own documentation states the chat-completions
endpoint, and the host is fixed in code. The catalog also records, per provider,
which structured-output mode this build sends, because that is the one part of
the request that is not universally supported:

* ``json_schema`` - the request carries the drawing schema as a strict JSON
  Schema ``response_format``. Strongest, but only providers that document schema
  based structured output accept it.
* ``json_object`` - the request asks for JSON output and the drawing schema
  travels in the prompt. The reply is validated against the schema locally
  either way, so a weaker mode cannot produce an invalid drawing; it only gives
  the model less guidance.

No provider here has been called from this build: there is no account and no
key, and the build refuses to send in company mode. Each entry says so, and the
docs link is the place to confirm the endpoint and the model ids for yourself.
Model ids change often, so only ids that were read from the provider's own
documentation are listed, and every entry links to the provider's model list.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .policy import OnlineRefused

MODEL_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/\-]{0,79}\Z")
CHAT_PATH = "/v1/chat/completions"
# Fireworks, Groq and DeepSeek document their own base paths; CHAT_PATH is
# appended to whatever base_url an entry carries.
COMPAT_NOTE = "documented endpoint; not called from this build"


@dataclass(frozen=True)
class ProviderEntry:
    id: str
    label: str
    base_url: str
    host: str
    example_models: tuple[str, ...]
    docs: str
    note: str
    models_doc: str = ""
    response_format: str = "json_schema"
    compat: str = COMPAT_NOTE

    def to_dict(self) -> dict:
        return {"id": self.id, "label": self.label, "host": self.host, "docs": self.docs,
                "example_models": list(self.example_models), "note": self.note,
                "models_doc": self.models_doc, "response_format": self.response_format,
                "compat": self.compat,
                "chat_url": self.base_url + CHAT_PATH}


CATALOG: tuple[ProviderEntry, ...] = (
    ProviderEntry(
        id="openai",
        label="OpenAI",
        base_url="https://api.openai.com",
        host="api.openai.com",
        example_models=(),
        docs="https://platform.openai.com/docs/api-reference/chat",
        models_doc="https://platform.openai.com/docs/models",
        note="Chat Completions with a JSON Schema response_format.",
    ),
    ProviderEntry(
        id="openrouter",
        label="OpenRouter",
        base_url="https://openrouter.ai/api",
        host="openrouter.ai",
        example_models=(),
        docs="https://openrouter.ai/docs/api-reference/chat-completion",
        models_doc="https://openrouter.ai/models",
        note="One key, many vendors. Model ids are vendor-prefixed; structured outputs are "
             "documented per compatible model.",
    ),
    ProviderEntry(
        id="groq",
        label="Groq",
        base_url="https://api.groq.com/openai",
        host="api.groq.com",
        example_models=(),
        docs="https://console.groq.com/docs/openai",
        models_doc="https://console.groq.com/docs/models",
        note="OpenAI-compatible base https://api.groq.com/openai/v1. Strict schema output is "
             "documented for selected models only.",
    ),
    ProviderEntry(
        id="xai",
        label="xAI (Grok)",
        base_url="https://api.x.ai",
        host="api.x.ai",
        example_models=("grok-4.7",),
        docs="https://docs.x.ai/docs/overview",
        models_doc="https://docs.x.ai/docs/models",
        response_format="json_object",
        note="OpenAI-compatible base https://api.x.ai/v1. Schema-constrained output is documented "
             "for the Responses API, so this build asks for JSON output and validates locally.",
    ),
    ProviderEntry(
        id="deepseek",
        label="DeepSeek",
        base_url="https://api.deepseek.com",
        host="api.deepseek.com",
        example_models=("deepseek-flash", "deepseek-v4-pro"),
        docs="https://api-docs.deepseek.com/api/create-chat-completion",
        models_doc="https://api-docs.deepseek.com/quick_start/pricing",
        response_format="json_object",
        note="Base https://api.deepseek.com. JSON output is documented as response_format "
             "json_object, so the drawing schema travels in the prompt.",
    ),
    ProviderEntry(
        id="cerebras",
        label="Cerebras",
        base_url="https://api.cerebras.ai",
        host="api.cerebras.ai",
        example_models=("gpt-oss-120b", "qwen-3.8-27b"),
        docs="https://inference-docs.cerebras.ai/api-reference/chat-completions",
        models_doc="https://inference-docs.cerebras.ai/models/overview",
        response_format="json_object",
        note="OpenAI-compatible chat completions at https://api.cerebras.ai/v1/chat/completions.",
    ),
    ProviderEntry(
        id="fireworks",
        label="Fireworks AI",
        base_url="https://api.fireworks.ai/inference",
        host="api.fireworks.ai",
        example_models=("accounts/fireworks/models/glm-5p3-flash",),
        docs="https://docs.fireworks.ai/api-reference/post-chatcompletions",
        models_doc="https://fireworks.ai/models",
        note="OpenAI-compatible chat completions at https://api.fireworks.ai/inference/v1. Model ids "
             "are account-scoped paths.",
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


def response_format_for(provider_id: str) -> str:
    entry = BY_ID.get(str(provider_id or "").strip().lower())
    return entry.response_format if entry else "json_schema"


def listing() -> list[dict]:
    return [entry.to_dict() for entry in CATALOG]
