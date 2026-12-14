"""A small bounded pool so independent jobs really run in parallel.

Two drawings touch nothing in common, so they should not wait for each other.
This pool runs jobs on worker threads with per-resource limits that match the
machines they drive:

* ``local``  - two at a time by default: SVG/DXF drawing is CPU work in this process.
* ``ollama`` - one at a time: one local model server, one GPU.
* ``v8i``    - one at a time: MicroStation V8i is a single desktop application.

Each resource owns its own queue and its own worker threads. That is what makes
the limits mean what they say: a pile of local-model jobs can never occupy the
threads a local drawing needs, so a queued local-model request does not stop a
local job from starting. A job that needs a busy resource stays queued, says
which resource it is waiting for and how many jobs are ahead of it, and does not
spin. A finished job's files live in its own job folder, so two jobs never share
a status file, a spec, a preview or an artifact.

The limits are configuration (``api.limits``), clamped to a sane range here: an
operator can make the local queue longer or shorter, and no setting can start
eight copies of one desktop application by accident.
"""
from __future__ import annotations

import threading
from collections import deque
from datetime import datetime, timezone
from typing import Any, Callable, Mapping

DEFAULT_LIMITS = {"local": 2, "ollama": 1, "v8i": 1}
MAX_LIMIT = 8
RESOURCE_LABEL = {
    "local": "this machine's CPU (SVG/DXF drawing)",
    "ollama": "the local model (one request at a time)",
    "v8i": "MicroStation V8i (one desktop application)",
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def normalise_limits(limits: Mapping[str, Any] | None) -> dict[str, int]:
    """Clamp configured limits. Unknown resources are ignored, not invented."""
    merged = dict(DEFAULT_LIMITS)
    for name, value in dict(limits or {}).items():
        key = str(name).strip().lower()
        if key not in merged:
            continue
        try:
            size = int(value)
        except (TypeError, ValueError):
            continue
        merged[key] = max(1, min(MAX_LIMIT, size))
    return merged


class JobPool:
    def __init__(self, *, max_workers: int = 4, limits: Mapping[str, Any] | None = None, log: Any = None) -> None:
        # max_workers is kept for callers that still pass it; the per-resource
        # limits decide how many jobs actually run at once.
        self.max_workers = max(1, int(max_workers))
        self.limits = normalise_limits(limits)
        self.log = log
        self._lock = threading.Lock()
        self._cv = threading.Condition(self._lock)
        self._state: dict[str, dict] = {}
        self._done: dict[str, threading.Event] = {}
        # One event per job so a run can be stopped on purpose. A slot is held
        # until the work returns; cancelling a queued job frees it at once and
        # cancelling a running one sets the flag the job checks between stages.
        self._cancel: dict[str, threading.Event] = {}
        self._priority: dict[str, int] = {}
        self._queues: dict[str, deque] = {name: deque() for name in self.limits}
        self._running: dict[str, list[str]] = {name: [] for name in self.limits}
        self._stop = False
        self._threads: list[threading.Thread] = []
        for name, size in self.limits.items():
            for index in range(size):
                thread = threading.Thread(target=self._worker, args=(name,), daemon=True,
                                          name=f"cadai-{name}-{index}")
                thread.start()
                self._threads.append(thread)

    # -- submission ----------------------------------------------------
    def submit(self, job_id: str, work: Callable[[], Any], *, resource: str = "local",
               on_start: Callable[[], None] | None = None, priority: int = 0) -> dict:
        resource = resource if resource in self._queues else "local"
        with self._cv:
            self._state[job_id] = {"job_id": job_id, "state": "queued", "resource": resource,
                                   "submitted_at": _now(), "started_at": "", "finished_at": "", "error": "",
                                   "position": 0, "queue_reason": ""}
            self._done[job_id] = threading.Event()
            self._cancel[job_id] = threading.Event()
            # Waiting work drains by priority, then by arrival: the app decides
            # what it can get through, not just the order it was typed.
            queue = list(self._queues[resource])
            queue.append((job_id, work, on_start))
            self._priority[job_id] = int(priority or 0)
            queue.sort(key=lambda row: -int((self._priority.get(row[0]) or 0)))
            self._queues[resource].clear()
            self._queues[resource].extend(queue)
            self._relabel_locked()
            self._cv.notify_all()
        if self.log is not None:
            self.log.event("queue", "job queued", job_id=job_id, resource=resource)
        return self.info(job_id)

    def _relabel_locked(self) -> None:
        """Refresh every job's queue position and the reason it is waiting."""
        for resource, queue in self._queues.items():
            running = len(self._running[resource])
            for index, (job_id, _work, _on_start) in enumerate(queue):
                row = self._state.get(job_id)
                if row is None:
                    continue
                row["position"] = index + 1
                ahead = index + running
                label = RESOURCE_LABEL.get(resource, resource)
                row["queue_reason"] = (
                    f"waiting for {label}: {ahead} job(s) ahead"
                    if ahead else f"waiting for {label}: next to start")
        for resource, running_ids in self._running.items():
            label = RESOURCE_LABEL.get(resource, resource)
            for job_id in running_ids:
                row = self._state.get(job_id)
                if row is not None:
                    row["position"] = 0
                    row["queue_reason"] = f"running on {label}"

    def _worker(self, resource: str) -> None:
        while True:
            with self._cv:
                while not self._queues[resource] and not self._stop:
                    self._cv.wait(0.25)
                if self._stop and not self._queues[resource]:
                    return
                job_id, work, on_start = self._queues[resource].popleft()
                self._state[job_id].update(state="running", started_at=_now())
                self._running[resource].append(job_id)
                self._relabel_locked()
            if self.log is not None:
                self.log.event("queue", "job started", job_id=job_id, resource=resource)
            error = ""
            try:
                if on_start is not None:
                    on_start()
                work()
            except BaseException as exc:  # a worker must never take the pool down
                error = str(exc)
                if self.log is not None:
                    self.log.event("queue", f"job worker failed: {exc}", job_id=job_id, level="error")
            finally:
                with self._cv:
                    if job_id in self._running[resource]:
                        self._running[resource].remove(job_id)
                    self._state[job_id].update(state="failed" if error else "finished", finished_at=_now(),
                                               error=error)
                    self._relabel_locked()
                    event = self._done.get(job_id)
                if event is not None:
                    event.set()

    def cancel_event(self, job_id: str) -> threading.Event:
        with self._lock:
            return self._cancel.setdefault(job_id, threading.Event())

    def cancel(self, job_id: str) -> dict:
        """Stop a queued job now, or ask a running one to stop at its next stage."""
        with self._cv:
            event = self._cancel.setdefault(job_id, threading.Event())
            event.set()
            row = self._state.get(job_id)
            if row is None:
                return {"cancelled": False, "reason": "this pool is not running that job"}
            for resource, queue in self._queues.items():
                for index, (queued_id, _work, _on_start) in enumerate(list(queue)):
                    if queued_id == job_id:
                        del queue[index]
                        row.update(state="cancelled", finished_at=_now(),
                                   error="cancelled before it started; nothing was drawn")
                        self._relabel_locked()
                        done = self._done.get(job_id)
                        if done is not None:
                            done.set()
                        if self.log is not None:
                            self.log.event("queue", "queued job cancelled", job_id=job_id, resource=resource)
                        return {"cancelled": True, "state": "queued",
                                "reason": "cancelled before it started; the slot was never taken"}
            if row["state"] == "running":
                if self.log is not None:
                    self.log.event("queue", "cancel requested for a running job", job_id=job_id)
                return {"cancelled": True, "state": "running",
                        "reason": "Cancel requested. A waiting Ollama connection is closed immediately; an active CAD render stops at its safe boundary."}
            return {"cancelled": False, "reason": f"the job is already {row['state']}"}

    # -- reading -------------------------------------------------------
    def info(self, job_id: str) -> dict:
        with self._lock:
            row = self._state.get(job_id)
            return dict(row) if row else {}

    def wait(self, job_id: str, timeout: float | None = None) -> bool:
        with self._lock:
            event = self._done.get(job_id)
        return bool(event and event.wait(timeout))

    def stats(self) -> dict:
        with self._lock:
            rows = [dict(row) for row in self._state.values()]
            resources = {name: {"limit": self.limits[name], "running": len(self._running[name]),
                                "queued": len(self._queues[name]), "label": RESOURCE_LABEL.get(name, name)}
                         for name in self.limits}
            return {"limits": dict(self.limits), "resources": resources,
                    "running": sum(1 for row in rows if row["state"] == "running"),
                    "queued": sum(1 for row in rows if row["state"] == "queued"),
                    "tracked": len(rows)}

    def shutdown(self) -> None:
        with self._cv:
            self._stop = True
            self._cv.notify_all()
        for thread in self._threads:
            thread.join(timeout=0.5)
        self._threads = []
