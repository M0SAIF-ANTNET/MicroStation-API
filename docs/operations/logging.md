# Logging

Two files, both appended for the life of the installation:

| File | Format | Reader |
|---|---|---|
| `logs/jobs.jsonl` | one JSON object per line | scripts, the API, grep |
| `logs/app.log` | one human line per event | engineers |

Each job also gets its own copies: `jobs/<id>/events.jsonl` and `jobs/<id>/job.log`.

```json
{"ts":"2026-12-13T09:45:01.221Z","level":"info","stage":"validate","message":"plan accepted on attempt 1",
 "job":"job-20261213-094501-a1b2c3","data":{"operations":{"rectangle":1},"primitives":4}}
```

Stages: `startup`, `job`, `plan`, `validate`, `compiled`, `render`, `retrieval`, `http`, `api`, `worker`.

## What is deliberately not logged

The prompt is **not** written to the log by default. The log records its length and a truncated
SHA-256 so a job can still be matched to a request, without copying engineering descriptions into a
file that people tail and paste into tickets:

```json
{"stage":"plan","message":"request received","data":{"chars":74,"prompt_sha256":"9f2c...","note":"prompt text is not logged by default"}}
```

The full request stays in `jobs/<id>/request.json`, next to the drawing it produced, which is
already sensitive project data and is git-ignored.

Set `logging.include_content: true` (or `CADAI_LOG_CONTENT=1`) only on a machine where the logs
themselves are treated as project data.

## Rotation and size

`logs/jobs.jsonl` and `logs/app.log` rotate to `*.1` at `logging.max_bytes` (8 MB default). The job
folder is never rotated: it is the evidence for one drawing.

## Useful queries

```bash
grep '"level": "error"' logs/jobs.jsonl | tail -20
grep '"job": "job-20261213-094501-a1b2c3"' logs/jobs.jsonl
python -m cadai.cli search "غرفة طلمبات"      # searches drawings, not logs
```
