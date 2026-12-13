# The dashboard: one drawing workspace, settings tucked away

`python -m cadai.cli serve` opens `http://127.0.0.1:8765/`. The page is served
by the same loopback process that does the work; it has no build step and no
dependencies.

## Layout

* **Rail (right):** bundled demo projects, the sections of the current project,
  and recent jobs. Each section shows a state dot and the routing reason.
* **Stage (centre):** the drawing. The SVG is fitted with its own viewBox, so a
  window resize never loses the sheet. Zoom with the wheel or the `+`/`−`
  buttons (10%–2000%), pan by dragging, `ملاءمة` resets, `اللوحة كاملة` shows the
  composed sheet instead of one section.
* **Inspector (left):** three tabs. `رسم` is the request form and the approved
  folder flow. `القسم` is the selected section: status, planner, routing reason,
  and the inline online action. `السجل` is the job log.
* **Settings dialog:** provider, company archive, and reference library. These
  are not part of the drawing flow on purpose.

The canvas is a **preview**, labelled `معاينة للقراءة فقط`. Nothing on it is an
editable handle: the editable things are the request, the units, the backend,
and the project folder. No button on the page is decorative; every one calls an
endpoint in this document.

## Cross-origin defence

The API answers only on its own loopback address and enforces, in order:

1. `Host` must be `127.0.0.1:<port>`, `localhost:<port>` or `[::1]:<port>`.
2. `Sec-Fetch-Site`, when present, must be `same-origin` or `none`.
3. `Origin`, when present, must match this server.
4. Every POST body must be `application/json` (a cross-site form cannot send it,
   and a cross-site fetch with it needs a preflight).
5. `/api/provider`, `/api/online/*`, `/api/library*`, `/api/history/refresh` and
   `/api/demo/run` also require `X-Cadai-Csrf: 1`.
6. No CORS header is ever emitted, and `OPTIONS` answers `405`.
7. Every response carries `X-Frame-Options: DENY`, a `frame-ancestors 'none'`
   CSP, `Referrer-Policy: no-referrer` and `nosniff`.

## Provider settings

The provider is chosen from a fixed catalog (`cadai/online/catalog.py`); the base
URL and host come from the catalog, never from the page. There is no field
anywhere that accepts a destination.

The key is typed into a password field and posted once over loopback. It lives
in `ProviderSession` in the server process's memory: not in the config, not in a
job folder, not in a log line, not in a response, not in a payload. Restarting
the server forgets it. Persistence is deliberately not implemented.

A key is not permission: a send also needs `online.mode = public_demo`, the host
in `online.allowed_hosts`, outbound networking allowed for that host, public or
synthetic content, and one approved digest.

## Parallel jobs

`POST /api/jobs?async=1` and `POST /api/project/run?async=1` return a queued
job; the page polls it. `cadai/executor.py` runs up to `api.max_workers` jobs at
once with per-resource limits: two local drawings, one local model, one
MicroStation V8i. A queued job says which resource it is waiting for. Every job
has its own folder, status, spec, preview and artifact. Sends are never
parallel: the online service serialises them and one approval buys one send.
