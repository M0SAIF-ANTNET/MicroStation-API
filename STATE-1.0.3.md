# State of the tree at 1.0.3

Folder: `MicroStation-API-0.5.0` (the directory name is historical; the version is in `cadai/__init__.py`).

Built and verified in this round: a prose brief is one drawing with the sheet's
own blocks drawn by code, area allocated by what each item needs, labels fitted
to their boxes, and a partial sheet written instead of nothing. 469 tests pass,
including both of his exact prompts as fixtures.

Files added this round: `cadai/sheet.py`, `scripts/diagnose_parse.py`,
`tests/routing/test_brief_and_partial.py`, `tests/fixtures/prompts/` (his two
prompts verbatim).
Files changed: `cadai/auto.py` (one-brief path, area allocation, per-item label
check, partial rows), `cadai/requirements.py` (more coordinate forms, the
leftover text in the reason), `cadai/structure.py` (label fitting, centred block,
no degenerate connectors), `cadai/jobs.py` (partial artifact name and state),
`cadai/arabic_requirements.py` (Arabic circle form), `apps/web-platform/app.js`
(the progress label on the card).

Open work, not started: reading arc/ellipse/spline/hatch clauses; a real
single-line drawing convention (busbars as bars, not boxes); per-element
feedback notes; rule history; server-side persistence of model tags.
