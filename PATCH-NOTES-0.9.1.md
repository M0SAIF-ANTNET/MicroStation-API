# cadai 0.9.1

Unzip into a new folder, run `python -m cadai.cli serve` there, and open the loopback URL it prints. Keep the old local folder if you need its jobs or settings. This ZIP has no job history or company database.

## A model plan that is not the sheet you asked for is refused

Reported: an A1 request, planner on Local model, and the job reported success with a sheet of 810 x 110 mm. A strip of stacked lines and text rows is not an A1 sheet, and the gate let it through because its only size test was "is it thinner than a tenth of its width".

Three checks now run on every model plan, before anything is written:

- **The page must be the page that was asked for.** The request names the sheet ("شيت A1", "A1", A2, A3, A4) or the job carries one. A plan that declares 810 x 110 mm for an A1 request, or whose drawing comes out at a different size, is refused with both numbers in the reason.
- **Every element must sit on that page.** An element outside the page bounds is named by count, and the overall size is not blamed for it.
- **The drawing must use the sheet.** A plan that declares A1 and then draws in a corner, using less than a quarter of the page's width or height, is refused as a strip.

Any of these is fed back to the model once with the specific reason, so it has a chance to repair itself. If the second attempt fails, the job fails with that reason on the card and **no artifact is written**: no `preview.svg`, nothing to export. Auto is exempt from the sheet check, because its sheet comes from items that were each checked against their own numbers or their own reserved area.

## A failed job no longer shows a stage percentage

A job that failed while planning used to sit at 25% on its card, which reads like progress. A failed job with nothing written now shows 0% and "failed: nothing was written"; a failure after the artifact existed shows 100% and says so.

## Verified

- 432 tests pass, 5 new for the sheet checks: an A1 request answered with 810 x 110, an element off the page, a declared A1 page filled in one corner, a real A1 layout passing, and the sheet being read from the request or the job.
- Browser, on this build: the same prose request with a stub returning an 810 mm strip was refused after two attempts, the card carried "the request asks for a 841 x 594 mm sheet", the canvas stayed empty and the export line said nothing to export. The good model job, the 24-item numbered sheet (24/24, every row No model) and the pile-of-lines refusal all still pass.
- The curve and demo suites pass unchanged, so arcs and the demo projects are not affected by reading compiled geometry instead of raw operations.

## Limits

- The sheet size is read from the request text (A0 to A4) or from the job. A request that names a custom size only in prose is not parsed; set the sheet on the job instead.
- The "uses the sheet" test measures the drawing's own extent, so a plan that draws a full-sheet border and then a tiny detail in one corner passes it.
- Still no V8i/DGN run and no engineering sign-off.
