"""Decide, deterministically, whether a section may go to a provider at all.

The orchestrator is local-first: the rule-based parser and the local model try a
section in order. When neither can draw it, this module answers one question
with no model and no network:

    is this a failure a provider could fix, and is it allowed to?

The distinction that matters most is between an *engine* limit and a *planner*
limit. MicroStation V8i cannot draw arcs in this build; no provider can change
that, so an arc section is never offered online. A local model that returns an
invalid plan for public text is a different thing: that is a candidate for the
engineer's own provider, after an exact payload is reviewed and approved.

Nothing here sends anything, and nothing here decides to send. The strongest
answer is ``offer_online``, which only enables the review step.
"""
from __future__ import annotations

from dataclasses import dataclass

LOCAL_OK = "local_ok"
ENGINE_UNSUPPORTED = "engine_unsupported"
LOCAL_PLANNING_FAILURE = "local_planning_failure"
LOCAL_UNAVAILABLE = "local_unavailable"
LOCAL_TIMEOUT = "local_timeout"
LOCAL_REFUSED = "local_refused"
MISSING_INPUT = "missing_input"
NOT_CONFIGURED = "not_configured"
CONTENT_PRIVATE = "content_private"
APPROVAL_PENDING = "approval_pending"
SENT = "sent"
SEND_FAILED = "send_failed"

REASONS = {
    LOCAL_OK: "drawn locally",
    ENGINE_UNSUPPORTED: "the drawing engine cannot draw this",
    LOCAL_PLANNING_FAILURE: "the local planner could not turn this text into a valid drawing",
    LOCAL_UNAVAILABLE: "the local model did not answer",
    LOCAL_TIMEOUT: "the local model ran past its deadline",
    LOCAL_REFUSED: "the local model refused the request",
    MISSING_INPUT: "the approved text does not contain what is needed",
    NOT_CONFIGURED: "no planner was configured for this section",
    CONTENT_PRIVATE: "the source is company or unlabelled content",
    APPROVAL_PENDING: "waiting for approval of one exact payload",
    SENT: "sent once with an approved payload",
    SEND_FAILED: "the provider call failed; nothing was retried",
}

# Actions the UI can take. "send" is deliberately absent: only an approval of an
# exact digest followed by an explicit send request can send anything.
NONE = "none"
STOP = "stop"
RETRY_LOCAL = "retry_local"
NEEDS_INPUT = "needs_input"
OFFER_ONLINE = "offer_online"


@dataclass(frozen=True)
class RouteContext:
    content_class: str = "company"
    online_mode: str = "disabled"
    provider_configured: bool = False
    key_configured: bool = False
    host_allowed: bool = False
    network_allowed: bool = False

    @property
    def safe_content(self) -> bool:
        return self.content_class in ("public", "synthetic")

    def blockers(self) -> list[dict]:
        out: list[dict] = []
        if self.online_mode != "public_demo":
            out.append({"code": "company_mode",
                        "text": "company mode: online.mode is not public_demo, so no outbound path exists"})
        if not self.provider_configured:
            out.append({"code": "provider_missing", "text": "no provider is chosen in the dashboard"})
        elif not self.key_configured:
            out.append({"code": "key_missing", "text": "no provider key is held in this server run"})
        if self.provider_configured and not self.host_allowed:
            out.append({"code": "host_not_allowed",
                        "text": "the provider host is not on online.allowed_hosts in the local config"})
        if self.provider_configured and not self.network_allowed:
            out.append({"code": "network_blocked",
                        "text": "the network policy still blocks outbound connections (network.allow_outbound)"})
        return out


