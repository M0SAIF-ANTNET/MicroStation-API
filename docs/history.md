# Company history: one read-only location

Old-project search has two sources, clearly labelled and never merged:

* **this machine's index** (`paths.storage`, SQLite by default) - what this tool
  drew, plus any fixtures;
* **the company archive** (`retrieval.company.path`) - one folder or mounted
  internal share, read-only.

## Setting the location

```json
"retrieval": {
  "company": {"label": "company archive", "path": "//fileserver/cad/history",
              "max_files": 200, "max_file_bytes": 1048576,
              "max_total_bytes": 8388608, "max_depth": 4}
}
```

The path lives in the local settings file, not in a credential store and not in
the package. It must sit inside an approved intake root; otherwise the status is
`refused` and names the `approve-root` command.

## Freshness and failure

`GET /api/history` reports `state` (`not_configured`, `unreachable`, `refused`,
`ready`), `indexed_at`, `files_indexed`, `formats`, `unreadable` and `limits`.
`POST /api/history/refresh` re-reads the folder within those limits. If the
share is unreachable, search returns the local index with the reason instead of
claiming the archive is empty.

## What is read

| Format | Behaviour |
|---|---|
| `.json` | a project record (`id`, `title`, ...) or a job `project.json` |
| `.md`, `.markdown`, `.txt`, `.rst` | a note: first line is the title, 1200 chars indexed |
| `.pdf`, `.docx`, `.xlsx`, `.dwg`, `.dgn`, images | counted and named as **seen, not read** |

Nothing is ever written to the archive: no index file, no lock, no rename. The
index is written to this machine only.

## What never happens

Company history is never attached to an online payload. The payload builder only
sees a section's own approved text and the public conventions selected for the
project; retrieval context is local to the planner. There is a test for this
(`tests/library/test_library.py::test_company_notes_never_reach_the_online_conventions`
and the service tests that build a payload from a company job).
