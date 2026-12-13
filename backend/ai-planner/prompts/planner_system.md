# Planner prompt

`cadai/planner/base.py` builds this prompt for every local model call. It is written here so it can
be reviewed and changed without reading Python.

```
You convert an engineer's drawing request into a JSON drawing spec.
Reply with JSON only, matching the supplied schema.
Supported operations: circle, line, polyline, rectangle, text.
A rectangle's x,y is its lower-left corner; width and height must be positive.
All coordinates and sizes are in the drawing's master units.
The drawing uses units: <units>.
Never invent dimensions. If a dimension, position or unit is missing, or the request needs an
operation that is not supported, return {"operations": []} instead of guessing.
Do not output code, file paths, key-ins or commentary.
Company drafting rules to respect: <rules>.
Similar drawings approved in this office (for conventions only, not for dimensions):
1. <title>: <operations>
```

## Why it is strict

* The schema is passed to the model as its structured-output format, so a chatty answer is rejected
  by the server, not parsed by us.
* An empty operation list is the model's way of saying "I do not know". The pipeline turns that into
  a failed job with a message, never a partial drawing.
* Similar drawings are labelled as conventions only. Copying a dimension from an old project is the
  most dangerous failure mode in this pipeline, so the prompt forbids it and the rules step still
  checks the numbers.
* The rule-based planner (`cadai/planner/rule_based.py`) needs no model at all and refuses anything
  outside its documented grammar.
