# cadai 0.6.0 - what changed, in plain words

This is one complete package, not a patch on top of 0.5.0.

## The dashboard is English and left to right
Every control, label, empty state, hint and error in the page is English, and the
page is `dir="ltr"`. Arabic is still a first-class *input*: type a prompt in Arabic
and it is drawn, with its Arabic label on the sheet. There is no Arabic interface
and no language toggle.

## The first screen is the request, not an empty viewer
Opening the page shows the request box and the read-only folder control, plus a
compact strip of recent jobs. The drawing workspace (sections, canvas, exports)
appears when you submit a run or open an existing job. `Workspace` / `Start` in the
header switches between them at any time.

## One composer: a prompt and folders in the same job
Choose one or more approved folders (read-only) and/or type a prompt, then press
Run. The folders supply the requirements; the prompt becomes its own instruction
section of the same job. The two are never merged into one text, the prompt section
has no source so it can never be classified as public content, and if the same
relative file differs between two folders both are reported instead of one being
picked for you.

## Timeouts say what actually happened
`the local model did not answer (timed out). Check that Ollama is running locally.`
was wrong twice: the server *had* taken the request, and the remedy is not
"start Ollama". A read timeout is now its own failure with its own routing reason:
it names the model, the deadline and the time waited, says a slow run is not proof
the service is down, and points at the three real remedies (raise the deadline,
smaller model, folder project so each section gets its own call). The model
deadline is configurable per request from the page (`planner.timeout` still
applies), and a connection failure still says the service is missing.

## Long projects lose nothing silently
- More headings than the intake allows: each heading left out of the brief is
  named, with the reason, in the brief, the job status, `project.json` and the page.
- More sections than a run allows: the same, per section, and the run is reported
  `partial` rather than `succeeded`.
- A section whose text is longer than one model call can carry: the section records
  that it was shortened, the page shows it, and the run is reported `partial` rather
  than `succeeded`, because a shortened section is not a complete one.
- The split is written to `split.json`: stable section ids, per-section status and a
  spec digest, plus `layout.shared_coordinates: false` and `scaled: false`, so it is
  clear the sheet is a layout of panels and not one merged coordinate model.

## Parallel work is visible
Each scarce resource has its own queue and its own workers (2 local, 1 local model,
1 MicroStation V8i by default, configurable in `api.limits` and clamped to 1-8).
A backlog of local-model jobs can no longer block a local drawing - that was a real
bug: every job used to take a thread before it took its slot. A queued job says
which resource it waits for and how many jobs are ahead. The page polls every job,
not just the selected one, and each row shows state, elapsed time, queue reason and
a progress bar.

## Scrolling
The start view is an ordinary scrolling page: on a short window you can reach the
Run button and the folds below it (verified by scrolling in the browser). In the
workspace each column scrolls inside itself - the jobs rail, and the Draw panel so
its lower controls are reachable - instead of the page hiding the overflow.

## Progress is measured, never invented
A queued job shows "waiting" and no percentage. A running project shows sections
finished out of sections planned (for example 3/5), then composing, then writing the
artifact. 100% is only shown once the artifact is on disk. A dry run says "plan
only, no artifact". A failure keeps the last real milestone and says it stopped.

## Exports
The toolbar has one Export group: SVG and DXF are files of this drawing (DXF is
built from the drawing's own spec, DXF R12); PNG is the browser rasterising the same
sheet at 2x. No DGN is written by this build, and a unitless drawing says on the page
that its size is a printing convention.

PDF is offered, and it prints the drawing. Two things were wrong, and both are
fixed:

1. The SVG's viewBox had a negative origin (the drawing's y axis points up), and
   Chrome paints nothing for that in print. The renderer now translates the
   drawing into a box that starts at 0,0.
2. The print page was exactly the drawing's size. A page whose content box equals
   the drawing prints an empty sheet: measured blank at 184x124, 184.5x124.5 and
   185x125 mm, and only the drawing appeared once the paper was larger. The paper
   is now the sheet plus a 2 mm drawing margin and 2 mm of paper slack, so the
   drawing still prints at 1:1 and the page states that.

`python3 scripts/verify_pdf.py` prints a real PDF, renders page one back to pixels
and fails if the page is blank (it counts dark pixels inside the page, not just the
page size). It currently reports 7252 dark pixels on a 180x120 mm sheet at
533x363 pt, and the rendered page shows the frame, the label, the circle and the
diagonal.

## More providers, still no arbitrary URL
The provider catalog now has seven fixed destinations - OpenAI, OpenRouter, Groq,
xAI, DeepSeek, Cerebras, Fireworks - each with the chat-completions endpoint and
docs link from the provider's own documentation, the structured-output mode this
build sends for it (`json_schema` or `json_object`), and any example model ids that
were read from those docs. There is still no URL field anywhere. No provider has
been called from this build: there is no account and no key, and company mode
refuses every send. Model ids change; take the current one from the provider's list.

## One boundary tightened
A section with no source at all is now company content. Before, an unsourced
section (such as a typed prompt) was classified public, which is not a classification
anything should have made on its own.
