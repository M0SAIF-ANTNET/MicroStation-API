# cadai 0.8.1

Unzip into a separate folder. From that folder, run `python -m cadai.cli serve` and open `http://127.0.0.1:8765/` (or the local URL printed by the server). Keep your old folder and its jobs if you need them. This ZIP does not contain your jobs, settings, or company database.

- Open a job's **sub-tasks** under its card to see each recorded requirement or project section, its state, and its actual planning route when known. If it was not run, the card says so. A suggested route is not a record of a provider call. The numbered requirements share their parent job's lifecycle; they are not separate queue entries.
- **Edit** on a finished job loads the saved request. **Run revision** saves a linked revision that leaves the original intact. Folder revisions use the original stored brief. Older projects and externally supplied specs without an editable request cannot be reconstructed automatically.
- **New task** in the top bar clears the edit context and opens a blank composer. It does not start a run until you click **Run**.

Company jobs still run offline. No new route sends a request online. The existing public/synthetic review and approval flow is unchanged.