def decide(failure: str, ctx: RouteContext) -> dict:
    """Map one section's local outcome to a routing decision.

    Pure and ordered. The first rule that matches wins, so a company source can
    never be routed even if every other condition is favourable.
    """
    reason = failure or LOCAL_PLANNING_FAILURE
    base = {"reason": reason, "reason_text": REASONS.get(reason, reason),
            "content_class": ctx.content_class, "blockers": []}

    if reason == LOCAL_OK:
        return {**base, "action": NONE, "routable": False, "why": "drawn locally"}
    if reason == ENGINE_UNSUPPORTED:
        return {**base, "action": STOP, "routable": False,
                "why": "the drawing engine cannot draw this, and a provider cannot change the engine; "
                       "choose a backend that supports it or simplify the section",
                "blockers": [{"code": "engine_unsupported",
                              "text": "an engine limit is not a planning limit: nothing is sent"}]}
    if reason == LOCAL_TIMEOUT:
        return {**base, "action": RETRY_LOCAL, "routable": False,
                "why": "the local model took the request and did not finish before the deadline. That is a slow "
                       "run, not a missing service: raise planner.timeout (or the timeout on the request), use a "
                       "smaller model, or run the work as a folder project so each section gets its own call. "
                       "Nothing is sent to a provider on a timeout.",
                "blockers": [{"code": "local_timeout",
                              "text": "a timeout is never routed to a provider and is never retried automatically"}]}
    if reason == LOCAL_UNAVAILABLE:
        return {**base, "action": RETRY_LOCAL, "routable": False,
                "why": "the local model did not answer. A network failure is never routed to a provider; "
                       "start the local model and try again",
                "blockers": [{"code": "local_unavailable",
                              "text": "no automatic fallback on a connection failure"}]}
    if reason == MISSING_INPUT:
        return {**base, "action": NEEDS_INPUT, "routable": False,
                "why": "the approved text is missing a dimension or a shape; a provider is not allowed to invent one",
                "blockers": [{"code": "missing_input", "text": "add the missing values to the source file"}]}
    if reason == NOT_CONFIGURED:
        return {**base, "action": RETRY_LOCAL, "routable": False,
                "why": "choose a planner for this project (rule_based or a local model)",
                "blockers": [{"code": "not_configured", "text": "no planner configured"}]}
    if not ctx.safe_content:
        return {**base, "action": STOP, "routable": False,
                "why": "this section comes from a company or unlabelled source; it never leaves the machine",
                "blockers": [{"code": "content_private",
                              "text": "company content is refused before any payload is built"}]}

    blockers = ctx.blockers()
    if blockers:
        return {**base, "action": STOP, "routable": False,
                "why": "the local planner could not draw this section, and no send path is open",
                "blockers": blockers}
    return {**base, "action": OFFER_ONLINE, "routable": True,
            "why": "the local planner could not draw this section from public/synthetic text. "
                   "Your provider may be able to; review the exact payload first.",
            "blockers": []}


def summary(decisions) -> dict:
    """Counts for a project status line."""
    rows = list(decisions)
    return {"sections": len(rows),
            "local": sum(1 for row in rows if row.get("reason") == LOCAL_OK),
            "offer_online": sum(1 for row in rows if row.get("action") == OFFER_ONLINE),
            "blocked": sum(1 for row in rows if row.get("action") in (STOP, NEEDS_INPUT, RETRY_LOCAL))}


__all__ = ["RouteContext", "decide", "summary", "REASONS", "LOCAL_OK", "ENGINE_UNSUPPORTED",
           "LOCAL_PLANNING_FAILURE", "LOCAL_UNAVAILABLE", "LOCAL_TIMEOUT", "LOCAL_REFUSED", "MISSING_INPUT",
           "NOT_CONFIGURED", "CONTENT_PRIVATE", "APPROVAL_PENDING", "SENT", "SEND_FAILED",
           "NONE", "STOP", "RETRY_LOCAL", "NEEDS_INPUT", "OFFER_ONLINE"]


# -- routing a sub-task by what it needs and what it may touch -------------

ROUTE_DETERMINISTIC = "deterministic"
ROUTE_LOCAL = "local_model"
ROUTE_ONLINE = "online"
ROUTE_BLOCKED = "blocked"


def route_section(*, content: str, deterministic: bool, model_configured: bool,
                  provider_configured: bool, needs_model: bool = True) -> dict:
    """Which engine should draw this sub-task, and why.

    The one rule that overrides everything else: company-classified content is
    never routed to an online provider. That is decided here, in the routing
    decision, so it is enforced on every path and shown when it blocks one - not
    left to a document or to a later check.
    """
    content = (content or "company").strip().lower()
    if deterministic and not needs_model:
        return {"route": ROUTE_DETERMINISTIC, "routable": True,
                "reason": "every item states its own geometry, so the requirement executor draws it with no model"}
    if deterministic:
        return {"route": ROUTE_DETERMINISTIC, "routable": True,
                "reason": "the items state their own geometry; no model is needed"}
    if content == "company":
        return {"route": ROUTE_LOCAL, "routable": True, "blocked_online": True,
                "reason": ("company content never leaves this machine, so the online route is refused here; "
                           "the local model draws it")}
    if provider_configured:
        return {"route": ROUTE_ONLINE, "routable": True,
                "reason": "public content, no numbers to draw locally, and a provider is configured"}
    if model_configured:
        return {"route": ROUTE_LOCAL, "routable": True,
                "reason": "public content and a local model is configured; no provider key is set"}
    return {"route": ROUTE_BLOCKED, "routable": False,
            "reason": "no local model and no provider: this item cannot be drawn here"}


def route_requirements(requirements, *, content: str, model_configured: bool,
                       provider_configured: bool) -> dict:
    """Split a request into sub-tasks and say which engine draws each."""
    from ..requirements import build
    _, unresolved = build(requirements)
    blocked_ids = {id(req) for req in unresolved}
    rows = []
    for req in requirements:
        drawable = id(req) not in blocked_ids
        decision = route_section(content=content, deterministic=drawable,
                                 model_configured=model_configured,
                                 provider_configured=provider_configured,
                                 needs_model=not drawable)
        rows.append({"id": req.id, "item": req.index, "kind": req.kind, "text": req.text[:200],
                     **decision})
    counts: dict[str, int] = {}
    for row in rows:
        counts[row["route"]] = counts.get(row["route"], 0) + 1
    return {"content": content, "subtasks": len(rows), "routes": counts, "items": rows}
