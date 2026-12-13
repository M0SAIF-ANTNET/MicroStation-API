"""A small bounded pool so independent jobs really run in parallel.

The web page used to wait for one synchronous call, so two drawings could not
overlap even though they touch nothing in common. This pool runs jobs on worker
threads with per-resource limits that match the machines they drive:

* ``local``  - two at a time: SVG/DXF drawing is CPU work in this process.
* ``ollama`` - one at a time: one local model server, one GPU.
* ``v8i``    - one at a time: MicroStation V8i is a single desktop application.

A job that needs a busy resource stays queued and says so; it does not spin. A
finished job's files live in its own job folder, so two jobs never share a
status file, a spec, a preview or an artifact.
"""
from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any, Callable

DEFAULT_LIMITS = {"local": 2, "ollama": 1, "v8i": 1}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


class JobPool:
    def __init__(self, *, max_workers: int = 4, limits: dict[str, int] | None = None, log: Any = None) -> None:
        self.limits = {**DEFAULT_LIMITS, **(limits or {})}
        self._executor = ThreadPoolExecutor(max_workers=max(1, int(max_workers)), thread_name_prefix="cadai-job")
        self._slots = {name: threading.BoundedSemaphore(max(1, int(size))) for name, size in self.limits.items()}
        self._lock = threading.Lock()
        self._state: dict[str, dict] = {}
        self._done: dict[str, threading.Event] = {}
        self.log = log

    # -- submission ----------------------------------------------------
    def submit(self, job_id: str, work: Callable[[], Any], *, resource: str = "local",
               on_start: Callable[[], None] | None = None) -> dict:
        resource = resource if resource in self._slots else "local"
        with self._lock:
            self._state[job_id] = {"job_id": job_id, "state": "queued", "resource": resource,
                                   "submitted_at": _now(), "started_at": "", "finished_at": "", "error": ""}
            self._done[job_id] = threading.Event()
        self._executor.submit(self._run, job_id, work, resource, on_start)
        if self.log is not None:
            self.log.event("queue", "job queued", job_id=job_id, resource=resource)
        return self.info(job_id)

    def _run(self, job_id: str, work: Callable[[], Any], resource: str,
             on_start: Callable[[], None] | None) -> None:
        slot = self._slots[resource]
        slot.acquire()
        try:
            with self._lock:
                self._state[job_id].update(state="running", started_at=_now())
            if self.log is not None:
                self.log.event("queue", "job started", job_id=job_id, resource=resource)
            if on_start is not None:
                on_start()
            work()
            with self._lock:
                self._state[job_id].update(state="finished", finished_at=_now())
        except BaseException as exc:  # a worker must never take the pool down
            with self._lock:
                self._state[job_id].update(state="failed", finished_at=_now(), error=str(exc))
            if self.log is not None:
                self.log.event("queue", f"job worker failed: {exc}", job_id=job_id, level="error")
        finally:
            slot.release()
            with self._lock:
                event = self._done.get(job_id)
            if event is not None:
                event.set()

    # -- reading -------------------------------------------------------
    def info(self, job_id: str) -> dict:
        with self._lock:
            return dict(self._state.get(job_id) or {})

    def wait(self, job_id: str, timeout: float | None = None) -> bool:
        with self._lock:
            event = self._done.get(job_id)
        return bool(event and event.wait(timeout))

    def stats(self) -> dict:
        with self._lock:
            rows = [dict(row) for row in self._state.values()]
        return {"limits": dict(self.limits),
                "running": sum(1 for row in rows if row["state"] == "running"),
                "queued": sum(1 for row in rows if row["state"] == "queued"),
                "tracked": len(rows)}

    def shutdown(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)
