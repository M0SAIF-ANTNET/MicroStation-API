# cadai 0.7.0 - no deadline, a drawing that comes out the same every time, and the two connections he asked for

Four things in one release, because they are one project now.

## 1. The deadline is gone

A run has no time limit. `planner.timeout` is 0 by default and 0 means "wait for
the model however long the task takes": the request is sent with no read timeout,
so a slow model is waited for instead of failed.

A timer was never the right way out of a run that will not finish. There is an
explicit **Cancel run** button next to the job's status, and `POST
/api/jobs/<id>/cancel` behind it. What a cancel does, exactly:

* a **queued** job leaves the queue immediately; the slot it would have taken is
  never taken, and the card says "cancelled before it started; nothing was drawn";
* a **running** job stops at its next stage. A model call already in flight has to
  return first, and the page says so rather than pretending it stopped instantly;
* the slot is released when the work returns, so a cancelled run cannot hold the
  queue;
* the artifact state is stated, not implied: "cancelled after the artifact was
  written" or "cancelled before any artifact was written".

A deadline above 0 still works if he ever wants one bounded run; it is opt-in.

## 2. The twelve-item request is drawn by the code, not by the model

This is the change that answers "every time I run item five it comes out the same
way wrong". A 7B model gets absolute coordinates right and loses anything
relative: a label on a dimension, three lines below a text, a vertical from a
centre to a header. Asking it more carefully did not fix it.

So for an enumerated request it is not asked at all. `cadai/requirements.py`
extracts the requirements (R1, R2, ...) with their own numbers, and
`requirements.build()` draws each one from its type and parameters. The planner
reports itself as `requirement_executor`, and every operation carries the
requirement id it satisfies, so coverage is a set comparison.

The same prompt now produces the same 20 operations on any machine, with or
without Ollama. Measured on the twelve-item pump station request: 11 of 12 items
verified, 0 missing, 1 needs input - item 12 asks for three note lines and gives
no text for them, so nothing is invented and the job says which item and what to
add. Previously the same request produced a sheet missing two items, one drawn
wrong, and a job card that said succeeded.

A model is still used for the one thing it is good for: an item the executor
cannot read (prose, no numbers) sends the request to the planner as before, and
that plan still goes through the audit and the one bounded repair round.

## 3. Company database, ready and off until he fills it in

`cadai/db.py`, with `python3 -m cadai.cli db status | test | query --sql "..."` and
`/api/db/status`, `/api/db/test`, `/api/db/query`.

* **Off by default.** With no `database` block, every call says exactly what to
  add and where.
* **Read only.** Only `SELECT` and `WITH`; anything that could write, attach a
  file or run a procedure is refused before a connection opens, and the
  connection is opened read-only where the driver allows it (SQLite `mode=ro`, a
  read-only transaction on Postgres/MySQL).
* **Local.** SQLite is a file. A server host must be loopback or listed by the
  engineer in `database.allow_hosts`, and that list is fed into the same offline
  audit hook that blocks every other connection. There is no default that reaches
  the network, and no telemetry anywhere in this package.
* **No credentials in the config.** The config holds environment variable *names*;
  the values come from the machine's environment. A report never prints a
  credential - there is a test that sets one and looks for it.
* **Bounded.** Statement timeout and row cap, both configurable; the reply says
  when it was truncated.

Verified against a real SQLite file end to end: create, configure, test, query,
cap the rows, refuse writes, refuse a second statement, refuse an unlisted host.

## 4. V8i, ready to connect, honest about what is not verified

`python3 -m cadai.cli v8i --probe` and `/api/v8i` report, without guessing:

* the three values V8i needs (`exe`, `mvba`, `seed`), which exist and which are
  missing;
* what works today with no V8i installed: the plan file, the startup script, the
  seed copy (the seed is never opened for writing), the launch command, and the
  receipts protocol exercised against a fake station;
* what needs his install: running `ustation.exe`, drawing and saving `work.dgn`,
  the read-back pass;
* what stays unverified here: the real DGN bytes, the VBA module on his build,
  a receipt matching a real file.

No DGN is claimed without a real run. The backend only hands back `result.dgn`
when the draw receipt and the read-back receipt both agree with the plan.

## What is verified, and how

- 389 unit and integration tests, including the requirement executor, the audit,
  the repair round, cancel, no-deadline, the database connector and the V8i
  readiness report.
- `scripts/verify_items.py`: the sheet printed to PDF, rendered back, and checked
  in pixels - drop lines vertical at both pump centres, no diagonal left, the
  "600" label on its dimension, then OCR reading PANEL, NOTES:, PUMP STATION
  P-06, 600 and SHEET 1 OF 1 off the page.
- `scripts/e2e_dashboard.py`: the dashboard in a real browser.
- The database connector against a real SQLite file; the SQLite driver is the
  standard library.

## What is not verified, and not claimed

- **qwen on his machine.** The executor removes the model from the drawing path,
  so the 12-item sheet no longer depends on it. What is not tested here is his
  exact Ollama build and model tag: no model call was made in this build. The
  first run on his machine is the proof.
- **Item 12.** It stays undrawn until the request names the three note lines.
  The job says so on the card instead of inventing text on an engineering sheet.
- **Postgres and MySQL.** The connector is written and the read-only rules are
  tested, but no server was available here: the connection path is unverified.
- **V8i.** Nothing was run against a licensed install. No DGN was produced.
- `docs/dashboard.md` and `README-AR.md` still describe 0.5.0.
