# Testing

## Offline suite (no CAD, no model, no network)

```bash
python -m unittest discover -s tests -t .     # 67 tests
python demo/evaluate.py                       # 10 example prompts
python -m cadai.cli selftest                  # svg + dxf + egress block
```

| Area | File | Covers |
|---|---|---|
| Geometry | `tests/geometry/test_geometry.py`, `test_layout.py` | rectangle expansion, bounds, digests, closed polylines, symbol transform, opt-in sheet placement |
| Spec validation | `tests/drawing-validation/test_specification.py` | rejection cases (bad types, unknown fields, JSON tricks, sheet rules), legacy plan compatibility |
| Company rules | `tests/drawing-validation/test_rules.py` | layer fill, units allowlist, text minimum, sheet overflow warning |
| Planner | `tests/integration/test_planner.py` | Arabic + English parsing, refusals, retry-on-invalid, capability limits, retrieval context |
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
that touches a backend, the API or the job folder goes in `tests/integration`. Tests must not need
the network: `netguard` blocks it in the suite.
