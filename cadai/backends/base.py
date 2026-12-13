"""Backend contract: anything that can turn primitives into a drawing file.

A new CAD program is a new module here plus one line in the registry. The rest
of the pipeline (planner, rules, geometry, logs) never changes.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

# Arcs are a first-class primitive since 0.4.0. A backend that cannot
# draw one must say so by leaving "arc" out of its capabilities: the
# pipeline then refuses the job instead of dropping the curve.
ALL_KINDS = frozenset({"line", "circle", "arc", "polyline", "text"})


class BackendError(RuntimeError):
    """A backend could not produce a drawing. The message is shown to engineers."""


class CapabilityError(BackendError):
    """The plan needs a primitive this backend cannot draw.

    This is an engine limit, not a planning limit. The section is reported
    unsupported with this reason and is never offered to an online provider to
    work around: a different model cannot make V8i draw an arc.
    """


@dataclass
class Artifact:
    path: Path
    kind: str
    mime: str = "application/octet-stream"
    details: dict = field(default_factory=dict)


@dataclass
class RenderContext:
    job_dir: Path
    job_id: str
    spec: Any
    primitives: list[dict]
    log: Any = None

    def event(self, stage: str, message: str, **fields: Any) -> None:
        if self.log is not None:
            self.log.event(stage, message, job_id=self.job_id, **fields)


class Backend(Protocol):
    name: str
    capabilities: frozenset[str]
    requires: dict

    def render(self, context: RenderContext) -> Artifact:  # pragma: no cover - protocol
        ...
