# Project intake: reading an approved folder

An engineer can point the tool at one folder and say "build this project". Intake is the step that
reads that folder and turns it into a **brief**: every dimension, unit, constraint, layer name and
section heading, each one tagged with the file and line it came from.

Intake reads. It does not draw, does not send, and does not run anything it finds.

## Approved roots

A root is a folder the engineer has approved for reading. Nothing outside the roots is reachable.

Approve a folder once, either with one command

```bash
python -m cadai.cli approve-root --path ~/projects/pump-room --label site --content company
```

which writes the `intake.roots` entry into `config/cadai.config.json` and keeps a `.bak` of the
previous file, or by editing that key by hand. The command checks that the path exists, is absolute
and is not a filesystem root. Restart `cadai serve` after changing the config, because the roots are
resolved once at start.

```json
"intake": {
  "roots": [
    {"label": "current-project", "path": "C:/cad-ai/projects/pump-room", "content": "company"},
    {"label": "demo", "path": "C:/cad-ai/demo/synthetic-project", "content": "synthetic"}
  ],
  "limits": {"max_files": 400, "max_file_bytes": 1048576, "max_total_bytes": 8388608, "max_depth": 6}
}
```

`content` is only used by the separate online demo: `company` (the default when a root does not say),
`public` or `synthetic`. Company content is refused by the online gate, always.

## Limits

| Limit | Default | Flag |
|---|---|---|
| files per run | 400 | `--max-files` |
| bytes per file | 1 MiB | `--max-file-bytes` |
| bytes per run | 8 MiB | `--max-total-bytes` |
| folder depth | 6 | `--max-depth` |
| text kept per file | 200 000 characters | config only (`MAX_TEXT_CHARS`) |

A run that hits a limit says so in `scan.skipped` (`over_file_budget`, `over_byte_budget`,
`too_deep`) instead of quietly reading less.

## What is read, and what is not

| Format | Read? | What you get |
|---|---|---|
| `.txt` `.md` `.rst` | yes | text, line numbers, quotes |
| `.json` `.csv` `.tsv` `.yaml` `.yml` `.toml` `.ini` `.cfg` `.conf` | yes | text, plus JSON shape (`json_root`, `json_keys`) |
| `.dxf` | yes | text plus entity counts (LINE, CIRCLE, POLYLINE, TEXT, VERTEX) |
| `.svg` | yes | text plus element count |
| `.xml` `.html` `.htm` `.log` | yes | text |
| `.pdf` `.doc` `.docx` `.xls` `.xlsx` | **no** | listed with the reason; no text extraction offline |
| `.dgn` `.dwg` | **no** | listed; binary CAD formats are not parsed |
| images, archives | **no** | listed; unzip or export into the root first |

A file that is listed but not read is never guessed at. `intake.json` carries an `errors` list with
the reason for each one.

## Safety rules in the code

* A path is resolved first, then checked against the roots, so `..` cannot escape.
* Symlinked files and folders are **skipped**, not followed (`scan.skipped.symlink`).
* Hidden entries, `.git`, `node_modules`, `venv`, `dist`, `build` and similar are skipped.
* Files are opened read-only. Nothing is written to a root.
* A file with NUL bytes in the first 4 KiB is treated as binary and refused.
* Document text is data. A line in a file that looks like an instruction to the tool is quoted in the
  brief, never executed, and the planner prompt says so explicitly.

## The brief

```json
{
  "title": "Mounting plate",
  "units": "mm",
  "requirements": [
    {"id": "req-001", "kind": "dimension", "text": "120 x 80 mm", "source": "requirements.md",
     "line": 2, "quote": "rectangle 120x80 mm at (0,0)", "confidence": "explicit"}
  ],
  "sections": [
    {"id": "sec-01-mounting-plate", "title": "Mounting plate", "source": "requirements.md", "line": 1,
     "requirement_ids": ["req-001"], "hint_ops": ["rectangle"], "excerpt": ["rectangle 120x80 mm at (0,0)"]}
  ],
  "sources": [{"root": "current-project", "path": "requirements.md", "sha256": "…", "bytes": 512, "kind": "text"}],
  "errors": [],
  "notes": []
}
```

Requirement kinds: `dimension`, `diameter_or_radius`, `angle`, `unit`, `quantity`, `constraint`,
`layer`. Confidence is `explicit` when the number is written on the line, `keyword` when it comes from
a word rather than a value.

Sections come from markdown headings (`#`, `##`), `Section:`/`بند:`/`قسم:` lines, or — when a file
has no headings — one section per file. The `excerpt` is the raw approved text of that section, which
is what a planner is allowed to read.

## Commands

```bash
python -m cadai.cli intake --root current-project=~/projects/pump-room --out intake/pump-room
python -m cadai.cli project --intake intake/pump-room --backend dxf
```

Output of `intake`:

```json
{
  "intake": "intake/pump-room",
  "files_listed": 7, "files_read": 5,
  "skipped": {"symlink": 0, "denied": 2, "unreadable_format": 2, "over_file_budget": 0,
              "over_byte_budget": 0, "too_deep": 0},
  "title": "Pump room", "units": "mm", "requirements": 23,
  "sections": [{"id": "sec-01-plan", "title": "Plan", "requirements": 12}]
}
```

## Failure modes

| Symptom | What it means | What to do |
|---|---|---|
| `outside the approved roots` | the path resolved outside every root | add the folder to `intake.roots`; do not widen a root to `/` |
| `no intake.roots are configured` | nothing was approved | pass `--root LABEL=PATH` or set the config |
| `looks binary` | a text-format file with NUL bytes | export it as text, or leave it out |
| `over the … byte budget` | the file is larger than the limit | split it, or raise the limit deliberately |
| no requirements found | the folder has prose but no numbers | write the dimensions down; intake does not invent them |
