# When the local model answers HTTP 400

An HTTP 400 from the local model server arrives before the model runs. It is
the server refusing the request body, and the body is mostly the drawing
schema. Two server rules are easy to break, and both cost the whole request:

1. every `pattern` must be anchored with `^...$`;
2. every `pattern` must survive the server's regex-to-grammar step.

Rule 2 is the one that bit this project. A backslash-escaped hyphen inside a
character class is valid JSON Schema and valid Python `re`, and it fails the
grammar step:

```
^[A-Za-z0-9_.\- ]{1,32}$    ->  HTTP 400: failed to parse grammar:
                                grammar parser initialization failure
^[A-Za-z0-9_. -]{1,32}$     ->  accepted, same set of names
```

The hyphen goes last in the class, where it needs no escape. That is the only
difference, and it is pinned by
`tests/drawing-validation/test_ollama_schema.py::test_the_wire_patterns_are_the_grammar_safe_form`,
which also refuses any wire pattern containing a backslash.

## Reading a 400

```bash
python3 -m cadai.cli probe --model qwen2.5-coder:7b
```

The report names the schema, the installed models, and which profile the server
accepted:

```json
{
  "schema": {"patterns": 7, "anchored": true, "unanchored": [], "profiles": ["full", "plain"]},
  "model": "qwen2.5-coder:7b",
  "available_models": ["qwen2.5-coder:7b"],
  "model_installed": true,
  "profiles": [
    {"profile": "full", "accepted": false,
     "detail": "HTTP 400: {\"error\": \"failed to parse grammar: ...\"}"},
    {"profile": "plain", "accepted": true}
  ],
  "accepted_profile": "plain",
  "ok": true
}
```

`detail` is the server's own body, unchanged. The web page shows the same
report under **فحص الموديل المحلي**, so an engineer does not need a terminal to
see why a request was refused.

To compare the two pattern forms directly against the server, without touching
any file:

```bash
python3 demo/probe_ollama_schema.py --model qwen2.5-coder:7b
```

## The plain profile

`cadai.specification.schema(profile="plain")` describes the same drawing with
the keywords a schema-to-grammar step can refuse removed: no `pattern`, `const`
written as a one-value `enum`, `exclusiveMinimum` written as `minimum`, no
`$schema` or `title`. The planner tries the full profile first and retries once
with the plain profile when the server answers 400. The profile that worked is
recorded in the job notes and reused for the rest of the process.

Validation does not move with the profile. Every reply is still checked by
`LAYER_RE`, `SYMBOL_RE` and the numeric rules in `cadai/specification.py`, so
the plain profile cannot let an out-of-rule layer name or a zero width through.
It only changes what the model is shown.

## What the error message must not say

The adapter used to catch `URLError`, which `HTTPError` subclasses, and replace
the whole thing with "Check that Ollama is running locally". The server's body
was discarded and the advice was wrong. A refused request now reports:

```
the local model refused the request. full schema: HTTP 400: {...};
plain schema: HTTP 400: {...}. That text is the server's own reason.
```

A server that is genuinely not there still says so, with the connection error.
