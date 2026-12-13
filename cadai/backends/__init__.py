"""Backend registry. Add a CAD program here and the rest of the pipeline follows."""
from __future__ import annotations

from typing import Any, Mapping

from .base import ALL_KINDS, Artifact, Backend, BackendError, RenderContext

__all__ = ["ALL_KINDS", "Artifact", "Backend", "BackendError", "RenderContext", "build_backend", "describe_backends"]

BACKEND_NAMES = ("svg", "dxf", "microstation_v8i")
ALIASES = {"v8i": "microstation_v8i", "microstation": "microstation_v8i", "microstation-v8i": "microstation_v8i"}


def build_backend(name: str, config: Any = None) -> Backend:
    key = ALIASES.get((name or "").strip().lower(), (name or "").strip().lower())
    if key == "svg":
        from .svg_backend import SvgBackend
        return SvgBackend()
    if key == "dxf":
        from .dxf_backend import DxfBackend
        return DxfBackend()
    if key == "microstation_v8i":
        from .microstation_v8i import MicroStationV8iBackend
        settings: Mapping[str, Any] = {}
        if config is not None:
            settings = config.get("backend.microstation_v8i", {}) if hasattr(config, "get") else {}
        return MicroStationV8iBackend(
            exe=settings.get("exe", ""),
            mvba=settings.get("mvba", ""),
            seed=config.get("paths.seed", "") if hasattr(config, "get") else "",
            timeout=int(settings.get("timeout", 180)),
        )
    raise BackendError(f"unknown backend {name!r}; choose one of: {', '.join(BACKEND_NAMES)}")


def describe_backends() -> list[dict]:
    return [
        {"name": "svg", "draws": sorted(ALL_KINDS), "needs": "nothing", "output": "preview.svg",
         "note": "always-available preview of exactly what the CAD backend will draw"},
        {"name": "dxf", "draws": sorted(ALL_KINDS), "needs": "nothing", "output": "result.dxf",
         "note": "minimal DXF R12 for AutoCAD-class viewers"},
        {"name": "microstation_v8i", "draws": sorted(ALL_KINDS),
         "needs": "Windows, licensed MicroStation V8i, CadBridge.mvba, blank 2D seed .dgn", "output": "result.dgn",
         "note": "draws in V8i and re-reads the saved file before issuing the DGN"},
    ]
