# Windows worker

Runs jobs from a folder queue on the machine that has MicroStation V8i. One job at a time, because
V8i is one application instance.

```
queue/
  job.request.json     <- dropped by the API machine or by hand
  job.status.json      <- written by the worker
  done/  failed/       <- the request file moves here afterwards
```

Request file: same fields as `POST /api/jobs`.

```json
{"prompt": "مستطيل 100x60 في (0,0)", "units": "mm", "backend": "microstation_v8i", "title": "cover detail"}
```

Run:

```bat
run-worker.bat --once
run-worker.bat
```

The worker uses `config\cadai.config.json`; set `backend.default` to `microstation_v8i` on this
machine. Logs go to `logs\jobs.jsonl` and `logs\app.log`, plus each job folder.
