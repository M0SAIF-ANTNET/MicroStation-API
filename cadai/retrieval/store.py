"""Storage adapters for historical projects.

A store is the seam between the pipeline and the company's old work:

* ``sqlite:///path`` - the default local index (fast, single file, no server).
* ``dir:///path``    - one JSON file per project; safe on a Windows/SMB share
                       several engineers read at once.
* ``memory://``      - tests and throwaway demos.

Remote adapters (http, s3, cloud APIs) are refused by design: this pipeline is
offline only. To hook up a company DMS, implement :class:`ProjectStore` in your
own module and register it in :func:`open_store`.
"""
from __future__ import annotations

import json
import re
import sqlite3
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping, Protocol

from ..netguard import OfflineViolation

TOKEN_RE = re.compile(r"[\w\u0600-\u06FF]+", re.UNICODE)
STOPWORDS = {
    "the", "a", "an", "of", "and", "or", "to", "in", "at", "for", "with", "on", "is", "are",
    "ارسم", "من", "الى", "إلى", "في", "على", "و", "مع", "ده", "دي", "عايز", "ممكن",
}


def tokens(text: str) -> list[str]:
    return [tok.lower() for tok in TOKEN_RE.findall(text or "") if tok.lower() not in STOPWORDS and len(tok) > 1]


@dataclass
class ProjectRecord:
    id: str
    title: str
    prompt: str = ""
    spec: Mapping[str, Any] = field(default_factory=dict)
    tags: list[str] = field(default_factory=list)
    created_at: str = ""
    source: str = "job"
    outcome: str = "succeeded"

    def to_dict(self) -> dict:
        return {"id": self.id, "title": self.title, "prompt": self.prompt, "spec": dict(self.spec),
                "tags": list(self.tags), "created_at": self.created_at, "source": self.source, "outcome": self.outcome}

    @staticmethod
    def from_dict(raw: Mapping[str, Any]) -> "ProjectRecord":
        return ProjectRecord(
            id=str(raw["id"]),
            title=str(raw.get("title") or raw["id"]),
            prompt=str(raw.get("prompt") or ""),
            spec=dict(raw.get("spec") or {}),
            tags=[str(tag) for tag in raw.get("tags") or []],
            created_at=str(raw.get("created_at") or ""),
            source=str(raw.get("source") or "job"),
            outcome=str(raw.get("outcome") or "succeeded"),
        )

    def document(self) -> str:
        return " ".join([self.title, self.prompt, " ".join(self.tags)]).strip()


class ProjectStore(Protocol):
    def index(self, record: ProjectRecord) -> None: ...
    def search(self, query: str, *, limit: int = 3) -> list[dict]: ...
    def get(self, project_id: str) -> dict | None: ...
    def stats(self) -> dict: ...


