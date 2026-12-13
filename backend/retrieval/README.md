# Retrieval

Code: `cadai/retrieval/`. Design notes and the retrieval-vs-fine-tuning distinction:
`docs/retrieval.md`.

* `fixtures/historical_projects/` - three synthetic "old projects" (no company data).
* Default store: `data/projects.sqlite3` (FTS5).
* Shared folder: `dir://<mounted share>` writes one JSON file per project.
* Remote URLs are refused by design.

```bash
python -m cadai.cli ingest --fixtures backend/retrieval/fixtures/historical_projects
python -m cadai.cli search "manhole cover"
```
