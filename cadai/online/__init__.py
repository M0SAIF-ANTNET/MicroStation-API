"""Optional online demo: public/synthetic content only, one approved payload at a time.

Everything in this package is inert until an operator sets ``online.mode`` to
``public_demo`` and allows one host. Company mode never reaches it. See
``docs/online-provider.md`` for the contract and for what is deliberately not
implemented in this build.
"""
from __future__ import annotations

from .approval import approve, check, create_request, load
from .client import OnlinePlanProvider
from .payload import Payload, build_section_payload
from .policy import COMPANY, CONTENT_CLASSES, MODES, PUBLIC, SYNTHETIC, OnlinePolicy, OnlineRefused, RootContent, classify, root_contents
from .public import PublicRequest, PublicSourceFetcher, build_fetch_request

__all__ = [
    "OnlinePolicy", "OnlineRefused", "RootContent", "classify", "root_contents", "COMPANY", "PUBLIC",
    "SYNTHETIC", "MODES", "CONTENT_CLASSES", "Payload", "build_section_payload", "OnlinePlanProvider",
    "create_request", "approve", "load", "check", "PublicRequest", "PublicSourceFetcher", "build_fetch_request",
]
