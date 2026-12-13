"""Windows worker: runs jobs from a folder queue, one at a time.

A file queue keeps the worker simple and offline: the API (or an engineer)
drops ``*.request.json`` into the queue folder, the worker claims it by
renaming, draws, and writes ``*.status.json`` next to it.
"""
from __future__ import annotations

import json
import shutil
import time
from pathlib import Path
from typing import Any

from .jobs import JobManager, JobRequest
from .runlog import RunLog


def _claim(path: Path) -> Path:
    claimed = path.with_suffix(".working")
    path.replace(claimed)
    return claimed


def process_once(manager: JobManager, queue: Path) -> list[dict]:
    results: list[dict] = []
    for request_path in sorted(queue.glob("*.request.json")):
        claimed = _claim(request_path)
        stem = claimed.name[: -len(".working")]
        status_path = queue / f"{stem}.status.json"
        try:
            payload: dict[str, Any] = json.loads(claimed.read_text(encoding="utf-8"))
            status = manager.submit(JobRequest.coerce(payload))
        except Exception as exc:  # a bad request file must not stop the worker
            status = {"state": "failed", "error": f"{type(exc).__name__}: {exc}", "job_id": None}
            manager.log.event("worker", f"bad request file {claimed.name}: {exc}", level="error")
        status_path.write_text(json.dumps(status, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        archive = queue / ("done" if status.get("state") in ("succeeded", "planned") else "failed")
        archive.mkdir(exist_ok=True)
        shutil.move(str(claimed), archive / stem)
        results.append(status)
        manager.log.event("worker", "queue item finished", job_id=status.get("job_id"), state=status.get("state"))
    return results


def run_worker(config, *, queue: str | Path = "queue", once: bool = False, interval: float = 5.0,
               manager: JobManager | None = None) -> int:
    queue_dir = Path(queue)
    queue_dir.mkdir(parents=True, exist_ok=True)
    log = RunLog(config.get("paths.logs"), jobs_root=config.get("paths.jobs"))
    manager = manager or JobManager(config, log=log)
    log.event("worker", "worker started", queue=str(queue_dir), once=once, backend=manager.config.get("backend.default"))
    try:
        while True:
            results = process_once(manager, queue_dir)
            if once:
                return 0 if all(item.get("state") in ("succeeded", "planned") for item in results) else 1
            if not results:
                time.sleep(max(0.5, float(interval)))
    except KeyboardInterrupt:
        log.event("worker", "worker stopped by user")
        return 0
