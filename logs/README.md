# Logs

`jobs.jsonl` (machine) and `app.log` (human) are appended continuously. Per-job copies live in
`jobs/<id>/`. Prompts are not written to logs by default; see `docs/operations/logging.md`.

These files are runtime output and are git-ignored.
