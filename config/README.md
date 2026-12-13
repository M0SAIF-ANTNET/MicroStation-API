# Configuration

Copy `cadai.config.example.json` to `cadai.config.json` (git-ignored) and edit:

| Key | Meaning |
|---|---|
| `paths.jobs`, `paths.logs` | where job folders and logs live |
| `paths.storage` | historical store: `data/projects.sqlite3`, `dir://<share>`, or `memory://` |
| `paths.seed` | blank 2D V8 DGN used as the drawing seed |
| `paths.rules` | company rules JSON |
| `paths.symbols` | symbol library files |
| `network.allow_outbound` | `false` by default; leave it false |
| `network.local_model` | loopback host/port of the local model |
| `planner.default` | `rule_based`, `ollama` or `openai_compatible` |
| `backend.default` | `svg`, `dxf` or `microstation_v8i` |
| `backend.microstation_v8i.*` | `ustation.exe`, `CadBridge.mvba`, timeout |
| `logging.include_content` | `false`: prompts are hashed, not logged |
| `api.host`, `api.port` | loopback by default |

Environment overrides: `CADAI_ALLOW_NETWORK`, `CADAI_JOBS`, `CADAI_LOGS`, `CADAI_STORAGE`,
`CADAI_SEED`, `CADAI_LOG_CONTENT`.
