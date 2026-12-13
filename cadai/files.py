"""The folder explorer: approved folders only, nested, and a move that stays inside.

The tree the page shows is the folders the engineer already approved for intake,
never the whole disk. Every path is resolved and then checked against its root,
so a `..` or a symlink cannot walk out of it, and a move is a rename inside one
root (a cross-root move is a copy, and it is refused here rather than half done).
"""
from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

MAX_ENTRIES = 2000
MAX_DEPTH = 8


class FileError(RuntimeError):
    """A path outside the approved roots, or an operation that is not allowed."""


def roots(config: Any) -> list[dict]:
    out = []
    for raw in (config.get("intake.roots") or []) if hasattr(config, "get") else []:
        if isinstance(raw, str):
            out.append({"label": Path(raw).name or raw, "path": str(Path(raw).expanduser())})
        elif isinstance(raw, dict) and raw.get("path"):
            out.append({"label": str(raw.get("label") or Path(str(raw["path"])).name),
                        "path": str(Path(str(raw["path"])).expanduser())})
    return out


def _root(config: Any, label: str) -> Path:
    for row in roots(config):
        if row["label"] == label:
            path = Path(row["path"]).resolve()
            if not path.is_dir():
                raise FileError(f"the approved folder {label!r} is not there any more: {path}")
            return path
    raise FileError(f"no approved folder called {label!r}; approve one first "
                    "(`python3 -m cadai.cli approve-root --path <folder> --label <name>`)")


def _inside(root: Path, candidate: Path) -> Path:
    resolved = candidate.resolve()
    if resolved != root and root not in resolved.parents:
        raise FileError("that path is outside the approved folder")
    return resolved


def tree(config: Any, label: str, path: str = "") -> dict:
    """One level of the explorer: folders and files, with their sizes."""
    root = _root(config, label)
    target = _inside(root, root / path) if path else root
    if not target.is_dir():
        raise FileError(f"{path!r} is not a folder")
    entries = []
    count = 0
    for child in sorted(target.iterdir(), key=lambda item: (not item.is_dir(), item.name.lower())):
        if count >= MAX_ENTRIES:
            break
        count += 1
        relative = str(child.relative_to(root))
        if child.is_dir():
            entries.append({"name": child.name, "path": relative, "type": "folder"})
        elif child.is_file():
            entries.append({"name": child.name, "path": relative, "type": "file",
                            "bytes": child.stat().st_size, "suffix": child.suffix.lower()})
    return {"root": label, "path": path, "entries": entries,
            "truncated": count >= MAX_ENTRIES,
            "roots": roots(config)}


def walk(config: Any, label: str, path: str = "", depth: int = 0) -> list[dict]:
    """The whole tree under a path, bounded by depth."""
    root = _root(config, label)
    base = _inside(root, root / path) if path else root
    out: list[dict] = []
    if depth > MAX_DEPTH:
        return out
    for child in sorted(base.iterdir(), key=lambda item: (not item.is_dir(), item.name.lower())):
        relative = str(child.relative_to(root))
        if child.is_dir():
            out.append({"name": child.name, "path": relative, "type": "folder", "children": walk(config, label, relative, depth + 1)})
        elif child.is_file():
            out.append({"name": child.name, "path": relative, "type": "file", "bytes": child.stat().st_size})
    return out


def move(config: Any, label: str, source: str, target_dir: str) -> dict:
    """Move a file or folder into another folder of the same approved root."""
    root = _root(config, label)
    src = _inside(root, root / source)
    destination = _inside(root, root / target_dir) if target_dir else root
    if not src.exists():
        raise FileError(f"{source!r} does not exist")
    if not destination.is_dir():
        raise FileError(f"{target_dir!r} is not a folder")
    if src.is_dir() and (src == destination or destination in src.parents):
        raise FileError("a folder cannot be moved inside itself")
    final = destination / src.name
    if final.exists():
        raise FileError(f"{final.name!r} already exists in that folder; nothing was overwritten")
    shutil.move(str(src), str(final))
    return {"moved": True, "from": source, "to": str(final.relative_to(root))}
