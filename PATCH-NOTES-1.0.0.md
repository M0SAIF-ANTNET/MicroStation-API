# Patch notes 1.0.0

Version 1.0.0 is the first build where the dashboard, the routing and the drawing engine
agree on one job: every screen below was driven in a real browser and every claim was
checked against the file the job wrote, not against the source code.

## What is new

### A model manager you can see
Settings > Models lists the local model tags this machine draws with. Add a tag, remove
one, ask the local server what it has installed, and probe a tag to see whether it answers
and whether the model is actually pulled. The first tag in the list is the one Auto reaches
for first; the rest are tried in order. The list is mirrored into the model field, so a job
always shows which tag it will use.

### Feedback that changes the next drawing
Every finished job now has "Rate this drawing": a rating, an optional note, and the two
settings that are worth turning into a rule, text height and layer. Saving writes a
structured rule into `learned-rules.json` for the project. That file is read before every
later job and merged into the same rule set the company standards use, so the rule is
applied by the drawing engine and the gate. It is not appended to a prompt as advice.

Settings > Rules lists the rules in force, with the job they came from, the rating, the
note, and a Delete button. Deleting a rule takes effect on the next job.

Only settings the engine enforces can be stored: minimum text height, default layer,
minimum line length, sheet required, allowed units. A rule for anything else is refused
with the reason, instead of being stored and quietly ignored.

### The drawing viewer
The viewer has the five controls that were asked for, and each was checked on a real
29-item job:

- zoom to the cursor with the wheel, 1:1 and Fit;
- click an element to select it; the panel shows its kind, its geometry in millimetres, its
  layer, and which request item and route drew it (`request item R1`);
- layer switches for geometry and text;
- a grid overlay with snapping, and a measure tool that reports the distance in millimetres
  between two snapped points;
- an element list that jumps to an element on the sheet.

### Real progress
The percentage is items done out of items total, so a 75-operation job reads 75 of 75 at the
end. A job with no items ramps on the steps that actually ran. The bar no longer sits at the
stage index.

### Text cleanup
Standing paragraphs are gone from the main screen. Controls say what they do in their own
label; the longer explanation sits behind a fold the user opens if they want it.

## Fixed in this version
- A label raised by a project minimum-text rule was rejected by the per-item check as
  "drawn at another height", which failed a third of a job that was actually drawn. The
  check now accepts a label at or above the height the brief asked for, and still fails one
  drawn smaller.
- The viewer's measure tool reported canvas coordinates instead of sheet coordinates. It now
  transforms against the content group, so a measure reads in the same millimetres the
  drawing is dimensioned in.

## Verified
- 441 tests pass (`python3 -m unittest discover -s tests -t .`).
- Browser runs: a numbered job drawn end to end; the viewer with 115 selectable elements,
  selection showing item and route, text layer off, a 230.0 mm measure, 1:1 at 325% with
  the grid on; the model manager adding two tags and listing installed models; feedback
  saved at 6 mm and the next drawing coming out with a 6 mm minimum label height; the rule
  listed as in force and then deleted.

## Limits, stated plainly
- A local model does not train. Feedback does not teach the model anything. It changes the
  rules the engine applies. The note text is stored with the rule for the record, but it is
  not read by anything: only the settings next to it are enforced.
- The rule file is per project, one file, and the newest value for a setting wins. There is
  no rule history and no per-drawing scope.
- Model tags are kept in the browser's local storage and mirrored into the request field.
  They are not written into the server config, so a different browser starts with no tags.
- The viewer's layer switches cover geometry and text. Dimensions and grid are separate
  toggles; there is no per-layer colour editing.
- Progress is honest about items, not about time: there is still no estimate of how long the
  rest of a job will take.
- Feedback is available on finished jobs. A job that failed has no rating control, because
  there is no drawing to judge.
