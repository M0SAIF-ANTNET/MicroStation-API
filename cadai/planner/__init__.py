"""Planners turn a request into a drawing spec. Swap one for another freely."""
from .base import (PlanRequest, Planner, PlannerCancelled, PlannerError, PlannerResult, PlannerTimeout,
                   PlannerUnavailable)
from .pipeline import JobPlan, PlannerPipeline

__all__ = ["PlanRequest", "Planner", "PlannerCancelled", "PlannerError", "PlannerResult", "PlannerTimeout",
           "PlannerUnavailable",
           "JobPlan", "PlannerPipeline", "build_planner"]


def _model_tags(config) -> list[str]:
    """The model tags registered for the auto route, in order."""
    raw = ""
    if config is not None and hasattr(config, "get"):
        raw = str(config.get("project.model") or "")
    return [tag.strip() for tag in raw.split(",") if tag.strip()]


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
    if name == "auto":
        from ..auto import AutoPlanner
        local = config.get("network.local_model", {}) if config is not None and hasattr(config, "get") else {}
        timeout = int(config.get("planner.timeout", 0) or 0) if config is not None and hasattr(config, "get") else 0
        # The model phase of a mixed request has its own limits. A drawing run
        # still has no deadline (planner.timeout stays 0); a request that only
        # needs the model for a few items must not hold the queue for an hour.
        structure_timeout = (int(config.get("planner.structure_timeout", 150) or 0)
                             if config is not None and hasattr(config, "get") else 150)
        structure_budget = (int(config.get("planner.structure_budget", 480) or 0)
                            if config is not None and hasattr(config, "get") else 480)

        def planner_for(tag: str):
            from .ollama import OllamaPlanner
            return OllamaPlanner(host=local.get("host", "127.0.0.1"), port=int(local.get("port", 11434)),
                                 model=tag, timeout=timeout)

        return AutoPlanner(models=_model_tags(config), model="", planner_for=planner_for,
                           structure_timeout=structure_timeout, structure_budget=structure_budget)
    if name in ("openai_compatible", "openai-compatible", "local_http"):
        from .openai_compat import OpenAICompatiblePlanner
        return OpenAICompatiblePlanner()
    raise PlannerError(f"unknown planner {name!r}; choose rule_based, ollama or openai_compatible")
