# Company knowledge: retrieval, not training

The first version answers "how does this office draw this?" by **retrieving similar approved
drawings** and showing them to the planner as context. No model is trained or fine-tuned.

| | Retrieval (what this does) | Fine-tuning (not in v1) |
|---|---|---|
| Data leaves the machine | no | no, if done locally |
| Needs a GPU | no | yes |
| Engineer can see why | yes: the job log lists the drawings used | no |
| Improves with new jobs | immediately, next request | only after a training run |
| Risk of silent style drift | low, examples are visible | higher |

Fine-tuning is a later option if retrieval is not enough. It would need a curated, approved set of
drawings, a local training machine, and a way to review model changes; none of that is in this repo.

## Store adapters

| URL | Adapter | Use |
|---|---|---|
| `data/projects.sqlite3` | SQLite + FTS5 | default local index, one file, no server |
| `dir://<path>` | one JSON file per project | a mounted company share several engineers read |
| `memory://` | in-memory | tests and demos |
| `http://`, `https://`, `s3://`, `gs://`, `ftp://`, `smb://` | refused | offline only: mount the share instead |

Hook up a company DMS by implementing `ProjectStore` (`index`, `search`, `get`, `stats`) and adding
its scheme to `open_store`. Keep the interface: the pipeline only needs `search(query, limit)`.

## What gets indexed

* Every successful job: prompt, spec, backend, units (written automatically).
* Curated historical projects: JSON files with `id`, `title`, `prompt`, `spec`, `tags`.
  `backend/retrieval/fixtures/historical_projects/` has three synthetic examples.

```bash
python -m cadai.cli ingest --fixtures backend/retrieval/fixtures/historical_projects
python -m cadai.cli ingest --jobs
python -m cadai.cli search "غرفة طلمبات"
```

## Retrieval in a job

The planner receives up to `planner.retrieval_results` (default 2) similar drawings, summarised as
operations. The prompt says explicitly that they are for conventions only, never for dimensions, and
`status.json` records `context_used` with the ids, so an engineer can check what influenced a result.

Company data never leaves the machine: the index is a local file or a mounted share.
