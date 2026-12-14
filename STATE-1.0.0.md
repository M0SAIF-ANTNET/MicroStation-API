# State of the tree at 1.0.0

Folder: `MicroStation-API-0.5.0` (the directory name is historical; the version is in `cadai/__init__.py`).

Built and verified in this round: model manager screen, feedback-to-rules with enforced
project rules and a delete UI, the drawing viewer (selection, properties, route and item
attribution, layers, measure, grid with snap, element list, 1:1, Fit), real item-based
progress, and the text cleanup. 441 tests pass.

Files added this round: `cadai/learned.py`, `apps/web-platform/models.js`,
`apps/web-platform/feedback.js`, `tests/routing/test_learned_rules.py`.
Files changed: `cadai/jobs.py` (learned rules merged before every job), `cadai/api/server.py`
(`/api/rules` GET, POST, DELETE), `cadai/requirements.py` (a raised label is accepted, a
smaller one still fails), `apps/web-platform/app.js`, `index.html`, `styles.css`.

Open work, not started: per-element and per-item feedback notes (the rule stores one note
per rule today); rule history; server-side persistence of model tags.
