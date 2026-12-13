# MicroStation-API (cadai)

An offline pipeline that turns engineering intent into a drawing file. An engineer writes what they
want in Arabic or English, or points the tool at an approved project folder, and the pipeline
produces validated drawing sections and a backend draws them: MicroStation V8i returns a `.dgn`, and
SVG/DXF work with no CAD install at all.

Everything runs on one machine. There is no cloud service, no telemetry, no remote dependency, and no
fallback to an online model. See [docs/operations/offline-deployment.md](docs/operations/offline-deployment.md)
for what the code enforces and what company IT still has to own.

```
prompt or approved folder -> brief -> sections -> composed sheet -> backend -> artifact
                                ^                     |
                                +-- retrieval, rules, open-source conventions (no training)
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

## Curves and composites

Arcs are real curves: one path in the preview, one `ARC` entity in the DXF, never a fan of short
lines. The shapes engineers actually draw are operations of their own, not something assembled by
hand:

```bash
python -m cadai.cli run --prompt "نص دائرة نصف قطر 20 في (0,0) مقفولة" --units mm --backend dxf
python -m cadai.cli run --prompt "قوس نصف قطر 18 في (80,0) من 0 إلى 180" --units mm --backend dxf
python demo/run_benchmark.py        # one multi-feature plate, Arabic and English, svg + dxf
```

| Operation | Draws |
|---|---|
| `arc` | a real arc: centre, radius, start and end angle, direction, and `closed` for its chord |
| `semicircle` | a half circle; `closed` adds the diameter, so open and closed are different drawings |
| `slot` | an obround: two straight sides and two half-circle ends |
| `bolt_circle` | a pitch circle of evenly spaced holes |
| `rounded_rectangle` | four sides and four quarter-circle corners |
| `dimension` | an aligned linear dimension: extension lines, ticks, and the measured number |

A half circle is never answered with a circle. The request is read for what it says («نص دائرة» is
half a circle, «ربع دائرة» a quarter), an assumption is written into the job notes when the request
leaves something open, and a request with no size is refused with the sentence that would work
instead of drawn at a guessed radius. `microstation_v8i` does not draw arcs in this build and says so
rather than dropping the curve: use `svg` or `dxf` for anything with an arc.

## Complex projects from a folder

Point the tool at one approved folder, get a brief with provenance, then one composed drawing:

```bash
python -m cadai.cli approve-root --path ~/projects/pump-room --label site   # approve it once
python -m cadai.cli intake --root site=~/projects/pump-room --out intake/pump-room
python -m cadai.cli project --intake intake/pump-room --backend dxf --learning ezdxf,svg2
python demo/run_project.py                        # a synthetic project, end to end, offline
```

The same steps are on the web page under **فولدر مشروع**: approve the folder once with
`approve-root` (it writes `config/cadai.config.json` and keeps a `.bak`), restart `cadai serve`, then
read the folder, run it and look at each panel. Nothing is read from a folder that is not approved,
and the page cannot reach the online provider.

* **Intake** reads only the approved roots: symlinks are skipped, hidden and vendor folders are
  skipped, every file has a size budget, and every fact is tagged with file and line. PDF/DOCX/DWG
  files are listed with the reason they were not read. See [docs/intake.md](docs/intake.md).
* **Sections** are planned one at a time. Each has its own budget, planner and provenance. A section
  that cannot be drawn is reported with the real error and the rest of the project still runs.
* **Composition** places sections as panels on one sheet. Geometry is translated, never scaled, so a
  120 mm plate stays 120 mm. A sheet that is too small is grown and reported, not shrunk.
  See [docs/project-orchestration.md](docs/project-orchestration.md).

The job folder holds `brief.json`, `project.json` (what each section was, who drew it, what it came
from), `validation.json`, per-section specs, `preview.svg` and the artifact.

## Learning from open-source projects

A curated catalog of real projects (ezdxf, LibreCAD, FreeCAD, OpenSCAD, CadQuery, OCCT, SVG 2) with
licence, URL and short "what to learn" notes. Selected entries become **conventions** in the planner
context: dimension-free notes about layers, DXF ordering and units. No model is trained and no source
code is copied.

```bash
python -m cadai.cli learn --query "dxf layers"
python -m cadai.cli learn --tags
```

See [docs/learning-sources.md](docs/learning-sources.md).

## Optional online provider (off by default)

Company mode never sends anything. A separate public demo exists for independently sourced public or
synthetic material, and it needs three gates: `online.mode = public_demo`, an https host on
`online.allowed_hosts`, and one exact payload approved by SHA-256. A company source in the context
refuses the request before a payload exists. Keys are read from an environment variable and never
written to a job, a log or a payload.

```bash
python -m cadai.cli project --intake intake/demo --online-sections sec-03-notes
python -m cadai.cli online --approval jobs/<job>/online/sec-03-notes.approval.json --body
python -m cadai.cli online --approval jobs/<job>/online/sec-03-notes.approval.json --digest <sha256>
```

See [docs/online-provider.md](docs/online-provider.md) for the contract and for what was not run.

## The dashboard and a user-supplied provider (0.5.0)

`python -m cadai.cli serve` opens a drawing workspace: a rail of projects and
sections, a canvas with wheel zoom, drag pan, fit and full-sheet view, and an
inspector for the request and the selected section. Settings (provider, company
archive, reference library) live in a separate dialog, away from the drawing
flow.

The provider is chosen from a fixed catalog and the key is typed in the page. It
is held in the server process's memory only: never in the config, a job folder, a
log, a response or a payload. A key is not permission: company mode still refuses
every send, and a public-demo send also needs the host allow-listed, outbound
networking enabled, public or synthetic content, and one approved payload digest.

A section the local planner cannot draw shows why, and - only when it is public
and a send path exists - an inline review of the exact bytes, the destination and
the SHA-256. One approval buys one send. The validated reply can then be folded
back into the project sheet.

```bash
python3 -m cadai.cli demo --list
python3 -m cadai.cli demo --project 01-plate-basic --backend dxf
python3 demo/run_dashboard_demo.py       # full flow, stub transport, no network
```

Routing rules (`docs/routing.md`): an engine limit is never a provider job, a
connection failure is never routed to the cloud, a missing dimension is never
invented, and company content is refused before a payload exists.

## Quick start (MicroStation V8i on Windows)

1. Copy `config/cadai.config.example.json` to `config/cadai.config.json` and set `paths.seed`,
   `backend.microstation_v8i.exe` and `backend.microstation_v8i.mvba`.
2. In V8i: `Utilities > Macro > Project Manager`, create `CadBridge.mvba`, import
   `microstation-v8i/vba-macros/CadBridgeMain.bas`, `Debug > Compile`, save. Import this module once.
3. In V8i enable `Execute Startup Script` and `Workspace > Preferences > Operation >
   Automatically Save Design Changes`.
4. `python -m cadai.cli doctor` then
   `python -m cadai.cli run --prompt "مستطيل 100x60 في (0,0)" --units mm --backend microstation_v8i`.

The job folder `jobs/<job-id>/` holds the request, the spec, `plan.dat`, the VBA receipts, a preview
and the log. `result.dgn` is issued only after V8i reopens the saved file and the element counts and
bounding box match the plan. Full steps: [README-AR.md](README-AR.md).

## What is in the box

| Path | What it is |
|---|---|
| `cadai/` | The reference implementation (stdlib only): spec, rules, geometry, planners, retrieval, intake, learning, project, online gate, backends, jobs, API, CLI, worker |
| `cadai/intake/` | approved roots, safe reading, traced brief |
| `cadai/project/` | section planning, composition, validation, project runner |
| `cadai/learning/` | curated open-source catalog and conventions |
| `cadai/online/` | opt-in public demo: policy, payload, approval, client |
| `microstation-v8i/` | VBA macro, adapter notes, and the MDL/COM option for later |
| `backend/ai-planner/` | Model prompts and the local-model contract |
| `backend/engineering-knowledge/` | Company drafting rules as JSON |
| `backend/retrieval/` | Historical project index + synthetic fixtures |
| `drawing-engine/` | Symbol library and the drawing-engine notes |
| `apps/web-platform/` | Dependency-free engineer web page served by the local API: one request, local model check, approved folder to project, learning sources |
| `windows-worker/` | Folder-queue worker for the Windows workstation that runs V8i |
| `demo/` | Evaluation prompts, a synthetic project, licence-checked public data notes |
| `docs/` | Architecture, API, intake, projects, learning, online contract, rules, logging, offline deployment, testing |
| `tests/` | Offline unit, integration and security tests (`python -m unittest discover -s tests -t .`) |

## Adding a CAD program

A backend is one module plus one registry line: it receives primitives (`line`, `circle`,
`polyline`, `text`) and must verify its own output. Nothing else in the pipeline changes.
See [docs/backends.md](docs/backends.md). AutoCAD-class output already works through `dxf`.

## Company knowledge

Finished jobs and projects are indexed automatically, and the planner receives the closest approved
drawings as context. That is retrieval, not fine-tuning: no model is trained, nothing leaves the
machine, and the log records which past drawing was used. Company storage plugs in as an adapter
(`sqlite://`, `dir://` on a mounted share); remote URLs are refused by design.
See [docs/retrieval.md](docs/retrieval.md).

