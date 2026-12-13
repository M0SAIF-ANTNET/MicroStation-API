# Testing

## Offline suite (no CAD, no model, no network)

```bash
python -m unittest discover -s tests -t .     # 238 tests
python demo/evaluate.py                       # 10 example prompts
python demo/run_project.py                    # folder -> brief -> sections -> drawing
python demo/run_benchmark.py                  # one multi-feature plate, Arabic and English
python -m cadai.cli selftest                  # svg + dxf + egress block
```

| Area | File | Covers |
|---|---|---|
| Geometry | `tests/geometry/test_geometry.py`, `test_layout.py` | rectangle expansion, bounds, digests, closed polylines, symbol transform, opt-in sheet placement |
| Arcs | `tests/drawing-validation/test_arcs.py` | a half circle is half a circle in validation, bounds, the SVG path and the DXF `ARC`; clockwise mirrors counter-clockwise; small and large arc flags; a whole turn refused; `closed` required; placing on a sheet never rotates an arc |
| Composites | `tests/drawing-validation/test_composites.py` | slot, bolt circle, rounded rectangle and dimension arithmetic: entity counts, bounds, rotation, unit-scaled defaults, refusal cases |
| Arabic curves | `tests/drawing-validation/test_arabic_curves.py` | «نص دائرة» is a semicircle, «ربع دائرة» a quarter arc, closed and open wording, missing radius refused, unsupported shapes named |
| Curve jobs | `tests/integration/test_curve_pipeline.py` | the job path with an arc: preview, DXF, notes carrying the assumption, refusal when unsized, V8i refusing `arc`, composed panels with arcs, project validation |
| Model schema with arcs | `tests/integration/test_ollama_arc_schema.py` | the exact request body the local model receives: schema equality, closed operation branches, `closed` required, direction enum, no escaped pattern in either profile, a semicircle reply drawn as an arc |
| Engineering benchmark | `tests/benchmark/test_engineering_benchmark.py` | one multi-feature plate planned from the Arabic and the English prompt: same drawing from both, every feature placed, SVG and DXF carrying the same entities, an unsupported feature refused with exit code 2 |
| Spec validation | `tests/drawing-validation/test_specification.py` | rejection cases (bad types, unknown fields, JSON tricks, sheet rules), legacy plan compatibility |
| Model schema | `tests/drawing-validation/test_ollama_schema.py` | every schema pattern anchored, no wire pattern carries a backslash, the two wire patterns pinned, plain profile has no pattern, wire pattern equivalent to the validation rule, layer still refused, probe fails closed |
| Refused request | `tests/integration/test_model_fallback.py` | a server refusing the full schema falls back to plain, the accepted profile is recorded, the server's own refusal text reaches the error, an unreachable server still says so, a job succeeds on the plain profile |
| Project from the page | `tests/integration/test_project_api.py` | roots listed, approved folder read into a brief, folder outside the roots refused, brief outside the jobs folder refused, dry run draws every section and keeps per-section previews, online path and online planner refused from the page, model check survives an unreachable server, learning catalog read offline |
| Company rules | `tests/drawing-validation/test_rules.py` | layer fill, units allowlist, text minimum, sheet overflow warning |
| Planner | `tests/integration/test_planner.py` | Arabic + English parsing, refusals, retry-on-invalid, capability limits, retrieval context |
| Intake | `tests/intake/test_intake.py` | root containment, symlink escape skipped, hidden/vendor folders, file and depth budgets, binary and oversized refusal, cp1256 decoding, DXF facts, brief provenance, section headings, empty folder invents nothing |
| Approving a root | `tests/intake/test_approve_root.py` | the command writes `intake.roots` and keeps the rest of the config, keeps a `.bak`, is idempotent, refuses a missing folder, a filesystem root and a relative path |
| Project composition | `tests/project/test_compose.py` | panels do not overlap, geometry translated not scaled, sheet grown rather than shrunk, frames and titles |
| Orchestration | `tests/project/test_orchestrator.py` | first valid planner wins, all-refusal reports a reason, missing planner reported, section budget, no approved text, provenance carried |
| Project run | `tests/project/test_project_run.py` | two sections into one drawing, partial project when a section cannot be drawn, learning recorded, online section waits for approval, company content refused |
| Online gate | `tests/online/test_online_gate.py` | disabled by default, https and allow-list, company content never builds a payload, digest stability, payload size cap, key never in payload, approval required and digest-bound, approved send once, missing key refuses before sending, public fetch provenance |
| Learning catalog | `tests/learning/test_catalog.py` | required fields, https URLs, unique ids, tag ranking, unknown id refused, conventions carry no dimensions, provenance kept |
| Jobs | `tests/integration/test_jobs.py` | full lifecycle, dry run, fail-closed paths, log redaction, auto-indexing |
| V8i adapter | `tests/integration/test_microstation_adapter.py` | plan format (UTF-16), launch args, receipts, read-back mismatch, rotated-text refusal |
| API | `tests/integration/test_api.py` | health, job run, preview/artifact/log, 400/404/422 paths |
| Retrieval | `tests/integration/test_retrieval.py` | SQLite and shared-folder stores, remote refusal, indexing finished jobs |
| Security | `tests/security/test_netguard.py` | outbound block, loopback allow, remote model refusal, cloud tags |

`tests/integration/fake_ustation.py` is a fake station: it proves the Python side of the receipts
protocol (arguments, `plan.dat`, `status.txt`, `verified.txt`, fail-closed behaviour) and **nothing**
about real MicroStation.

## What the fake station cannot tell you

The fake writes receipts from the plan. Real V8i writes them from the drawing. The following need a
licensed Windows machine:

1. `Debug > Compile` on `CadBridgeMain.bas` (syntax and API signatures for your V8i build).
2. `AUTO` run: elements appear, the file saves, `status.txt` appears.
3. `VERIFY` run with `-R`: counts and bounding box match the plan.
4. `EXIT` closes V8i without a modal dialog.
5. Levels are found or created; Arabic text renders.

## What the offline suite cannot tell you

* A real local model answering the section prompt (the 7B model was verified on a Windows machine,
  not in this suite).
* A real online provider: the gate, payload and approval are tested with an injected transport, but
  no live call was made and no reply quality is known.
* PDF, DOCX and DWG intake: those formats are deliberately refused, not parsed.
* Whether a composed multi-panel sheet is readable on paper: the SVG is inspected, the sheet fit is
  checked, but a plot is an engineer's judgement.

## Acceptance test on Windows + V8i

```powershell
python -m cadai.cli doctor
python -m cadai.cli run --prompt "rectangle 100x60 at (0,0)" --units mm --backend microstation_v8i
```

Then, in V8i: open `jobs\<id>\result.dgn`, measure 100 x 60, confirm four separate lines, confirm
the seed file is untouched, and confirm `status.txt` and `verified.txt` exist in the job folder.
Repeat with Arabic text and with a circle before using the tool on real work.

## Adding tests

Put pure geometry and validation tests in `tests/geometry` or `tests/drawing-validation`; anything
that touches a backend, the API, a job folder, intake, projects or the online gate goes in
`tests/integration`, `tests/intake`, `tests/project` or `tests/online`. Tests must not need the
network: `netguard` blocks it in the suite.
