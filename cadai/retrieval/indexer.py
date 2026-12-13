"""Turn finished jobs and fixture files into searchable project records."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .store import ProjectRecord, ProjectStore


def record_from_job(job_dir: str | Path) -> ProjectRecord | None:
    job = Path(job_dir)
    request_path = job / "request.json"
    spec_path = job / "spec.json"
    if not request_path.exists() or not spec_path.exists():
        return None
    try:
        request = json.loads(request_path.read_text(encoding="utf-8"))
        spec = json.loads(spec_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None
    status: dict[str, Any] = {}
    status_path = job / "status.json"
    if status_path.exists():
        try:
            status = json.loads(status_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            status = {}
    prompt = str(request.get("prompt") or request.get("title") or "")
    title = str(request.get("title") or (prompt[:60] if prompt else job.name))
    return ProjectRecord(
        id=job.name,
        title=title,
        prompt=prompt,
        spec=spec,
        tags=[str(status.get("backend") or ""), str(spec.get("units") or "")],
        created_at=str(status.get("created_at") or ""),
        source="job",
        outcome=str(status.get("state") or "unknown"),
    )


def index_job(job_dir: str | Path, store: ProjectStore) -> ProjectRecord | None:
    record = record_from_job(job_dir)
    if record is None:
        return None
    store.index(record)
    return record


def index_jobs(jobs_root: str | Path, store: ProjectStore, *, limit: int = 200) -> int:
    root = Path(jobs_root)
    if not root.is_dir():
        return 0
    count = 0
    for job_dir in sorted((path for path in root.iterdir() if path.is_dir()), reverse=True)[:limit]:
        if index_job(job_dir, store) is not None:
            count += 1
    return count


def index_fixtures(fixtures: str | Path, store: ProjectStore) -> int:
    """Load synthetic or curated historical projects from a folder of JSON files."""
    folder = Path(fixtures)
    if not folder.is_dir():
        return 0
    count = 0
    for path in sorted(folder.glob("*.json")):
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue
        record = ProjectRecord.from_dict({**raw, "id": raw.get("id") or path.stem,
                                          "created_at": raw.get("created_at") or datetime.now(timezone.utc).date().isoformat(),
                                          "source": raw.get("source") or "fixture"})
        store.index(record)
        count += 1
    return count