class LocalProjectStore:
    """SQLite + FTS5 index of approved drawings."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(str(self.path), check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._fts = True
        self._create()

    def _create(self) -> None:
        with self._lock, self._db:
            self._db.execute(
                "CREATE TABLE IF NOT EXISTS projects (id TEXT PRIMARY KEY, title TEXT, prompt TEXT, spec_json TEXT,"
                " tags TEXT, created_at TEXT, source TEXT, outcome TEXT)"
            )
            try:
                self._db.execute(
                    "CREATE VIRTUAL TABLE IF NOT EXISTS project_fts USING fts5(id UNINDEXED, title, prompt, tags, tokenize='unicode61')"
                )
            except sqlite3.OperationalError:
                self._fts = False  # fall back to LIKE scanning on stripped-down builds

    # -- writing -------------------------------------------------------
    def index(self, record: ProjectRecord) -> None:
        payload = json.dumps(record.spec, ensure_ascii=False)
        with self._lock, self._db:
            self._db.execute(
                "INSERT INTO projects (id, title, prompt, spec_json, tags, created_at, source, outcome)"
                " VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET title=excluded.title, prompt=excluded.prompt,"
                " spec_json=excluded.spec_json, tags=excluded.tags, created_at=excluded.created_at,"
                " source=excluded.source, outcome=excluded.outcome",
                (record.id, record.title, record.prompt, payload, " ".join(record.tags), record.created_at, record.source, record.outcome),
            )
            if self._fts:
                self._db.execute("DELETE FROM project_fts WHERE id = ?", (record.id,))
                self._db.execute(
                    "INSERT INTO project_fts (id, title, prompt, tags) VALUES (?,?,?,?)",
                    (record.id, record.title, record.prompt, " ".join(record.tags)),
                )

    # -- reading -------------------------------------------------------
    def _match_expression(self, query: str) -> str:
        words = tokens(query)
        if not words:
            return ""
        return " OR ".join(f'"{word}"' for word in words[:16])

    def search(self, query: str, *, limit: int = 3) -> list[dict]:
        limit = max(1, min(int(limit), 20))
        expression = self._match_expression(query)
        rows: Iterable[sqlite3.Row] = ()
        if self._fts and expression:
            try:
                rows = self._db.execute(
                    "SELECT p.*, bm25(project_fts) AS score FROM project_fts f JOIN projects p ON p.id = f.id"
                    " WHERE project_fts MATCH ? ORDER BY score LIMIT ?",
                    (expression, limit),
                ).fetchall()
            except sqlite3.OperationalError:
                rows = ()
        if not rows:
            words = tokens(query)[:6]
            if not words:
                return []
            clause = " OR ".join("title LIKE ? OR prompt LIKE ? OR tags LIKE ?" for _ in words)
            params: list[Any] = []
            for word in words:
                params += [f"%{word}%"] * 3
            rows = self._db.execute(f"SELECT * FROM projects WHERE {clause} LIMIT ?", (*params, limit)).fetchall()
        return [self._row_to_result(row) for row in rows]

    def _row_to_result(self, row: sqlite3.Row) -> dict:
        try:
            spec = json.loads(row["spec_json"] or "{}")
        except json.JSONDecodeError:
            spec = {}
        return {"id": row["id"], "title": row["title"], "prompt": row["prompt"], "spec": spec,
                "tags": (row["tags"] or "").split(), "created_at": row["created_at"], "outcome": row["outcome"],
                "source": row["source"]}

    def get(self, project_id: str) -> dict | None:
        row = self._db.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        return self._row_to_result(row) if row else None

    def stats(self) -> dict:
        total = self._db.execute("SELECT COUNT(*) FROM projects").fetchone()[0]
        return {"adapter": "sqlite", "path": str(self.path), "projects": int(total), "fts": self._fts}

    def close(self) -> None:
        with self._lock:
            self._db.close()


class JsonlProjectStore:
    """One JSON file per project, for a shared read-only company folder."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def _file(self, project_id: str) -> Path:
        safe = re.sub(r"[^A-Za-z0-9_.-]", "_", project_id)[:80]
        return self.path / f"{safe}.json"

    def index(self, record: ProjectRecord) -> None:
        with self._lock:
            target = self._file(record.id)
            temp = target.with_suffix(".json.tmp")
            temp.write_text(json.dumps(record.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            temp.replace(target)

    def _all(self) -> list[ProjectRecord]:
        records = []
        for path in sorted(self.path.glob("*.json")):
            try:
                records.append(ProjectRecord.from_dict(json.loads(path.read_text(encoding="utf-8"))))
            except (json.JSONDecodeError, KeyError, OSError):
                continue
        return records

    def search(self, query: str, *, limit: int = 3) -> list[dict]:
        words = set(tokens(query))
        if not words:
            return []
        scored = []
        for record in self._all():
            haystack = set(tokens(record.document()))
            score = len(words & haystack)
            if score:
                scored.append((score, record))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [record.to_dict() for _, record in scored[: max(1, int(limit))]]

    def get(self, project_id: str) -> dict | None:
        path = self._file(project_id)
        if not path.exists():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return None

    def stats(self) -> dict:
        return {"adapter": "jsonl", "path": str(self.path), "projects": len(self._all())}


class InMemoryProjectStore:
    def __init__(self) -> None:
        self._records: dict[str, ProjectRecord] = {}

    def index(self, record: ProjectRecord) -> None:
        self._records[record.id] = record

    def search(self, query: str, *, limit: int = 3) -> list[dict]:
        words = set(tokens(query))
        scored = [(len(words & set(tokens(record.document()))), record) for record in self._records.values()]
        scored = [pair for pair in scored if pair[0]]
        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [record.to_dict() for _, record in scored[: max(1, int(limit))]]

    def get(self, project_id: str) -> dict | None:
        record = self._records.get(project_id)
        return record.to_dict() if record else None

    def stats(self) -> dict:
        return {"adapter": "memory", "projects": len(self._records)}


REMOTE_SCHEMES = ("http://", "https://", "s3://", "gs://", "ftp://", "smb://")


def open_store(url: str | Path) -> ProjectStore:
    """Open a store from a URL. Remote schemes are refused (offline only)."""
    text = str(url)
    lowered = text.lower()
    if any(lowered.startswith(scheme) for scheme in REMOTE_SCHEMES):
        raise OfflineViolation(
            f"storage {text!r} is remote; this pipeline only reads local or mounted company storage. "
            "Mount the share (e.g. a mapped drive or UNC path) and point the config at the folder."
        )
    if lowered.startswith("memory:"):
        return InMemoryProjectStore()
    if lowered.startswith("sqlite:"):
        path = text.split("sqlite:", 1)[1].lstrip("/") if text.startswith("sqlite:///") else text.split("sqlite:", 1)[1]
        if text.startswith("sqlite:///"):
            path = text[len("sqlite:///"):]
            path = "/" + path if not path.startswith("/") else path
        return LocalProjectStore(path)
    if lowered.startswith("dir:"):
        path = text[len("dir:///"):] if text.startswith("dir:///") else text.split("dir:", 1)[1].lstrip("/")
        path = "/" + path if not path.startswith("/") else path
        return JsonlProjectStore(path)
    suffix = Path(text).suffix.lower()
    if suffix in (".sqlite3", ".sqlite", ".db"):
        return LocalProjectStore(text)
    return JsonlProjectStore(text)
