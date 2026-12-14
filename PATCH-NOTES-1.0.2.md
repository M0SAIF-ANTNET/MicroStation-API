# Patch notes 1.0.2

Four things he reported on 1.0.1, all real, all fixed here. Every claim below was
checked in a browser on the archive as shipped, with a stub local model standing
in for Ollama; the suite is 459 tests.

## 1. The mixed prompt hung at "Reading numbered requirements (no model)"

Three faults, not one.

**The parse did not read his labels.** An item like
`3) sheet title "PUMP HOUSE - LAYOUT AND SCHEMATIC" height 10 at (20,558)` is a
label with its own height and its own point, but the reader only recognised a
label that began with the word `text`. So items 2, 3 and 7 (all with exact
coordinates) were classed as prose and sent to the model, and only items 1, 4, 5
and 6 were drawn from their numbers. A quoted label followed by `height N at
(x,y)` is now read as a label wherever it appears in the item. On his mixed
prompt the split is now 7 items from their own numbers, 3 to the model.

**The card kept a label for work that was over.** The stage said "Reading
numbered requirements (no model)" while the model was being asked, for the whole
wait. The planner now says when it moves on, and the card shows
"item 8 of 10: asking qwen2.5-coder:7b for its structure (1 of 3 model item(s))"
and moves on again for each one.

**Nothing bounded the model phase.** `planner.timeout` is 0 on purpose (a
drawing run waits for the model), so the three structure calls had no deadline at
all. The model phase of a mixed request now has its own limits:
`planner.structure_timeout` (150 s per item) and `planner.structure_budget`
(480 s for the phase). A model that misses them loses its own items with the
reason, and the sheet still ships with everything the numbers drew. A deadline
typed on the request (the timeout field in Draw) covers this phase too.

On his prompt: 0.6 s with the stub, 7 items drawn from their numbers, 3 asked,
3 model calls. With a model that never answers, the job ends in 4 s at
`partial`, 7 of 10 drawn, each missing item named with "the local model did not
finish within 2s" or "the budget for model items ran out".

## 2. The counters read 18 of 10 items and 167%

Two counters were added together in the progress callback, so a job with nine
items drawn reported eighteen, and the percentage was never clamped. The count
now reports items processed out of items, clamped to the total, and the
percentage to 95% until the artifact exists. Checked on a job whose status was
sampled every 20 ms for its whole run: `done` never passed `total`, no percentage
passed 100, and the finished card reads 10 of 10.

## 3. "Rate this drawing" opened but could not be typed into

The panel survived the rebuild; the field inside it did not. The job list is
rebuilt on every poll (1.2 s) and a rebuild replaces every input in it, so the
cursor was thrown out of the note field between keystrokes. The list now leaves
the card alone while the cursor is in one of its fields, and what he typed is
kept per job, so a rebuild after he clicks away puts it back. Checked by typing a
29-character note in three bursts with at least one poll between each: the text
arrived whole, the panel stayed open, and Save listed the rule in Settings >
Rules and raised the next drawing's 2 mm label to 4 mm.

## 4. Dimension and point feedback while selecting

With Snap on, the pointer now says where it is: a crosshair on the snapped point,
a readout at the bottom left of the sheet (`snap (560.0, 250.0) mm  from
(330.0, 390.0)  dx 230.0 dy -140.0  269.3 mm`), a dashed rubber band from the
last click, and a dimension line with its distance left on the sheet for each
pair of clicks. Clear removes the points and the dimensions; Measure is
unchanged. Checked at 931% zoom.

## Also found and fixed while testing these

- **Selecting an element could do nothing.** The pan handler captures the
  pointer on press, so the click that follows arrives with the canvas as its
  target rather than the line under the cursor. Selection now asks the document
  what is at that point. Without this, clicking a line selected nothing.
- **A rejected plan could leave a job stuck at running.** The retry after a
  rejected plan called the auto planner with a keyword it did not accept; that
  error escaped the job's own handler, so the status stayed `running` and the
  queue slot was never released. The auto planner now accepts the retry
  signature, the pipeline does not retry a planner that reads the request itself
  (one attempt, then the per-item reasons), and any unexpected error is written
  into the job status as a failure instead of being swallowed.
- **Model items could be placed on top of the request's own items.** The reserved
  areas were a plain grid. They now avoid the boxes the request already fixed, so
  a schematic does not land on the notes column.

## What this does not prove

- The model answers in these checks come from a stub, not from his 7B. Whether
  his model's structure reply parses on his machine is still the thing to look at
  first on a real run; if it does not, each item says so and names the model.
- Selection in the browser check used a dispatched click on the element: a
  pointer click in this headless build is retargeted to the canvas by the pan
  handler and does not resolve to the element. The selection path itself is the
  same one his click uses.
- The model phase limits are new defaults. 150 s per item and 480 s for the
  phase are guesses about his machine, not measurements; both are in the config
  file.
