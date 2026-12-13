# Learning from open-source projects: conventions, not code

The request was to let the tool learn from open-source CAD projects and to choose which sources it
learns from. Three mechanisms exist, and none of them trains a model or copies source code.

| Mechanism | What it does | Where |
|---|---|---|
| Curated catalog | real projects with licence, URL and short "what to learn" notes | `cadai/learning/catalog.json` |
| Conventions in context | selected entries add dimension-free notes to the planner prompt | `cadai/learning/__init__.py` |
| Retrieval of past work | finished jobs and curated fixtures become similar-drawing context | `cadai/retrieval/` |

The distinction matters. Retrieval shows the planner examples of the office's own drawings. The
catalog shows general CAD conventions (how DXF sections are ordered, what a 2D primitive set looks
like). Neither changes model weights, and neither leaves the machine.

## The catalog

Ships with the tool, works offline. Licences and URLs were checked on **2026-12-13**:

| Id | Project | Licence | What it is used for |
|---|---|---|---|
| `ezdxf` | https://github.com/mozman/ezdxf | MIT | DXF entity and layer semantics, writer ordering, unknown-tag preservation |
| `librecad` | https://github.com/LibreCAD/LibreCAD | GPL-2.0 | the primitive set a 2D CAD program stores; DXF/DWG import |
| `freecad` | https://github.com/FreeCAD/FreeCAD | LGPL-2.1 | parametric features, document model, workbench split |
| `openscad` | https://github.com/openscad/openscad | GPL-2.0 (CGAL linking exception) | script-to-geometry pipeline, deterministic builds |
| `cadquery` | https://github.com/CadQuery/cadquery | Apache-2.0 | fluent API over a kernel, workplanes, export paths |
| `occt` | https://github.com/Open-Cascade-SAS/OCCT | LGPL-2.1 | B-rep geometry, tolerances, kernel/format boundary |
| `svg2` | https://www.w3.org/TR/SVG2/ | W3C document licence | viewBox and user units, stroke semantics for the preview |
| `ezdxf-docs` | https://ezdxf.mozman.at/ | MIT | DXF tag structure, safe entities, text in older versions |

Notes are one line each, about conventions. They never contain a dimension, because a dimension must
come from the engineer's files.

## Choosing sources

```bash
python -m cadai.cli learn --query "dxf layers"            # ranked suggestions
python -m cadai.cli learn --tags                          # every tag
python -m cadai.cli project --intake intake/pump-room --learning ezdxf,svg2
```

The selection is recorded in `jobs/<job-id>/learning.json`:

```json
{
  "reason": "selected for this project",
  "sources": [{"id": "ezdxf", "name": "ezdxf", "url": "https://github.com/mozman/ezdxf",
               "license": "MIT", "learn": ["…"], "tags": ["dxf", "…"]}],
  "conventions": ["ezdxf (MIT): DXF entity and layer semantics, and what changes between R12 and later versions"]
}
```

So an engineer can always see which general conventions influenced a drawing.

## Adding a source

Edit `cadai/learning/catalog.json` and keep the shape: `id`, `name`, `url` (https), `license`,
`kind`, `language`, `learn` (one line per note), `tags`. Read the project's own licence file before
you add it, and write down what you actually checked. `tests/learning/test_catalog.py` enforces the
required fields and the https rule.

Do not paste source code into this repository. The catalog is a reading list, not a vendor drop.

## Fetching a source over the network

Off by default and owned by the separate online demo. A fetch is one curated URL, on an allowed host,
after one exact request is approved by digest. See [online-provider.md](online-provider.md). The
result carries the URL, SHA-256 and fetch time so a note can be traced to what was actually read.
