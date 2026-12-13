# Offline deployment

Three separate things are easy to confuse. Keep them separate when you hand this to IT.

## 1. What the code enforces

| Control | Where | Effect |
|---|---|---|
| Deny-by-default egress | `cadai/netguard.py` | an audit hook refuses `socket.connect` and DNS lookups for any non-loopback host; the CLI, API and worker install it at startup |
| Loopback-only model | `planner/ollama.py`, `planner/openai_compat.py` | endpoint must be loopback, proxies ignored, redirects refused, response size capped |
| No cloud models | `planner/ollama.py` | model tags ending in `-cloud` / containing `:cloud` are refused |
| No online fallback | `planner/pipeline.py`, `jobs.py` | if the local model is unreachable the job fails; there is no remote planner to fall back to |
| Local-only storage | `retrieval/store.py` | `http://`, `https://`, `s3://`, `gs://`, `ftp://`, `smb://` storage URLs raise `OfflineViolation`; only local paths, mounted shares and SQLite are accepted |
| Loopback-only API | `api/server.py` | binds `127.0.0.1`; a non-loopback bind needs `api.allow_remote` **and** `api.token` |
| No dependencies | `pyproject.toml` | no runtime packages: nothing to phone home, nothing to update |
| No telemetry or update checks | everywhere | there is no analytics, crash reporting, licence check or version ping in the code |
| Prompt text out of logs | `cadai/jobs.py`, `runlog.py` | logs carry length + hash, not the text, unless explicitly enabled |
| Read-only intake | `cadai/intake/policy.py` | approved roots only; symlinks skipped; hidden and vendor folders skipped; per-file and per-run byte budgets; nothing is written to a root |
| No online fallback for projects | `cadai/project/runner.py` | a section that no offline planner can draw is reported unsupported; the online path is a separate, approved step |
| Online demo off by default | `cadai/online/policy.py` | `online.mode` is `disabled`; enabling it needs an https allow-list, public/synthetic content and one approved payload digest |
| Keys never stored | `cadai/online/policy.py` | the key is read from the environment variable named in `api_key_env` at send time; it is never written to a job, a log or a payload |
| Fail closed on V8i | `backends/microstation_v8i.py` | no receipt, no saved file, or a read-back mismatch means no `result.dgn` |

`python -m cadai.cli selftest` proves the egress block on the machine you run it on: it attempts one
outbound connection and reports `outbound_blocked: true`.

## 2. What company IT must own

The code cannot control other processes, the OS, or the network.

1. **Windows Firewall egress rules** for the workstation: block all outbound except loopback and the
   internal licence server. Do not rely on the Python guard alone.
2. **MicroStation V8i licensing.** V8i commonly uses SELECTserver; confirm with Bentley/your admin
   whether the install needs a LAN licence server, and allow only that host. This is a real network
   dependency of V8i, not of this pipeline.
3. **Local model server settings.** If Ollama is used, disable cloud features in its settings
   (`disable_ollama_cloud` / `OLLAMA_NO_CLOUD=1`) and restart it. The pipeline refuses cloud model
   tags, but the server itself must be configured offline.
4. **DNS and proxy.** No proxy environment variables; no internet DNS on the CAD station.
5. **Removable media and shares.** DGN files are project data: decide how they move.
6. **Accounts.** Run the pipeline under a dedicated Windows account with access to the seed, the job
   folder and the company share only.
7. **Any online demo is a separate decision.** Company mode needs nothing here: it is offline. If a
   team wants the public/synthetic demo, that is a written decision about which host is allowed, and
   the key lives in the environment of the process that sends, not in the repository.
8. **Log and job retention.** `jobs/` and `logs/` are project data; set retention and backup policy.

## 3. What is still untested

* Compiling and running the VBA module on a real V8i build.
* Drawing, saving, `EXIT` behaviour, and the read-only verification pass in V8i.
* Level creation (`AddNewLevel`) and Arabic text placement inside a DGN.
* The pipeline running on a genuinely air-gapped Windows machine end to end.
* A real local model answering the planner prompt.
* A live call to an online provider (the gate and approval flow are tested with an injected transport).
* Reading PDF, DOCX or DWG files: those formats are refused on purpose.

Until those are done on your machine, treat the deployment as a pilot: the first ten drawings should
be checked by an engineer against the requested dimensions.

## Suggested pilot checklist

```powershell
python -m cadai.cli doctor          # paths, rules, store, seed, V8i files
python -m cadai.cli selftest        # svg + dxf + egress block, no CAD needed
python -m cadai.cli run --prompt "rectangle 100x60 at (0,0)" --units mm --backend microstation_v8i
```

Then open `jobs\<id>\result.dgn` in V8i and measure the rectangle. Keep the seed blank and separate
from production files.
