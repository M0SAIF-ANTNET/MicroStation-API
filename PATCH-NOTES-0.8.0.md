# cadai 0.8.0 - task control, a folder explorer, a real queue and routing

Seven things, one release.

## 1. Edit or new, and it says which
A request can continue an existing job: tick **Edit the open job instead of
starting a new one**, or send `base_job_id` to `POST /api/jobs`. The job records
`intent: "edit"` with the job it continues, or `"new"`, and every card says it in
words: "edit of job-..." or "new task". The base job is not modified.

## 2. Delete a task
`DELETE /api/jobs/<id>`, and a Delete button on the card. The job folder and
everything in it - artifact included - is removed, and the reply says how many
files went and whether an artifact was among them. A queued or running job is
refused: cancel it first, so nothing is deleted under a worker.

## 3. Folder explorer with drag and drop
A Files tab that shows the approved folders only: folders with their files
nested inside, expandable, with `..` to go up. Drag a file or folder onto another
folder to move it (`POST /api/tree/move`). Every path is resolved and checked
against its root, so `..` and symlinks cannot walk out; a cross-root move is
refused rather than half done; an existing name is never overwritten.

## 4. A queue that drains
Jobs already queue per resource. Waiting work now drains by **priority, then
arrival**, so a run he cares about can go ahead of one he does not. The rail
shows each waiting job's position and why it is waiting.

## 5. Big task, split, routed, and why
`POST /api/plan` (the **Plan and route this request** button) splits a request
into its sub-tasks and says which engine draws each one: **deterministic** (the
requirement executor, no model), **local model**, or **online**. The decision is
in `cadai/routing.route_section`, and the rule that overrides everything else is
there too: company-classified content is never routed online. When that blocks a
route the item says so - "company content never leaves this machine, so the
online route is refused here" - instead of leaving it to a document.

## 6. Company archive path
A field in Settings, Company archive. It is validated (the folder must exist and
sit inside an approved root) and saved to the archive state file, so the search
reads it without editing JSON by hand. A path in the config still wins.

## 7. The bundled demo fold is gone
The fold and its picker are removed from the page and from the script. The demo
folders still ship and `cadai.cli demo` still runs them for the tests, but the
page no longer offers them: his own approved folders and the requirement executor
are what it shows.

## Verified
- 400 unit and integration tests, including edit/new, delete (and the refusal to
  delete a running job), the explorer's path safety and no-overwrite rule, the
  routing table with company content blocked from online, and the archive path.
- 39 browser checks, including the demo fold being gone and the explorer present.
- The endpoints exercised end to end against a live server: tree roots, tree
  listing, a move, plan-and-route, archive status.

## Not verified
- Drag and drop was checked by the API and the DOM, not by a real mouse drag in a
  browser: the move endpoint and the handlers are tested, the gesture is not.
- The queue drains by priority in the pool; the order was not observed under a
  real multi-job load in a browser.
- Nothing about his V8i install, his Ollama, or a company database server changed
  in this release.
