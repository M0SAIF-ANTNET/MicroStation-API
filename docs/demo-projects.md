# The six bundled demo projects

`demo/projects/<name>/` holds a small synthetic folder and an `expected.json`
next to it. `expected.json` is reserved metadata: the intake scanner skips that
name, so the expectation never becomes drawing input.

| Folder | Content | Validates | Expected |
|---|---|---|---|
| `01-plate-basic` | public | local success: rectangle, circles, text, composition, artifact | `succeeded` |
| `02-arcs-and-semicircles` | public | real arcs and a closed half circle; then the V8i engine limit | `succeeded` on SVG/DXF, `failed` on V8i with `engine_unsupported` |
| `03-missing-dimensions` | public | a bracket with no dimension at all | `partial`; the bracket is `missing_input` / `needs_input` |
| `04-company-offline` | company | the offline boundary with a provider configured | `partial`; the prose section is `stop` / `content_private` |
| `05-public-demo-review` | public | routing, exact payload, digest approval, one stub send, apply | `partial` in company mode; `offer_online` in public demo |
| `06-arabic-drawing` | public | Arabic requirements and Arabic text on the drawing | `succeeded` |

## Picking one

```bash
python3 -m cadai.cli demo --list
python3 -m cadai.cli demo --project 01-plate-basic --backend dxf
```

The dashboard lists the same folders in its rail; `شغّل` runs one and loads the
job. `python3 demo/run_dashboard_demo.py` runs `05-public-demo-review` through
the whole review-and-send flow with a stub transport: no network, no key, no
real provider.

## What each run proves

* local successes: 01, 02 (SVG/DXF), 06;
* constrained or blocked: 02 on V8i (engine), 03 (missing input), 04 (company);
* public-demo review and routing: 05, with the stub only.
