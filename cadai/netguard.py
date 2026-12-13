"""Deny-by-default outbound network guard.

The pipeline is meant to run on an air-gapped engineering machine, so the
default posture is: nothing may leave this process except a loopback call to a
local model. This module enforces that inside Python, in addition to whatever
the company firewall does:

* ``install_guard()`` adds an audit hook that refuses ``socket.connect`` and
  ``socket.getaddrinfo`` for any non-loopback host.
* ``require_loopback()`` checks a configured model or storage URL before use.
* ``guard_status()`` reports the current posture so the API and the UI can show
  it instead of claiming offline operation on faith.

What this cannot do: stop a child process (MicroStation, a model server) from
using the network, or replace a firewall. See docs/operations/offline-deployment.md.
"""
from __future__ import annotations

import ipaddress
import sys
import threading
from typing import Iterable, Sequence
from urllib.parse import urlsplit

LOOPBACK_NAMES = {"localhost", "localhost.localdomain", "ip6-localhost", "::1"}
_state = {"installed": False, "allow_outbound": False, "allowed_hosts": (), "blocked": []}
_lock = threading.Lock()


class OfflineViolation(RuntimeError):
    """Raised when code tries to reach a host the offline policy forbids."""


def is_loopback(host: str | None) -> bool:
    if host is None:
        return True
    text = str(host).strip().strip("[]").lower()
    if text in ("", "0.0.0.0", "::"):
        return False
    if text in LOOPBACK_NAMES:
        return True
    try:
        address = ipaddress.ip_address(text)
    except ValueError:
        return False
    return address.is_loopback


def _allowed(host: str | None) -> bool:
    if is_loopback(host):
        return True
    if not _state["allow_outbound"]:
        return False
    if host is None:
        return True
    return str(host).lower() in _state["allowed_hosts"]


def _record(host: str, detail: str) -> None:
    blocked = _state["blocked"]
    blocked.append({"host": str(host), "detail": detail})
    del blocked[:-20]


def _audit(event: str, args: tuple) -> None:
    if event == "socket.getaddrinfo":
        host = args[0] if args else None
        if isinstance(host, (bytes, bytearray)):
            host = host.decode("ascii", "replace")
        if host is not None and not _allowed(str(host)):
            _record(str(host), "getaddrinfo")
            raise OfflineViolation(f"offline policy blocked DNS lookup for {host!r}")
    elif event == "socket.connect":
        address = args[1] if len(args) > 1 else None
        host = None
        if isinstance(address, tuple) and address:
            host = address[0]
        elif isinstance(address, (str, bytes, bytearray)):
            return  # AF_UNIX socket path, local by definition
        if host is not None and not _allowed(str(host)):
            _record(str(host), "connect")
            raise OfflineViolation(f"offline policy blocked a connection to {host!r}")


def install_guard(*, allow_outbound: bool = False, allowed_hosts: Iterable[str] = ()) -> dict:
    """Install the audit hook once and set the policy for this process."""
    with _lock:
        _state["allow_outbound"] = bool(allow_outbound)
        _state["allowed_hosts"] = tuple(str(host).lower() for host in allowed_hosts)
        if not _state["installed"]:
            sys.addaudithook(_audit)
            _state["installed"] = True
    return guard_status()


def guard_status() -> dict:
    return {
        "installed": _state["installed"],
        "policy": "allow-listed" if _state["allow_outbound"] else "loopback-only",
        "allow_outbound": _state["allow_outbound"],
        "allowed_hosts": list(_state["allowed_hosts"]),
        "blocked_recent": list(_state["blocked"][-5:]),
    }


def require_loopback(url: str, *, purpose: str = "endpoint") -> str:
    """Validate that a URL points at this machine; return the host."""
    parts = urlsplit(url if "://" in url else f"http://{url}")
    host = parts.hostname
    if parts.scheme not in ("http", "https"):
        raise OfflineViolation(f"{purpose} must use http on loopback, got scheme {parts.scheme!r}.")
    if not _allowed(host):
        raise OfflineViolation(
            f"{purpose} {url!r} is not loopback and outbound networking is disabled. "
            "Run the model on this machine or ask IT for an allow-listed internal host."
        )
    return host or ""


def require_allowed(url: str, *, purpose: str = "endpoint") -> str:
    """Prove a URL is reachable under the current policy (loopback or allow-listed).

    This is the check the separate online demo uses before it sends anything.
    It does not enable networking by itself: ``install_guard`` must already have
    allow_outbound set and the host listed.
    """
    parts = urlsplit(url if "://" in url else f"https://{url}")
    host = parts.hostname
    if parts.scheme not in ("http", "https"):
        raise OfflineViolation(f"{purpose} must use http or https, got scheme {parts.scheme!r}.")
    if not _allowed(host):
        raise OfflineViolation(
            f"{purpose} {url!r} is blocked by the network policy. This build stays offline unless an operator "
            "explicitly allows outbound networking and this host."
        )
    return host or ""


def check_hosts(hosts: Sequence[str]) -> list[str]:
    return [host for host in hosts if not is_loopback(host)]
