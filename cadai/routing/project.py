"""Glue between a finished project and :func:`cadai.routing.decide`.

A section carries two facts from the run: its ``failure`` code and the sources
it came from. Everything else (mode, allow-lists, whether a provider is
configured) is read from the config and, when the dashboard is serving, from the
in-memory provider session. That is why routing is computed twice: once when the
job is written, and again when the page reads it, because the engineer may
configure a provider after the run.
"""
from __future__ import annotations

import os
from typing import Any, Iterable, Mapping
from urllib.parse import urlsplit

from ..netguard import guard_status
from ..online import OnlinePolicy, OnlineRefused, classify, root_contents
from . import LOCAL_OK, RouteContext, decide


def content_class_for(sources: Iterable[Mapping[str, Any]], config: Any) -> str:
    """A source that declares its class is believed only when every source agrees.

    Unlabelled stays company: the safe default never changes because a folder was
    read through a demo intake rather than through intake.roots.
    """
    rows = list(sources)
    declared = [str(row.get("content") or "").strip().lower() for row in rows]
    if rows and all(value in ("public", "synthetic") for value in declared):
        return "public" if "public" in declared else "synthetic"
    if rows and all(value in ("public", "synthetic", "company") for value in declared) and "company" in declared:
        return "company"
    try:
        contents = root_contents(config)
        content_class, _private = classify(list(sources), contents)
    except OnlineRefused:
        return "company"
    return content_class


def _policy(config: Any) -> OnlinePolicy:
    try:
        return OnlinePolicy.from_config(config)
    except OnlineRefused:
        return OnlinePolicy()


def context_for(config: Any, *, content_class: str, provider_state: Mapping[str, Any] | None = None) -> RouteContext:
    policy = _policy(config)
    guard = guard_status()
    if provider_state is None:
        host = (urlsplit(policy.base_url).hostname or "").lower() if policy.base_url else ""
        configured = bool(policy.base_url and policy.model)
        key = bool(policy.api_key_env and os.environ.get(policy.api_key_env))
        host_allowed = bool(host) and host in policy.allowed_hosts
    else:
        configured = bool(provider_state.get("provider_configured"))
        key = bool(provider_state.get("key_configured"))
        host_allowed = bool(provider_state.get("host_allowed"))
    network_allowed = bool(guard.get("allow_outbound")) and host_allowed
    return RouteContext(content_class=content_class, online_mode=policy.mode, provider_configured=configured,
                        key_configured=key, host_allowed=host_allowed, network_allowed=network_allowed)


def route_section(config: Any, section: Mapping[str, Any],
                  provider_state: Mapping[str, Any] | None = None) -> dict:
    content_class = section.get("content_class") or content_class_for(section.get("sources") or [], config)
    failure = str(section.get("failure") or (LOCAL_OK if section.get("status") == "planned" else ""))
    ctx = context_for(config, content_class=content_class, provider_state=provider_state)
    decision = decide(failure, ctx)
    decision["content_class"] = content_class
    return decision


def route_sections(config: Any, sections: Iterable[Mapping[str, Any]],
                   provider_state: Mapping[str, Any] | None = None) -> dict[str, dict]:
    return {str(section.get("id")): route_section(config, section, provider_state) for section in sections}


def provider_state_from(policy: OnlinePolicy, *, provider: str, model: str, key_configured: bool,
                        host: str) -> dict:
    """The four facts routing needs about the dashboard's session."""
    return {"provider_configured": bool(provider and model), "key_configured": bool(key_configured),
            "host_allowed": bool(host) and host.lower() in policy.allowed_hosts}
