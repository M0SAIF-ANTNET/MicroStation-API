"""Append-only job and application logs.

Every stage of every job writes one JSON line to ``logs/jobs.jsonl`` and one
human line to ``logs/app.log``; per-job copies land in the job directory so an
engineer can read a single job without grepping the global files.
"""
from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

DEFAULT_MAX_BYTES = 8 * 1024 * 1024
LEVELS = ("debug", "info", "warning", "error")


class RunLog:
    """Thread-safe, append-only logger for jobs and application events."""

    def __init__(
        self,
        root: str | Path,
        *,
        jobs_root: str | Path | None = None,
        max_bytes: int = DEFAULT_MAX_BYTES,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.events_path = self.root / "jobs.jsonl"
        self.text_path = self.root / "app.log"
        self.max_bytes = int(max_bytes)
        self.jobs_root = Path(jobs_root) if jobs_root else None
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._lock = threading.Lock()

    # -- paths ---------------------------------------------------------
    def set_jobs_root(self, jobs_root: str | Path) -> None:
        self.jobs_root = Path(jobs_root)

    def job_dir(self, job_id: str) -> Path | None:
        if not self.jobs_root or not job_id:
            return None
        candidate = self.jobs_root / job_id
        if candidate.is_dir() and candidate.name == job_id:
            return candidate
        return None

    # -- writing -------------------------------------------------------
    def _rotate(self, path: Path) -> None:
        try:
            if path.exists() and path.stat().st_size > self.max_bytes:
                os.replace(path, path.with_name(path.name + ".1"))
        except OSError:  # a log rotation problem must never break a job
            pass

    def event(self, stage: str, message: str, *, job_id: str | None = None, level: str = "info", **fields: Any) -> dict:
        if level not in LEVELS:
            level = "info"
        stamp = self._clock()
        record: dict[str, Any] = {
            "ts": stamp.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "level": level,
            "stage": stage,
            "message": message,
        }
        if job_id:
            record["job"] = job_id
        if fields:
            record["data"] = fields
        line = json.dumps(record, ensure_ascii=False, sort_keys=True)
        human = "{ts} {level:<7} {stage:<14} {job:<24} {message}".format(
            ts=record["ts"], level=level.upper(), stage=stage, job=job_id or "-", message=message
        )
        with self._lock:
            self._rotate(self.events_path)
            self._rotate(self.text_path)
            with self.events_path.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
            with self.text_path.open("a", encoding="utf-8") as fh:
                fh.write(human + "\n")
            job_dir = self.job_dir(job_id) if job_id else None
            if job_dir is not None:
                with (job_dir / "events.jsonl").open("a", encoding="utf-8") as fh:
                    fh.write(line + "\n")
                with (job_dir / "job.log").open("a", encoding="utf-8") as fh:
                    fh.write(human + "\n")
        return record

    # -- reading -------------------------------------------------------
    def tail(self, count: int = 50, *, job_id: str | None = None) -> list[dict]:
        path = self.events_path
        if job_id:
            job_dir = self.job_dir(job_id)
            if job_dir is None:
                return []
            path = job_dir / "events.jsonl"
        if not path.exists():
            return []
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[-count:]
        records = []
        for line in lines:
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return records
