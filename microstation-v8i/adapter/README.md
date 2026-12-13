# V8i adapter

The Python side of the V8i backend lives in `cadai/backends/microstation_v8i.py`. This folder holds
notes for the Windows workstation.

## What the adapter does

1. Checks `ustation.exe`, `CadBridge.mvba` and the blank 2D seed exist, and that paths are plain
   ASCII.
2. Copies the seed to `jobs/<id>/work.dgn` (the seed is never opened for writing).
3. Writes `plan.dat` (UTF-16, so Arabic text survives) and `startup.txt`.
4. Runs `ustation.exe work.dgn -Sstartup.txt`, which loads the macro, draws, saves, and exits.
5. Checks `status.txt` and that `work.dgn` changed.
6. Runs a second pass with `-R` and `startup-verify.txt`, then checks `verified.txt` (counts and
   bounding box) against the plan.
7. Creates `result.dgn` with an exclusive open, so an existing file is never replaced.

## Receipts

| File | Written by | Format |
|---|---|---|
| `status.txt` | macro, AUTO | `OK,<token>,<element count>` |
| `verified.txt` | macro, VERIFY | `OK,<token>,<lines>,<linestrings>,<circles>,<texts>,<minx>,<miny>,<maxx>,<maxy>` |
| `error.txt` | macro, on failure | `ERROR,<token>,<description>` |

## Known limits in v1

* Unrotated text only; the backend refuses rotated text rather than drawing it wrong.
* Element count and bounding box are compared, not every vertex. That catches most silent failures,
  not all of them.
* `EXIT` in the startup script depends on autosave being enabled; if V8i stops at a save prompt the
  job times out and no `result.dgn` is issued.
