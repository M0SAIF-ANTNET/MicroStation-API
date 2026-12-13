"""The bundled synthetic projects: a fixed set, each with an expected outcome.

These folders ship with the tool so an engineer can see what it does without
touching a company file. They are read-only, small, and every one is synthetic
or public by construction. A manifest (``expected.json``) records what a run
should produce, and the test suite runs every folder and compares.

The picker only ever reads ``demo/projects/<name>``. There is no path field in
this module: a name is a name.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

from .config import REPO_ROOT
from .intake import run_intake
from .intake.brief import ProjectBrief
from .project import ProjectRunner

ROOT = REPO_ROOT / "demo" / "projects"
NAME_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,40}\Z")


class DemoError(ValueError):
    """A bundled project could not be found or read."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def load(name: str) -> dict:
    if not NAME_RE.match(str(name or "")):
        raise DemoError("bad demo project name")
    folder = ROOT / name
    manifest_path = folder / "expected.json"
    if not manifest_path.is_file():
        raise DemoError(f"no bundled project named {name!r}")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise DemoError(f"{name}: expected.json is not valid JSON ({exc.msg})") from exc
    if not isinstance(manifest, dict):
        raise DemoError(f"{name}: expected.json must be an object")
    manifest.setdefault("name", name)
    manifest["folder"] = str(folder)
    manifest["files"] = sorted(path.name for path in folder.iterdir() if path.is_file())
    return manifest


def listing() -> list[dict]:
    if not ROOT.is_dir():
        return []
    out: list[dict] = []
    for folder in sorted(path for path in ROOT.iterdir() if path.is_dir()):
        try:
            manifest = load(folder.name)
        except DemoError:
            continue
        out.append({"name": manifest["name"], "title": manifest.get("title") or folder.name,
                    "description": manifest.get("description") or "",
                    "content": manifest.get("content") or "public",
                    "validates": manifest.get("validates") or "",
                    "files": manifest["files"],
                    "expectations": [{"backend": run.get("backend", "svg"), "state": run.get("state", ""),
                                      "note": run.get("note", "")} for run in manifest.get("runs") or []]})
    return out


def run(name: str, config: Any, *, backend: str = "svg", planners: Sequence[str] | None = None,
        model: str = "", dry_run: bool = False, log: Any = None, references: Any = None,
        async_run: bool = False, pool: Any = None, session: Any = None) -> dict:
    manifest = load(name)
    folder = Path(manifest["folder"])
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    out_dir = Path(config.get("paths.jobs")) / f"demo-{name}-{stamp}"
    content = str(manifest.get("content") or "public")
    if content not in ("public", "synthetic", "company"):
        raise DemoError(f"{name}: content must be public, synthetic or company")
    intake = run_intake([{"label": f"demo-{name}", "path": str(folder), "content": content}],
                        limits={"max_files": 40, "max_file_bytes": 262_144, "max_total_bytes": 1_048_576, "max_depth": 2},
                        out_dir=out_dir, title=str(manifest.get("title") or name))
    brief = ProjectBrief.load(out_dir / "brief.json")
    runner = ProjectRunner(config, log=log, references=references, pool=pool, session=session)
    status = runner.submit(brief, title=str(manifest.get("title") or name),
                           units=str(manifest.get("units") or "") or None,
                           backend=backend or "svg", planner_names=list(planners or ["rule_based"]),
                           model=model, dry_run=dry_run, async_run=async_run)
    job_dir = Path(config.get("paths.jobs")) / status["job_id"]
    try:
        (job_dir / "roots.json").write_text(json.dumps(
            {"label": f"demo-{name}", "content": content, "origin": "bundled demo", "folder": str(folder)},
            ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except OSError:
        pass
    status["demo"] = {"name": name, "title": manifest.get("title"), "content": content,
                      "intake": str(out_dir), "files_read": len(intake["sources"]),
                      "description": manifest.get("description") or ""}
    return status


def compare(manifest: dict, status: dict, *, backend: str) -> dict:
    """Check one run against the manifest's expectation for that backend."""
    expected = next((run for run in manifest.get("runs") or [] if run.get("backend", "svg") == backend), None)
    if expected is None:
        return {"ok": False, "problems": [f"{manifest['name']}: no expectation for backend {backend}"]}
    problems: list[str] = []
    if expected.get("state") and status.get("state") != expected["state"]:
        problems.append(f"state {status.get('state')!r} != expected {expected['state']!r}")
    sections = {item.get("id"): item for item in status.get("sections") or []}
    for section_id, wanted in (expected.get("sections") or {}).items():
        found = sections.get(section_id)
        if found is None:
            problems.append(f"section {section_id} missing")
            continue
        if wanted and found.get("status") != wanted:
            problems.append(f"section {section_id} is {found.get('status')!r}, expected {wanted!r}")
    for section_id, wanted in (expected.get("routing") or {}).items():
        found = sections.get(section_id) or {}
        reason = (found.get("routing") or {}).get("reason")
        if reason != wanted:
            problems.append(f"section {section_id} routing {reason!r}, expected {wanted!r}")
    for section_id, wanted in (expected.get("actions") or {}).items():
        found = sections.get(section_id) or {}
        action = (found.get("routing") or {}).get("action")
        if action != wanted:
            problems.append(f"section {section_id} action {action!r}, expected {wanted!r}")
    return {"ok": not problems, "problems": problems, "expected": expected}
