# State of the tree at 1.0.2

Folder: `MicroStation-API-0.5.0` (the directory name is historical; the version is in `cadai/__init__.py`).

Built and verified in this round: the mixed numbered/prose request (parse what the
numbers state, hand the rest to Auto, bounded), honest progress counters, a
feedback panel that can be typed into, and point/dimension feedback while
selecting with snap on. 459 tests pass.

Files added this round: `tests/routing/test_mixed_request.py`,
`tests/integration/test_mixed_job.py`, `scripts/verify_1_0_2.py`.
Files changed: `cadai/requirements.py` (a quoted label with height and point is a
label, not prose), `cadai/auto.py` (stage callback, bounded model phase, region
placement that avoids the request's own items, one progress counter),
`cadai/structure.py` (a timeout says how long it waited), `cadai/jobs.py` (stage
wiring, clamped counters, numbered requests reach Auto, catch-all failure),
`cadai/planner/pipeline.py` (no retry for a planner that reads the request
itself), `cadai/planner/__init__.py` and `cadai/config.py` (the two model-phase
limits), `apps/web-platform/app.js` (feedback drafts, no rebuild while typing),
`apps/web-platform/feedback.js`, `apps/web-platform/viewer.js` (snap point,
running distance, kept dimensions, selection through the pointer stack),
`apps/web-platform/index.html`, `apps/web-platform/styles.css`.

Open work, not started: per-element and per-item feedback notes (the rule stores
one note per rule today); rule history; server-side persistence of model tags;
the four viewer controls still give no hint of their state before they are used,
and Clear still leaves Measure armed.
