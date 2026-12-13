# Engineer web page

Static, dependency-free page served by the local API (`python -m cadai.cli serve`). No build step, no
CDN, no external font or script: everything loads from `127.0.0.1`.

* Write a request in Arabic or English, pick units, backend and planner.
* `ارسم` runs the job; `معاينة فقط` plans without drawing.
* Shows the preview SVG, the drawing JSON, the job log, and the download link for the artifact.
* Searches the local historical drawings.

The page is a thin client over `docs/api-contracts/api.md`.
