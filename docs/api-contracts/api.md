# Local HTTP API

Binds `127.0.0.1:8765` by default. Non-loopback binding is refused unless `api.allow_remote` and
`api.token` are both set, in which case requests need `X-Cadai-Token`.

| Method | Path | Purpose |
|---|---|---|
| GET | `/` | engineer web page (`apps/web-platform/`) |
| GET | `/api/health` | version, network policy, backends, store |
| GET | `/api/config` | effective config, units, planners, network policy |
| GET | `/api/schema` | JSON Schema for the drawing spec |
| POST | `/api/jobs` | run a job (prompt or spec) |
| GET | `/api/jobs?limit=20` | recent jobs |
| GET | `/api/jobs/{id}` | `status.json` for one job |
| GET | `/api/jobs/{id}/preview` | `preview.svg` |
| GET | `/api/jobs/{id}/artifact` | the drawing file (`result.dgn`, `result.dxf`, `preview.svg`) |
| GET | `/api/jobs/{id}/log?limit=80` | job events |
| GET | `/api/knowledge/search?q=...&limit=3` | search historical drawings |
| POST | `/api/knowledge/index` | index a fixtures folder inside the project |

## Run a job

```http
POST /api/jobs
Content-Type: application/json

{
  "prompt": "مستطيل 100x60 في (0,0) ونص \"COVER\" عند (5,70)",
  "units": "mm",
  "backend": "microstation_v8i",
  "planner": "rule_based",
  "title": "cover detail",
  "dry_run": false
}
```

Response is the job status object:

```json
{
  "job_id": "job-20261213-114501-a1b2c3",
  "state": "succeeded",
  "stage": "done",
  "backend": "microstation_v8i",
  "planner": "rule_based",
  "artifact": {"name": "result.dgn", "bytes": 1814528, "sha256": "...", "kind": "dgn"},
  "spec_summary": {"operations": {"rectangle": 1, "text": 1}, "op_count": 2, "units": "mm"},
  "rules": {"ok": true, "errors": [], "warnings": [], "applied": ["..."]},
  "error": null
}
```

HTTP status is `200` for `succeeded`/`planned`, `422` when the job ran and failed, `400` for a bad
request body.

## Supplied spec instead of a prompt

```json
{"spec": {"units": "mm", "operations": [{"op": "circle", "cx": 0, "cy": 0, "radius": 25}]},
 "backend": "svg"}
```

## Errors

```json
{"error": "unknown job fields: bogus"}
```

Status codes: `400` bad body, `401` wrong token, `403` path or offline policy, `404` unknown job,
`413` body over 512 KB, `422` job failed, `500` unexpected.
