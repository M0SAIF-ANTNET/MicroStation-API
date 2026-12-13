# Backends: adding another CAD program

The pipeline speaks primitives, not CAD APIs. A backend receives:

```json
{"kind": "line", "x1": 0, "y1": 0, "x2": 100, "y2": 0, "layer": "STRUCTURE"}
{"kind": "circle", "cx": 50, "cy": 30, "radius": 10, "layer": "STRUCTURE"}
{"kind": "polyline", "points": [[0,0],[10,0],[10,10]], "closed": false, "layer": "PIPING"}
{"kind": "text", "x": 5, "y": 70, "value": "COVER", "height": 5, "rotation": 0, "layer": "ANNOTATION"}
```

and returns an `Artifact(path, kind, mime, details)`.

## Contract

```python
class Backend:
    name: str
    capabilities: frozenset[str]        # subset of {"line","circle","polyline","text"}
    requires: dict                      # what a human must install
    def render(self, context: RenderContext) -> Artifact: ...
```

Rules for a new backend:

1. **Declare capabilities honestly.** The pipeline refuses a spec the backend cannot draw instead of
   dropping elements.
2. **Never overwrite the source drawing.** Copy a seed, draw on the copy.
3. **Verify before returning.** Reopen what you wrote and compare against the plan; return an error
   instead of a partial file.
4. **Write receipts.** A machine-readable confirmation in the job folder is what makes a job
   auditable.
5. **No network.** A backend that needs a licence server is a company IT decision, documented here.

## Register it

```python
# cadai/backends/__init__.py
BACKEND_NAMES = ("svg", "dxf", "microstation_v8i", "autocad")
if key == "autocad":
    from .autocad import AutoCADBackend
    return AutoCADBackend(...)
```

Then add it to `describe_backends()` so the API and the web page show it.

## Existing backends

| Backend | Draws | Needs | Verifies |
|---|---|---|---|
| `svg` | all | nothing | preview only (no CAD geometry) |
| `dxf` | all | nothing | entity counts |
| `microstation_v8i` | all (unrotated text only) | Windows, V8i, `CadBridge.mvba`, blank 2D seed | receipts + read-only re-read of counts and bounds |

## Sketch for AutoCAD / BricsCAD / ZWCAD

`dxf` already covers these for output. A native backend would:

* copy a seed `.dwg` and drive the app through its COM API (Windows) or a script,
* draw from the same primitives,
* reopen the saved file and compare entity counts and extents,
* write the same kind of receipts.

Nothing in the planner, rules, geometry, retrieval or logging changes.
