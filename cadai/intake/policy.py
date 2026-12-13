"""Which folders may be read, and how much of them.

The engineer grants the tool one or more *approved roots*. Everything the
intake step can read lives under one of them, and nothing else on the machine
is reachable through it:

* a path is resolved first (``..`` and symlinks followed) and then checked
  against the roots, so a link cannot walk out of an approved folder;
* symlinked files and folders are skipped instead of followed;
* hidden folders, VCS folders and build output are skipped;
* every run has a file-count, per-file-size and total-byte budget, and a depth
  limit, so a stray ``node_modules`` cannot turn a request into a long scan.

An approved root is read-only. Nothing in this package writes to a root, opens
a file for writing, or executes anything it reads.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping

DEFAULT_LIMITS: dict[str, int] = {
    "max_files": 400,
    "max_file_bytes": 1_048_576,
    "max_total_bytes": 8_388_608,
    "max_depth": 6,
}

# Formats the intake step can turn into text, with no external dependency.
TEXT_SUFFIXES = frozenset({
    ".txt", ".md", ".markdown", ".rst", ".json", ".csv", ".tsv", ".yaml", ".yml",
    ".toml", ".ini", ".cfg", ".conf", ".dxf", ".svg", ".xml", ".html", ".htm", ".log",
})

# Formats that are listed honestly as "seen, not read" rather than guessed at.
UNREADABLE_SUFFIXES = {
    ".pdf": "PDF text extraction is not implemented offline; the file is listed, not read.",
    ".doc": "legacy Word files need an external converter; not read.",
    ".docx": "Word files need an external converter; not read.",
    ".xls": "spreadsheets need an external converter; not read.",
    ".xlsx": "spreadsheets need an external converter; not read.",
    ".dgn": "MicroStation DGN is a binary CAD format; only drawings this tool wrote are read back.",
    ".dwg": "DWG is a binary CAD format; not read.",
    ".png": "images are not read offline; not used as drawing input.",
    ".jpg": "images are not read offline; not used as drawing input.",
    ".jpeg": "images are not read offline; not used as drawing input.",
    ".zip": "archives are not expanded; unzip it into an approved root first.",
}

# One reserved name: a bundled demo's expectation file is metadata, not input.
SKIP_FILES = frozenset({"expected.json"})

SKIP_DIRS = frozenset({
    ".git", ".hg", ".svn", "node_modules", "__pycache__", ".venv", "venv", "env",
    "dist", "build", ".idea", ".vscode", ".mypy_cache", ".pytest_cache", ".cache",
})

MAX_TEXT_CHARS = 200_000


class IntakeError(ValueError):
    """Raised when a read is refused. The message is shown to the engineer."""


@dataclass(frozen=True)
class Root:
    label: str
    path: Path
    content: str = "company"

    def to_dict(self) -> dict:
        return {"label": self.label, "path": str(self.path), "content": self.content}


@dataclass(frozen=True)
class FileEntry:
    root_label: str
    rel: str
    path: Path
    bytes: int
    suffix: str
    supported: bool
    note: str = ""

    def to_dict(self) -> dict:
        return {"root": self.root_label, "path": self.rel, "bytes": self.bytes, "suffix": self.suffix,
                "supported": self.supported, "note": self.note}


@dataclass
class ScanResult:
    files: list[FileEntry] = field(default_factory=list)
    skipped: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {"files": [entry.to_dict() for entry in self.files], "skipped": dict(self.skipped)}


def _label(text: str, fallback: str) -> str:
    cleaned = "".join(ch for ch in str(text or "") if ch.isalnum() or ch in "-_ ").strip()
    return (cleaned or fallback)[:40]


def _is_filesystem_root(path: Path) -> bool:
    return path.parent == path


def _limits(limits: Mapping[str, Any] | None) -> dict[str, int]:
    active = dict(DEFAULT_LIMITS)
    for key, value in (limits or {}).items():
        if key not in DEFAULT_LIMITS:
            raise IntakeError(f"unknown intake limit {key!r}; known: {', '.join(sorted(DEFAULT_LIMITS))}")
        try:
            number = int(value)
        except (TypeError, ValueError) as exc:
            raise IntakeError(f"intake limit {key} must be a whole number") from exc
        if number <= 0:
            raise IntakeError(f"intake limit {key} must be positive")
        active[key] = number
    return active


class ApprovedRoots:
    """The only folders this run may read, resolved once at start."""

    def __init__(self, roots: Iterable[Root | str | Mapping[str, Any]]) -> None:
        resolved: list[Root] = []
        for index, raw in enumerate(roots):
            content = "company"
            if isinstance(raw, Root):
                label, candidate, content = raw.label, Path(raw.path), raw.content or "company"
            elif isinstance(raw, Mapping):
                label, candidate = str(raw.get("label") or ""), Path(str(raw.get("path") or ""))
                content = str(raw.get("content") or "company").strip().lower()
            else:
                label, candidate = "", Path(str(raw))
            if not str(candidate).strip():
                raise IntakeError("an approved root needs a path")
            candidate = candidate.expanduser()
            if not candidate.is_absolute():
                raise IntakeError(f"approved root {candidate} must be an absolute path")
            try:
                real = candidate.resolve(strict=True)
            except (OSError, RuntimeError) as exc:
                raise IntakeError(f"approved root {candidate} does not exist or cannot be resolved ({exc})") from exc
            if not real.is_dir():
                raise IntakeError(f"approved root {real} is not a folder")
            if _is_filesystem_root(real):
                raise IntakeError(f"refusing to use {real} as an approved root; pick the project folder instead")
            resolved.append(Root(label=_label(label, f"root{index + 1}"), path=real, content=content))
        if not resolved:
            raise IntakeError("no approved root was given; intake reads nothing without one")
        self.roots: tuple[Root, ...] = tuple(resolved)

    @staticmethod
    def from_config(config: Any) -> "ApprovedRoots":
        raw = config.get("intake.roots") if hasattr(config, "get") else None
        if not raw:
            raise IntakeError("no intake.roots are configured; add the folders the engineer approved")
        return ApprovedRoots(raw)

    def labels(self) -> list[str]:
        return [root.label for root in self.roots]

    def to_dict(self) -> list[dict]:
        return [root.to_dict() for root in self.roots]

    def locate(self, path: str | Path) -> tuple[Root, Path]:
        """Resolve *path* and prove it is inside an approved root."""
        candidate = Path(path).expanduser()
        try:
            real = candidate.resolve(strict=True)
        except (OSError, RuntimeError) as exc:
            raise IntakeError(f"{candidate} cannot be resolved ({exc})") from exc
        for root in self.roots:
            if real == root.path or root.path in real.parents:
                return root, real
        raise IntakeError(
            f"{candidate} is outside the approved roots ({', '.join(str(root.path) for root in self.roots)}); "
            "add the folder to intake.roots first"
        )

    def relative(self, path: Path) -> str:
        for root in self.roots:
            if path == root.path or root.path in path.parents:
                return path.relative_to(root.path).as_posix() or "."
        return path.name


def scan(roots: ApprovedRoots, *, limits: Mapping[str, Any] | None = None) -> ScanResult:
    """List the readable files under the approved roots, within the budget."""
    active = _limits(limits)
    result = ScanResult()
    skipped = {"symlink": 0, "denied": 0, "unreadable_format": 0, "over_file_budget": 0,
               "over_byte_budget": 0, "too_deep": 0}
    total_bytes = 0
    for root in roots.roots:
        stack: list[tuple[Path, int]] = [(root.path, 0)]
        while stack:
            directory, depth = stack.pop()
            if depth > active["max_depth"]:
                skipped["too_deep"] += 1
                continue
            try:
                entries = sorted(os.scandir(directory), key=lambda entry: entry.name)
            except OSError:
                continue
            for entry in entries:
                if entry.is_symlink():
                    skipped["symlink"] += 1
                    continue
                if entry.name.startswith(".") or entry.name in SKIP_DIRS or entry.name in SKIP_FILES:
                    skipped["denied"] += 1
                    continue
                if entry.is_dir(follow_symlinks=False):
                    stack.append((Path(entry.path), depth + 1))
                    continue
                if not entry.is_file(follow_symlinks=False):
                    continue
                try:
                    size = int(entry.stat(follow_symlinks=False).st_size)
                except OSError:
                    continue
                if len(result.files) >= active["max_files"]:
                    skipped["over_file_budget"] += 1
                    continue
                if total_bytes + size > active["max_total_bytes"]:
                    skipped["over_byte_budget"] += 1
                    continue
                suffix = Path(entry.name).suffix.lower()
                supported = suffix in TEXT_SUFFIXES
                note = "" if supported else UNREADABLE_SUFFIXES.get(suffix, "unsupported file type; listed, not read.")
                if not supported:
                    skipped["unreadable_format"] += 1
                path = Path(entry.path)
                result.files.append(FileEntry(root_label=root.label, rel=roots.relative(path), path=path,
                                              bytes=size, suffix=suffix, supported=supported, note=note))
                total_bytes += size
    result.skipped = skipped
    return result
