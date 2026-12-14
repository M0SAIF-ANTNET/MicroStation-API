# cadai 0.9.0

Unzip into a new folder, run `python -m cadai.cli serve` there, and open the loopback URL it prints. Keep the old local folder if you need its jobs or settings. This ZIP has no job history or company database.

## Auto: the app routes each item, and says why

The Planner list now starts with **Auto (per item)**. You no longer choose between no model and a model per request.

- Each item is read on its own. An item whose clauses state their own geometry is drawn from those numbers by the requirement executor and never reaches a model.
- An item that states an intention rather than geometry goes to a local model. Every such item is asked for operations that stay inside one reserved area of the sheet, so several of them can be drawn at once without drawing over each other.
- An item a model draws outside its reserved area is refused, not merged, and the row says so.
- The online route is refused inside the routing decision: company content never leaves the machine, and the refusal is recorded rather than attempted.
- Every item keeps a row on the job card: what it was, which route drew it, which model, and whether it was drawn, failed or needs input.

## More than one model at once

- The Local model tag field takes a comma-separated list: `qwen2.5-coder:7b, llama3.1:8b`.
- The items that need a model are split across the tags in order, so the work is not all on one model. Each row names the model that drew that item.
- The results are collected into one spec, on one sheet, rendered once. One job, one artifact.

## What is verified

- 427 tests pass, 9 new for Auto: item splitting, the geometry test per item, reserved areas that do not overlap, an element outside its area being refused, two models sharing three items in order, and a job through the manager.
- Browser, on this build: a six-item request with Auto and two tags produced six rows (three No model, three Local model), the models were asked in order qwen2.5-coder:7b, llama3.1:8b, qwen2.5-coder:7b, the sheet was A1 841 x 594, and one artifact was written.
- 0.8.3 behaviour is unchanged: the 24-item numbered sheet still draws 24/24 with every row routed No model, a prose request with no geometry still goes to the model by itself, and a model plan that is a pile of lines is still refused.

## Limits

- The models in these tests are stubs that return fixed specs. This proves the routing, the split, the reserved areas and the card; it does not prove how well a particular local model draws an item.
- The reserved areas are a grid over the sheet. A model's drawing can still be wrong inside its area; the gate only refuses a pile of lines, and the row tells you the model drew it.
- Items that state geometry keep their own coordinates, which can fall inside a reserved area. Nothing is moved or clipped silently.
- Still no V8i/DGN run and no engineering sign-off.
