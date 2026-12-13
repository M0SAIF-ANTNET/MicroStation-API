"""Project intake: read an approved folder and produce a traced brief.

    roots -> scan -> read -> brief

Nothing here writes to a root, executes a file, or follows a symlink out of an
approved folder. See :mod:`cadai.intake.policy` for the limits and
``docs/intake.md`` for what an engineer should expect.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from .brief import MAX_REQUIREMENTS, MAX_SECTIONS, ProjectBrief, Requirement, SectionDraft, build_brief, extract_requirements
from .policy import DEFAULT_LIMITS, ApprovedRoots, FileEntry, IntakeError, Root, ScanResult, scan
from .reader import SourceDocument, read_all, read_document

__all__ = [
    "DEFAULT_LIMITS", "ApprovedRoots", "FileEntry", "IntakeError", "Root", "ScanResult", "scan",
    "SourceDocument", "read_all", "read_document", "ProjectBrief", "Requirement", "SectionDraft",
    "build_brief", "extract_requirements", "MAX_REQUIREMENTS", "MAX_SECTIONS", "run_intake",
]


def run_intake(roots: ApprovedRoots | list, *, limits: Mapping[str, Any] | None = None,
               out_dir: str | Path | None = None, title: str = "", max_sections: int = MAX_SECTIONS) -> dict:
    """Scan, read and brief in one call. Optionally writes ``intake.json`` and ``brief.json``."""
    approved = roots if isinstance(roots, ApprovedRoots) else ApprovedRoots(roots)
    result = scan(approved, limits=limits)
    documents, errors = read_all(approved, result.files, limits=limits)
    brief = build_brief(documents, errors=errors, title=title, max_sections=max_sections)
    # Carry each source's declared content class into the brief, so a demo root
    # that is public by construction is not later mistaken for company content.
    declared = {root.label: (root.content or "company") for root in approved.roots}
    for source in brief.sources:
        source.setdefault("content", declared.get(str(source.get("root") or ""), "company"))
    manifest = {
        "version": 1,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "roots": approved.to_dict(),
        "scan": result.to_dict(),
        "sources": [document.to_dict(include_text=False) for document in documents],
        "errors": errors,
        "brief": brief.to_dict(),
        "limits": dict(DEFAULT_LIMITS, **(limits or {})),
    }
    if out_dir is not None:
        target = Path(out_dir)
        target.mkdir(parents=True, exist_ok=True)
        (target / "intake.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        (target / "brief.json").write_text(json.dumps(brief.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return manifest
