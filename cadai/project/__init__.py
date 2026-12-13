"""Complex projects: many sections, each planned and validated on its own.

    brief -> sections -> planners -> composition -> one drawing + a report

A project is one job folder. ``project.json`` says what every section was, which
planner drew it, what it was based on, and what was left undrawn. See
``docs/project-orchestration.md``.
"""
from __future__ import annotations

from .compose import Composed, Panel, compose
from .orchestrator import ProjectOrchestrator
from .runner import ProjectRunner
from .section import SectionResult, instruction_prompt, rules_prompt, translate_ops
from .validate import validate_project

__all__ = ["Composed", "Panel", "compose", "ProjectOrchestrator", "ProjectRunner", "SectionResult",
           "instruction_prompt", "rules_prompt", "translate_ops", "validate_project"]
