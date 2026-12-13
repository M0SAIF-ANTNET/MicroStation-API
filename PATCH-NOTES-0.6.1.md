# cadai 0.6.1 - every requested item, or the job says which one is missing

The report behind this build: a twelve-item pump station prompt ran on 0.6.0 and
the job said **succeeded, 100%, artifact written**. Two of the twelve items were
not on the sheet (the "600" on the dimension, the note lines under NOTES:) and
one was drawn wrong (the pump-centre drop lines came out diagonal to the
header's ends). Nothing in the tool compared the drawing to the request.

## What changed

**1. Requirements before planning.** `cadai/requirements.py` turns an enumerated
request into atomic requirements with stable ids (R1, R2, ...), each carrying its
own numbers: a rectangle's size and corner, a circle's radius and centres, a
line's two points, a text's value, height and position, a dimension's endpoints
and its label. A requirement may reference an earlier one instead of repeating a
derived coordinate: the note lines are "below R15", not "at y = 52".

**2. The plan references the requirements.** An operation may carry
`"requirement": "R5"`. When any operation does, coverage is a set comparison: a
requirement with no operation is missing, full stop. When none does (an older
spec, a planner that ignored the instruction), each requirement is matched by
geometry and the report says `mode: matched` - a plan that never declared its
ids is not presented as a checked one.

**3. Per-requirement geometric assertions.** Not "looks right": a segment with
those two endpoints within 0.01 mm; `dx == 0` for a vertical drop line, with the
line that reaches the header reported as diagonal when it is not vertical; the
label's box touching the dimension line it measures; a circle count at a radius;
a text at its stated height and baseline. `cadai/requirements.py` holds them, and
each one appears by name in `coverage.json`.

**4. Derived coordinates are computed once, in the executor.** A planner is told
not to compute them: it writes `"ref": "R15", "dy": -8` and `resolve_raw()`
turns that into an absolute position before validation. The arithmetic is the
same every time, and a 7B model never has to do it.

**5. One bounded repair round.** Where the request itself fixes the geometry, a
dropped detail is put back deterministically before delivery: the vertical drop
line at each pump centre (the diagonal that was there is replaced, not kept
beside it) and the dimension's stated number. What the request does not fix is
never invented - the three note lines have no text in the request, so they stay
undrawn and the job says exactly that.

**6. The run stops calling itself complete.** Any failed assertion makes the job
`partial`, not `succeeded`: the card shows `items 11/12 drawn: #12 not drawn`,
the status bar shows `requested: 11/12 drawn - 1 not drawn`, `coverage.json`
names every requirement with its assertions, and the progress label says
"artifact written, 1 requested item(s) not drawn". The artifact is still written
and still exported; it is just not described as complete.

**7. The page is read back as a second opinion.** `scripts/verify_items.py`
prints the sheet to a PDF, renders the page, derives a millimetre-to-pixel map
from the 600x400 border, and checks the sheet where each item has to be: ink
along the drop-line corridor at x=120 and x=300, no ink where the diagonal used
to be, ink in the dimension label's box, and the texts still present. It then
OCRs the page and flags any required string it cannot read. OCR is a flag, never
the gate.

## Verified

- `scripts/verify_items.py`: the three defects are gone in pixels, not in a
  report - drop lines vertical at both centres (17 of 17 sampled rows have ink),
  no diagonal at (90,230) or (360,230), the "600" label present, NOTES: and the
  pumps still drawn; OCR reads PANEL, NOTES:, PUMP STATION P-06, 600 and
  SHEET 1 OF 1 off the page.
- `scripts/shot_coverage.py`: the dashboard shows the partial job with the
  named item, in a real browser.
- 374 unit and integration tests, including the audit, the repair, the declared
  ids, the ref/offset resolution and the job state.
- `scripts/e2e_dashboard.py`: 38 of 38 checks, including no JavaScript errors.

## Still not done, and not claimed

- The rule-based parser still refuses an enumerated prompt it cannot read
  clause by clause (it says which clauses). The requirement layer checks the
  drawing, it does not make the offline parser understand new phrasing.
- Only three repair forms exist. A requirement this build cannot repair is
  named as missing, not guessed at.
- A plan that declares no ids is matched by geometry; that is a check, not
  proof that the operation the matcher found is the one the model meant.
- No real Ollama run and no provider call in this build: the model output used
  in the tests is a fixture recorded from the reported run.
- `docs/dashboard.md` and `README-AR.md` still describe 0.5.0.
