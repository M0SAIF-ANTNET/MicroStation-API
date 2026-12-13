# Engineering rules

Rules are JSON so a lead engineer can tighten standards without touching code:
`backend/engineering-knowledge/rules/default_rules.json`, or any path set in `paths.rules`.

```json
{
  "version": 1,
  "units_allowed": ["mm", "cm", "m", "in", "ft", "unitless"],
  "default_layer": "0",
  "layer_by_kind": { "text": "ANNOTATION" },
  "min_text_height_mm": 2.0,
  "min_line_length_mm": 0.01,
  "max_operations": 500,
  "require_sheet": false,
  "require_units": false
}
```

| Key | Effect | Blocks a job? |
|---|---|---|
| `units_allowed` | only these units may be drawn | yes |
| `require_units` | `unitless` is refused | yes |
| `require_sheet` | a sheet size must be present | yes |
| `max_operations` | upper bound on spec size | yes |
| `min_line_length_mm` | shortest acceptable line, converted to drawing units | yes |
| `default_layer` | layer for operations that name none | no (fills) |
| `layer_by_kind` | layer per operation kind, e.g. text on `ANNOTATION` | no (fills) |
| `min_text_height_mm` | text smaller than this is raised, with a warning | no (raises + warns) |

Every job records the rule outcome in `status.json` under `rules`, including the exact list of
applied changes and warnings, so an engineer can see what the office rules changed.

Notes:

* Rules run after validation and before geometry, so nothing is drawn from a spec that breaks a
  blocking rule.
* Units are never converted. If the seed is in millimetres, the job declares `mm`; the rules check
  the declaration, they do not rescale the drawing.
* Keep the file under version control next to the code so rule changes are reviewable.
