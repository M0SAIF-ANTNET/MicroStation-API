"""The company's old drawings: one read-only location, bounded and labelled.

The local index this tool builds for itself is one thing; the company's history
is another. This module points at exactly one company location - a folder or a
mounted internal share - and reads it without ever writing to it:

* the location is a local setting (``retrieval.company.path``), not a credential;
* it must sit inside an approved intake root, or it is refused;
* every refresh is bounded by file count, per-file size, total bytes and depth;
* files are read in place and never modified, moved or deleted;
* only text-ish formats are read. PDF, DOCX, DWG and images are counted and
  named as "seen, not read" instead of guessed at;
* the built-in demo and test stores stay separate: this module never indexes
  ``demo/`` and never points at ``data/projects.sqlite3``.

If the location is unreachable the status says so, and search returns the local
index with a clear note instead of pretending the company history is empty.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import REPO_ROOT
from .intake.policy import SKIP_DIRS, UNREADABLE_SUFFIXES, ApprovedRoots, IntakeError
from .retrieval.store import ProjectRecord

DEFAULT_LIMITS = {"max_files": 200, "max_file_bytes": 1_048_576, "max_total_bytes": 8_388_608, "max_depth": 4}
NOTE_SUFFIXES = (".md", ".markdown", ".txt", ".rst")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


class CompanyArchive:
    def __init__(self, config: Any, store: Any = None, *, log: Any = None) -> None:
        self.config = config
        self.store = store
        self.log = log
        state_path = config.get("paths.archive_state") if hasattr(config, "get") else ""
        self.state_path = Path(state_path) if state_path else REPO_ROOT / "data" / "company-archive.json"

    # -- settings ------------------------------------------------------
    def settings(self) -> dict:
        raw = self.config.get("retrieval.company") if hasattr(self.config, "get") else {}
        raw = dict(raw or {}) if isinstance(raw, dict) else {}
        limits = {**DEFAULT_LIMITS, **{key: int(raw.get(key) or 0) for key in DEFAULT_LIMITS if raw.get(key)}}
        # A path set from the page is kept in the archive state file, so the
        # engineer does not have to edit JSON by hand; the config still wins
        # when it names one.
        saved = str(self._state().get("path") or "") if hasattr(self, "state_path") else ""
        return {"label": str(raw.get("label") or "company archive"),
                "path": str(raw.get("path") or saved or ""),
                "limits": limits}

    def _state(self) -> dict:
        if not self.state_path.is_file():
            return {}
        try:
            return json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}

    def _save_state(self, state: dict) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.state_path.with_suffix(".json.tmp")
        temp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temp.replace(self.state_path)

    # -- status --------------------------------------------------------
    def status(self) -> dict:
        settings = self.settings()
        state = self._state()
        path_text = settings["path"]
        out: dict[str, Any] = {"label": settings["label"], "path": path_text, "configured": bool(path_text),
                               "source": "read-only folder (local or mounted share)",
                               "indexed_at": state.get("indexed_at") or "",
                               "files_indexed": int(state.get("files_indexed") or 0),
                               "formats": state.get("formats") or {},
                               "unreadable": state.get("unreadable") or {},
                               "limits": settings["limits"],
                               "fresh": False, "reachable": False, "approved": False,
                               "state": "not_configured", "reason": ""}
        if not path_text:
            out["reason"] = ("no company history location is set. Add retrieval.company.path in "
                             "config/cadai.config.json (a folder or mounted share inside an approved root).")
            return out
        target = Path(path_text).expanduser()
        try:
            resolved = target.resolve(strict=True)
        except OSError:
            out.update(state="unreachable", reason=f"{path_text} is not reachable from this machine")
            return out
        out["reachable"] = resolved.is_dir()
        if not out["reachable"]:
            out.update(state="unreachable", reason=f"{path_text} is not a folder")
            return out
        out["approved"] = self._approved(resolved)
        if not out["approved"]:
            out.update(state="refused",
                       reason=("this folder is not inside an approved intake root, so it is not read. "
                               "Approve it with `cadai approve-root --path <folder> --label company-history`."))
            return out
        out["state"] = "ready"
        out["fresh"] = bool(out["indexed_at"])
        if not out["fresh"]:
            out["reason"] = "the location is ready and has never been indexed; press refresh"
        return out

    def _approved(self, target: Path) -> bool:
        try:
            roots = ApprovedRoots.from_config(self.config)
        except IntakeError:
            return False
        for root in roots.roots:
            try:
                base = Path(root.path).resolve()
            except OSError:
                continue
            if target == base or base in target.parents:
                return True
        return False

    # -- indexing ------------------------------------------------------
    def refresh(self) -> dict:
        status = self.status()
        if status["state"] != "ready":
            return {"status": status, "indexed": 0, "note": status["reason"]}
        if self.store is None:
            return {"status": status, "indexed": 0, "note": "no local index is available to write into"}
        target = Path(status["path"]).expanduser().resolve()
        limits = status["limits"]
        counts = {"files_seen": 0, "files_read": 0, "files_skipped": 0, "bytes": 0}
        formats: dict[str, int] = {}
        unreadable: dict[str, int] = {}
        errors: list[str] = []
        indexed = 0
        for path in self._walk(target, int(limits["max_depth"])):
            if counts["files_seen"] >= int(limits["max_files"]):
                errors.append(f"stopped at the {limits['max_files']} file limit")
                break
            counts["files_seen"] += 1
            suffix = path.suffix.lower()
            if suffix in UNREADABLE_SUFFIXES:
                unreadable[suffix] = unreadable.get(suffix, 0) + 1
                continue
            if suffix not in (".json",) + NOTE_SUFFIXES:
                counts["files_skipped"] += 1
                continue
            try:
                size = path.stat().st_size
            except OSError:
                counts["files_skipped"] += 1
                continue
            if size > int(limits["max_file_bytes"]):
                errors.append(f"{path.name}: over the per-file limit")
                counts["files_skipped"] += 1
                continue
            if counts["bytes"] + size > int(limits["max_total_bytes"]):
                errors.append(f"stopped at the {limits['max_total_bytes']} byte total limit")
                break
            try:
                raw = path.read_bytes()
            except OSError as exc:
                errors.append(f"{path.name}: {exc}")
                continue
            counts["bytes"] += len(raw)
            counts["files_read"] += 1
            formats[suffix] = formats.get(suffix, 0) + 1
            record = self._record(path, raw)
            if record is None:
                counts["files_skipped"] += 1
                continue
            try:
                self.store.index(record)
                indexed += 1
            except Exception as exc:  # indexing one file must not abort the refresh
                errors.append(f"{path.name}: {exc}")
        state = {"path": str(target), "label": status["label"], "indexed_at": _now(), "files_indexed": indexed,
                 "formats": formats, "unreadable": unreadable, "limits": limits, "errors": errors[:20]}
        self._save_state(state)
        if self.log is not None:
            self.log.event("retrieval", "company history refreshed", path=str(target), indexed=indexed,
                           seen=counts["files_seen"], errors=len(errors))
        return {"status": self.status(), "indexed": indexed, "scan": counts, "errors": errors[:10]}

    def _walk(self, root: Path, depth: int):
        stack = [(root, 0)]
        while stack:
            folder, level = stack.pop()
            try:
                children = sorted(folder.iterdir())
            except OSError:
                continue
            for child in children:
                if child.name.startswith(".") or child.name in SKIP_DIRS:
                    continue
                if child.is_symlink():
                    continue
                if child.is_dir():
                    if level + 1 <= depth:
                        stack.append((child, level + 1))
                    continue
                yield child

    def _record(self, path: Path, raw: bytes) -> ProjectRecord | None:
        suffix = path.suffix.lower()
        if suffix == ".json":
            try:
                data = json.loads(raw.decode("utf-8", "replace"))
            except json.JSONDecodeError:
                return None
            if not isinstance(data, dict):
                return None
            if "sections" in data and isinstance(data["sections"], list):
                title = str(data.get("title") or path.parent.name)
                prompt = " ".join([title] + [str(item.get("title") or "") for item in data["sections"][:12]])
                return ProjectRecord(id=f"company:{path.parent.name}", title=title, prompt=prompt,
                                     spec=dict(data.get("spec") or {}), tags=["company", "project"],
                                     created_at=str(data.get("created_at") or ""), source="company",
                                     outcome=str(data.get("state") or "unknown"))
            if data.get("id") and data.get("title"):
                record = ProjectRecord.from_dict({**data, "id": f"company:{data['id']}", "source": "company"})
                return record
            return None
        text = raw.decode("utf-8", "replace")
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        if not lines:
            return None
        title = lines[0][:80]
        return ProjectRecord(id=f"company:{path.parent.name}/{path.name}", title=title, prompt=text[:1200],
                             spec={}, tags=["company", "note", suffix.lstrip(".")], created_at="",
                             source="company", outcome="note")

    # -- search --------------------------------------------------------
    def search(self, query: str, limit: int = 5) -> dict:
        status = self.status()
        if self.store is None:
            return {"query": query, "company": [], "local": [], "status": status,
                    "note": "no local index is available"}
        rows = self.store.search(query, limit=max(1, min(int(limit), 20)) * 3)
        company = [row for row in rows if str(row.get("source")) == "company"][:limit]
        local = [row for row in rows if str(row.get("source")) != "company"][:limit]
        note = ""
        if status["state"] != "ready":
            note = status["reason"]
        elif not status["indexed_at"]:
            note = "the company location has never been indexed; press refresh"
        return {"query": query, "company": company, "local": local, "status": status, "note": note}
