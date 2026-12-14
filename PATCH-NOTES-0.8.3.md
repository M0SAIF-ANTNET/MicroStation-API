# cadai 0.8.3

Unzip into a new folder, run `python -m cadai.cli serve` there, and open the loopback URL it prints. Keep the old local folder if you need its jobs or settings. This ZIP has no job history or company database.

## A request with no coordinates is sent to the model by the app

The router asked one question: does the prompt contain a numbered item? That answers "can the requirement executor read this", and it says nothing about "is there any geometry here to draw". A prose request with no coordinate in it was handed to the parser that reads numbers.

- The first question is now whether the request states any geometry at all: a point `(x,y)` or a size `90x60`. A numbered request is unchanged: the requirement executor draws it, and an item it cannot read still stops the run and names the item. It never goes to a model.
- A request that is not numbered and states no geometry is tried once by the no-model parser. If that cannot read it, the app sends it to the local model itself and says so on the job card and in the step list. Nothing waits for a dropdown to be changed.
- With no model tag set there is nothing to send it to, so the job fails with the parser's own reason plus what to do: type a tag from `ollama list`, or give each item its geometry.
- The queue, the card and the run use one decision, so a job that goes to the model is queued for the model.

## A model plan that is not a drawing is refused instead of shown

A spec can validate and still not be a drawing: every element on one line, every label on top of another. That is what came back when the model was asked to lay out a sheet by itself, and the job reported success.

- Two checks now run on every model plan: labels drawn on top of each other, and the whole drawing squeezed into a band less than a tenth of its width.
- A plan that fails is fed back to the model once with the reason. If the second attempt fails too, the job fails with the count and the worst pair named, and nothing is written. `preview.svg` is not created.
- The requirement executor is not gated this way: a numbered brief is drawn exactly as written, and a dense sheet is not a wrong sheet.

## Every job shows its steps, whichever path drew it

- Jobs that drew from requirements list the requirements, as before.
- Jobs that went through a model used to show nothing. They now list the stages they actually ran, each with the route that ran it (No model, Local model, Online AI) and its own state, so a failed step is visible where it failed.
- Each step records the route it ran under, not the route the job ended on: the no-model try that could not read the request is shown as No model, and the routing line after it as Local model.

## A finished job's time stops

The card showed time since the job finished, so the number kept climbing after the run was over. It now shows how long the run took, from its start to its finish, and that number does not change.

## Verified

- 418 unit and integration tests pass, including 16 new ones for the routing decision, the geometry test and the layout gate.
- Browser check on the SVG backend: a prose request with the Planner dropdown on "No model" was drawn by the stub model in one call, the card said why, the step list showed four rows with the routes, the elapsed time was identical two ticks apart, and the 24-item numbered sheet still drew 24/24 with every row routed No model.
- A stub model returning ten stacked lines and ten piled labels was refused after two attempts with the reason on the card, and no artifact was written.

This is a drafting test. It is not a V8i/DGN run, not an engineering approval, and not a claim about how well a particular local model lays out a sheet: the model in these tests is a stub that returns fixed specs.
