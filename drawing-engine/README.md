# Drawing engine

The engine is `cadai/geometry.py`, `cadai/layout.py`, `cadai/symbols.py`, with annotation rules in
`cadai/knowledge.py`.
This folder holds the data the engine consumes.

| Folder | Contents |
|---|---|
| `geometry/` | reserved: geometry helpers and fixtures |
| `specification/` | reserved: exported JSON Schema copies for other tools |
| `annotations/` | reserved: text and dimension conventions |
| `layout/` | reserved: sheet templates |
| `symbols/library/` | symbol blocks as JSON, expanded to lines/circles/polylines/text |

## Symbol library format

```json
{"name": "basic", "symbols": {
  "column_300": {"description": "300 x 300 column",
    "geometry": [{"kind": "rectangle", "x": -150, "y": -150, "width": 300, "height": 300},
                 {"kind": "line", "x1": -150, "y1": -150, "x2": 150, "y2": 150}]}}}
```

An operation `{"op": "symbol", "name": "column_300", "x": 1000, "y": 2000, "scale": 1, "rotation": 0}`
is expanded before drawing, so every backend sees plain primitives and needs no block support.

The engine never scales the drawing to fit a sheet: dimensions are load-bearing. The job pipeline does
not move geometry either, because an engineer's coordinates are the drawing. `layout.place_on_sheet()`
exists for callers that explicitly want the drawing moved to the sheet margin (translation only), and a
drawing that does not fit is reported as a warning by the rules step.
