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
| GET | `/api/jobs/{id}/sections/{section}/preview` | one section's `preview.svg` from a project run |
| GET | `/api/knowledge/search?q=...&limit=3` | search historical drawings |
| POST | `/api/knowledge/index` | index a fixtures folder inside the project |
| GET | `/api/model/probe?model=...&timeout=45` | schema and local model check, with the server's own refusal text |
| GET | `/api/project/roots` | approved `intake.roots`, limits, planners |
| POST | `/api/project/intake` | read an approved folder into a traced brief |
| POST | `/api/project/run` | run that brief as a project |
| GET | `/api/learning?q=...&tag=...` | curated open-source catalog (`tags=1` lists tags) |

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

Operations: `line`, `rectangle`, `circle`, `polyline`, `text`, `symbol`, `arc`, `semicircle`,
`slot`, `bolt_circle`, `rounded_rectangle`, `dimension`. An `arc` carries `cx`, `cy`, `radius`,
`start_deg`, `end_deg`, optional `direction` (`ccw`/`cw`) and a required `closed`: `closed: true`
draws the chord as well, which is what makes a closed half circle different from an open one. A
whole turn is refused (`use the circle operation`), and a `dimension` prints the distance between
its two points unless it is given its own `value`.

## Errors

```json
{"error": "unknown job fields: bogus"}
```

Status codes: `400` bad body, `401` wrong token, `403` path or offline policy, `404` unknown job,
`413` body over 512 KB, `422` job failed, `500` unexpected.

## Reading an approved folder and running it

```http
POST /api/project/intake
Content-Type: application/json

{"path": "/home/shin/projects/pump-room"}
```

The path must resolve inside a folder listed under `intake.roots`. Anything else is `403`, and a
server with no configured roots answers `409` with the config key to add. The reply reports the
files listed and read, the requirements, and the sections, plus the intake folder it wrote under
`jobs/`:

```json
{
  "intake": "jobs/intake-20261213-141500",
  "files_listed": 12, "files_read": 9, "requirements": 41,
  "sections": [{"id": "sec-01-mounting-plate", "title": "Mounting plate", "requirements": 6}],
  "errors": [], "notes": []
}
```

```http
POST /api/project/run
Content-Type: application/json

{"intake": "jobs/intake-20261213-141500", "planners": ["rule_based"], "dry_run": false}
```

Only a brief this server wrote into the jobs folder can be run (`403` otherwise). `planners` accepts
`rule_based` and `ollama`. The online provider is not reachable from the page: a request naming
`online_sections`, `openai_compatible` or `online` is refused with `403`, because that path needs one
exact payload reviewed and approved with `cadai online --digest`. The reply is the project status
object: `state` is `succeeded`, `partial` (some section could not be drawn, and says why), `planned`
for a dry run, or `failed`, with `sections`, `validation` and `preview`.

## Checking the local model

```http
GET /api/model/probe?model=qwen2.5-coder:7b
```

Returns the schema pattern check, the installed models, and one entry per schema profile with the
server's own text when a profile was refused. `accepted_profile` names the profile that worked. A
server that is not running answers `200` with `ok: false` and the connection error; the endpoint
never fails the page.
