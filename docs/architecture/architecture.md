# Architecture

## Shape of the system

```
 engineer (Arabic/English)          approved folder (read-only root)
        |                                    |
        |                          [intake] scan -> read -> brief (provenance)
        |                                    |
        v                                    v
 [project orchestrator]  one section at a time, planner order, per-section budget
        |
        v
 [planner]  rule_based (no model) | ollama (local) | openai_compatible (local)
        |            ^
        |            +-- [retrieval] similar approved drawings, local store only
        v
 [drawing spec]  JSON IR, strict validation, one schema for every backend
        |
        v
 [company rules]  units, layers, text height, line length, sheet fit
        |
        v
 [geometry]  primitives: line, circle, polyline, text  (+ symbols expanded here)
        |
        +--> [preview.svg]      always written, for humans
        |
        v
 [backend]  svg | dxf | microstation_v8i
        |                       |
        |                       +--> V8i: draw, save, reopen read-only, compare, then result.dgn
        v
 [composition]  sections -> panels on one sheet (translation only, never scaling)
        |
        v
 [job folder + logs]  request, spec, plan.dat, receipts, status.json, events.jsonl,
                      project.json, validation.json, sections/<id>/
        |
        v
 [retrieval index]  successful jobs become context for later requests

 side paths, both off by default:
   [learning]  curated open-source catalog -> conventions (no dimensions, no code)
   [online]    public/synthetic demo only, https allow-list, one approved payload digest
```

## Why the layers are separate

* **Planner is replaceable.** The rule-based parser makes the tool useful with no model at all;
  a local model is an upgrade, not a dependency. A new model server is one adapter.
* **The spec is the contract.** Everything downstream reads only the JSON IR, so a planner change
  cannot change what a CAD program is asked to do, and validation is one place.
* **Backends are replaceable.** AutoCAD-class output already exists (`dxf`); MicroStation V8i is
  one backend. Adding another CAD program touches no planner or rule code.
* **Rules are data, not code.** A lead engineer edits JSON, not Python.
* **A section is the unit of work.** A complex project is many small, individually validated specs,
  so a part that cannot be drawn is reported instead of corrupting the whole drawing.
* **Every stage writes a receipt.** A job either has a verified artifact or a clear failure with
  the folder that explains it. There is no "probably fine" path.

## Modules

| Module | Responsibility |
|---|---|
| `cadai/specification.py` | IR, strict validation, JSON Schema for models |
| `cadai/geometry.py` | spec -> primitives, rectangles expanded to lines, bounds, digest |
| `cadai/layout.py`, `symbols.py` | sheet fit check and an opt-in placement helper (translation only, never scaling), symbol blocks |
| `cadai/knowledge.py` | company rules: units, layers, text height (annotation rules), min line, sheet fit |
| `cadai/planner/` | `rule_based`, `ollama`, `openai_compat`, and the retry pipeline |
| `cadai/retrieval/` | project store interface, SQLite and shared-folder adapters, indexer |
| `cadai/intake/` | approved roots, safe reading, traced brief with line-level provenance |
| `cadai/project/` | section planning, composition onto one sheet, project validation, runner |
| `cadai/learning/` | curated open-source catalog and the conventions it contributes |
| `cadai/online/` | opt-in public demo: policy, payload builder, approval records, gated client |
| `cadai/backends/` | `svg`, `dxf`, `microstation_v8i`, registry |
| `cadai/jobs.py` | job lifecycle, receipts, status, auto-indexing |
| `cadai/runlog.py` | append-only JSONL + human log, per job and global |
| `cadai/netguard.py` | deny-by-default outbound network policy |
| `cadai/api/server.py` | loopback HTTP API + static engineer page |
| `cadai/worker.py` | folder-queue worker for the Windows CAD station |
| `cadai/cli.py` | `plan`, `run`, `serve`, `worker`, `search`, `ingest`, `doctor`, `selftest`, `schema` |

## Data flow for one job

1. `request.json` records what the engineer asked (prompt or supplied spec).
2. The planner produces a spec; a rejected plan goes back to the planner once with the error.
3. Rules fill layers and text heights, and can block the job (units, sheet, limits).
4. Geometry compiles primitives; `preview.svg` is written for humans.
5. The backend draws. For V8i: `plan.dat` (UTF-16), `startup.txt`, `ustation.exe`, receipts,
   read-only verification, then `result.dgn` created exclusively.
6. `status.json` is the machine answer; `job.log` and `events.jsonl` are the human and machine trace.
7. On success the job is indexed for retrieval.

## Failure model

| Failure | Result |
|---|---|
| Request not understood | job fails, nothing drawn, message names the unclear part |
| Plan invalid or unsupported by the backend | planner retries once, then job fails |
| Rule violation | job fails with the rule that blocked it |
| V8i missing, not licensed, dialog open, timeout | job fails, no `result.dgn` |
| Drawing did not save | job fails (file unchanged) |
| Read-back counts or bounds differ | job fails, no `result.dgn` |
| Retrieval index unavailable | warning only; the drawing still runs |

## Extending

* **New CAD program**: implement the backend contract, declare capabilities, verify your own output.
* **New planner/model**: implement `plan(request) -> PlannerResult`; loopback only.
* **New rule**: add a key to the rules JSON and one check in `knowledge.apply_rules`.
* **New company storage**: implement `ProjectStore` and register the scheme in `open_store`.
* **New API consumer**: the JSON API is documented in `docs/api-contracts/api.md`.
