# MicroStation-API (cadai)

An offline pipeline that turns an engineer's request into a drawing file. An engineer writes
what they want in Arabic or English, the pipeline produces a validated drawing spec, and a
backend draws it: MicroStation V8i returns a `.dgn`, and SVG/DXF work with no CAD install at all.

Everything runs on one machine. There is no cloud service, no telemetry, no remote dependency,
and no fallback to an online model. See [docs/operations/offline-deployment.md](docs/operations/offline-deployment.md)
for what the code enforces and what company IT still has to own.

```
prompt -> planner -> drawing spec (IR) -> company rules -> geometry -> backend -> artifact
              ^                                     |
              +---- similar past drawings ----------+   (local retrieval, not training)
```

## Quick start (no CAD needed)

Python 3.10+ only, no pip install:

```bash
python -m cadai.cli selftest                      # draws a rectangle with the svg and dxf backends
python -m cadai.cli plan --prompt "rectangle 100x60 at (0,0)" --units mm
python -m cadai.cli run  --prompt "rectangle 100x60 at (0,0)" --units mm --backend dxf
python -m cadai.cli serve                         # http://127.0.0.1:8765/ engineer web page
python demo/evaluate.py                           # 10 example prompts, pass/fail table
```

Arabic works too: `python -m cadai.cli plan --prompt "مستطيل 100x60 في (0,0) ونص \"COVER\" عند (5,70)" --units mm`

## Quick start (MicroStation V8i on Windows)

1. Copy `config/cadai.config.example.json` to `config/cadai.config.json` and set `paths.seed`,
   `backend.microstation_v8i.exe` and `backend.microstation_v8i.mvba`.
2. In V8i: `Utilities > Macro > Project Manager`, create `CadBridge.mvba`, import
   `microstation-v8i/vba-macros/CadBridgeMain.bas`, `Debug > Compile`, save. Import this module once.
3. In V8i enable `Execute Startup Script` and `Workspace > Preferences > Operation >
   Automatically Save Design Changes`.
4. `python -m cadai.cli doctor` then
   `python -m cadai.cli run --prompt "مستطيل 100x60 في (0,0)" --units mm --backend microstation_v8i`.

The job folder `jobs/<job-id>/` holds the request, the spec, `plan.dat`, the VBA receipts, a
preview and the log. `result.dgn` is issued only after V8i reopens the saved file and the
element counts and bounding box match the plan. Full steps: [README-AR.md](README-AR.md).

## What is in the box

| Path | What it is |
|---|---|
| `cadai/` | The reference implementation (stdlib only): spec, rules, geometry, planners, retrieval, backends, jobs, API, CLI, worker |
| `microstation-v8i/` | VBA macro, adapter notes, and the MDL/COM option for later |
| `backend/ai-planner/` | Model prompts and the local-model contract |
| `backend/engineering-knowledge/` | Company drafting rules as JSON |
| `backend/retrieval/` | Historical project index + synthetic fixtures |
| `drawing-engine/` | Symbol library and the drawing-engine notes |
| `apps/web-platform/` | Dependency-free engineer web page served by the local API |
| `windows-worker/` | Folder-queue worker for the Windows workstation that runs V8i |
| `demo/` | Evaluation on example prompts, plus licence-checked public data notes |
| `docs/` | Architecture, API, rules, logging, offline deployment, testing, backends, retrieval |
| `tests/` | Offline unit, integration, security tests (`python -m unittest discover -s tests -t .`) |

## Adding a CAD program

A backend is one module plus one registry line: it receives primitives (`line`, `circle`,
`polyline`, `text`) and must verify its own output. Nothing else in the pipeline changes.
See [docs/backends.md](docs/backends.md). AutoCAD-class output already works through `dxf`.

## Company knowledge

Finished jobs are indexed automatically, and the planner receives the closest approved drawings
as context. That is retrieval, not fine-tuning: no model is trained, nothing leaves the machine,
and the log records which past drawing was used. Company storage plugs in as an adapter
(`sqlite://`, `dir://` on a mounted share); remote URLs are refused by design.
See [docs/retrieval.md](docs/retrieval.md).

## Test status (read this before trusting a drawing)

Verified offline on Linux with synthetic fixtures: 67 unit/integration/security tests, the
10-case demo evaluation, SVG and DXF output, the job lifecycle, the API, the receipts protocol
through a fake station, and the network guard.

Not verified, and needs a licensed Windows + V8i machine: compiling the VBA module, drawing and
saving in V8i, the read-back verification pass, `EXIT` closing V8i, level creation, Arabic text in
a DGN, and a real local model. Treat the first drawings as a smoke test, not production output.
Details: [docs/testing.md](docs/testing.md).

## Licence

No licence file is included yet. Add one before sharing this outside the team.
