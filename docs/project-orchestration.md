# Complex projects: sections, planners, composition

A single prompt draws one small drawing. A project is a set of **sections**, each planned and
validated on its own, then composed onto one sheet.

```
approved folder -> intake brief -> sections
                                    |
                       one section at a time, in planner order
                                    |
                    planned / unsupported (reason recorded)
                                    |
                    compose onto one sheet (translation only)
                                    |
                 validate -> preview.svg -> result.dxf / result.dgn
```

## The section is the unit of work

Each section carries:

* its own approved text (`excerpt`) and the requirement ids it covers;
* its own operation budget (`project.max_ops_per_section`, default 200);
* its own planner and model;
* its own status, notes and error;
* its own provenance (source file, root label).

A section that cannot be drawn is **not** replaced by a guess. It is reported as `unsupported` with
the real error, and the project continues with the sections that could be drawn.

## Planner order

`project.planners` is an ordered list (default `["rule_based"]`). Each section is offered to each
planner in turn; the first planner that produces a spec which passes validation wins.

* `rule_based` reads the grammar in `cadai/planner/rule_based.py` (English and Egyptian Arabic).
  For sections it first tries the whole excerpt, then reads it line by line. Lines it cannot read are
  listed in `skipped_lines` and shown as a validation warning — they are not silently dropped.
* `ollama` asks a local model for the section's spec with the schema as its output format.
* `openai_compatible` does the same against a local OpenAI-compatible server.

A planner that is named but not configured is reported (`planner 'ollama' is not configured`), not
skipped.

## Composition

Sections are placed on one sheet as panels, in brief order:

* each section is translated so it starts inside its own panel; **nothing is scaled**, so every
  dimension on the drawing is the dimension that was asked for;
* a frame and the section title are added per panel;
* the sheet is sized from the panels. If the engineer requested a sheet that is too small, the report
  says `resized: true`, names the required sheet, and uses it. The drawing is never shrunk to fit.

All sections in a project must share one unit system. Mixed units are a validation error, not a
conversion.

## Validation

`validation.json` lists every check with its result:

| Check | Meaning |
|---|---|
| sections planned | at least one section produced geometry |
| unique section ids | no two sections share an id |
| one unit system | every planned section uses the same units |
| every planned section has provenance | requirement ids, sources or notes exist |
| every approved line drawn | no section skipped a line it could not read |
| project operation budget | total operations within `project.max_ops` (default 2000) |
| drawing inside the sheet | composed geometry fits the declared sheet |
| geometry not scaled | composition only translated |

Warnings are not failures: an unsupported section makes the project `partial`, and the drawing that
was produced is still delivered with the list of what is missing.

## Job states

| State | Meaning |
|---|---|
| `succeeded` | every section planned, validation ok, artifact written |
| `partial` | at least one section planned; others are listed as not drawn |
| `failed` | nothing could be composed, or a backend/validation error |
| `planned` | dry run: spec and preview written, no artifact |

## Job folder

```
jobs/<job-id>/
  brief.json          the brief this project was built from
  learning.json       selected learning sources and the conventions they contributed
  project.json        per-section status, planner, provenance, panels, validation, online records
  validation.json     checks, warnings, what was not drawn
  spec.json           the composed drawing spec
  preview.svg         every panel, as it will be drawn
  result.dxf          artifact (or result.dgn with the V8i backend)
  sections/<id>/      section.json, spec.json, preview.svg
  online/             approval files for sections that need an online decision
  status.json         job status, same shape as a single job
```

## What this build can and cannot draw

| Can | Cannot |
|---|---|
| lines, rectangles, circles, polylines, text, symbol blocks | arcs, ellipses, splines, hatches, leaders, dimension entities |
| one sheet, many panels | multiple sheets in one DGN |
| layers by name | line weights, text styles, dimension styles |
| 2D | 3D, solids, B-rep |
| DXF R12 and SVG | DWG, PDF, IFC |
| composition by translation | scaling, rotation of a whole section, clipping |

A request that needs something on the right column fails with a clear message rather than an
approximation. Symbol blocks are expanded into plain geometry, which is what the V8i macro draws.

## Adding a planner or a backend

* A planner is a class with `name` and `plan(request)` returning `PlannerResult(raw=…, planner=…)`.
  Add it to `cadai/planner/__init__.py` and name it in `project.planners`.
* A backend is one module plus one registry line; see [backends.md](backends.md). Composition and
  validation do not change.