## What this build can draw, and what it cannot

Lines, rectangles, circles, polylines, text and symbol blocks, on one sheet of panels, as SVG, DXF R12
or a DGN. It cannot draw arcs, ellipses, splines, hatches, dimension entities, multiple sheets in one
DGN, or anything 3D. A request that needs one of those fails with a clear message rather than an
approximation. The full table is in [docs/project-orchestration.md](docs/project-orchestration.md).

## Local model note

Two server rules apply to the model-facing schema, and both cost the whole request when broken: a
`pattern` must be anchored (`^…$`), and it must survive the server's regex-to-grammar step. A
backslash-escaped hyphen inside a character class (`\-`) fails that step with HTTP 400 "grammar
parser initialization failure" before the model runs, so the wire patterns put the hyphen last
(`^[A-Za-z0-9_. -]{1,32}$`). Python-side validation is unchanged.

If a server refuses the schema anyway, the request is retried once with a plain profile (no
`pattern`, `const`, `exclusiveMinimum` or `$schema`), and the profile that worked is recorded in the
job notes. A refused request now reports the server's own words instead of "check that Ollama is
running". Diagnose a 400 with:

```bash
python -m cadai.cli probe --model qwen2.5-coder:7b
python3 demo/probe_ollama_schema.py --model qwen2.5-coder:7b    # compares the two pattern forms
```

See [docs/model-400-troubleshooting.md](docs/model-400-troubleshooting.md).

## Test status (read this before trusting a drawing)

Verified offline on Linux with synthetic fixtures: **164** unit/integration/security tests, the
10-case demo evaluation, the synthetic project demo, SVG and DXF output, the job and project
lifecycle, the API, the receipts protocol through a fake station, the network guard, and the online
gate with an injected transport.

Not verified, and needs a licensed Windows + V8i machine: compiling the VBA module, drawing and
saving in V8i, the read-back verification pass, `EXIT` closing V8i, level creation, Arabic text in a
DGN, and a real local model. The online provider has never been called live. Treat the first drawings
as a smoke test, not production output. Details: [docs/testing.md](docs/testing.md).

## Licence

No licence file is included yet. Add one before sharing this outside the team.
