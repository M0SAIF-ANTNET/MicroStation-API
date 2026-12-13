"""Planners turn a request into a drawing spec. Swap one for another freely."""
from .base import (PlanRequest, Planner, PlannerCancelled, PlannerError, PlannerResult, PlannerTimeout,
                   PlannerUnavailable)
from .pipeline import JobPlan, PlannerPipeline

__all__ = ["PlanRequest", "Planner", "PlannerCancelled", "PlannerError", "PlannerResult", "PlannerTimeout",
           "PlannerUnavailable",
           "JobPlan", "PlannerPipeline", "build_planner"]


def build_planner(name: str, config=None):
    """Create a planner by name: rule_based, ollama, openai_compatible."""
    name = (name or "rule_based").strip().lower()
    if name in ("rule_based", "rules", "offline"):
        from .rule_based import RuleBasedPlanner
        return RuleBasedPlanner()
    if name == "ollama":
        from .ollama import OllamaPlanner
        local = {}
        if config is not None and hasattr(config, "get"):
            local = config.get("network.local_model", {}) or {}
        # 0 is the default and means no deadline: a run waits for the model.
        timeout = 0
        if config is not None and hasattr(config, "get"):
            timeout = int(config.get("planner.timeout", 0) or 0)
        return OllamaPlanner(host=local.get("host", "127.0.0.1"), port=int(local.get("port", 11434)),
                             timeout=timeout)
    if name in ("openai_compatible", "openai-compatible", "local_http"):
        from .openai_compat import OpenAICompatiblePlanner
        return OpenAICompatiblePlanner()
    raise PlannerError(f"unknown planner {name!r}; choose rule_based, ollama or openai_compatible")
