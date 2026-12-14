# Patch notes 1.0.1

Two failures he hit on 1.0.0, both real, both fixed here.

## Auto could not see the model tag on screen
The tag in the Draw field was sent with the job, but Auto only looked at the model list in the server config, so a job with `qwen2.5-coder:7b` on screen failed with "no model tag is set". Auto now takes the tag the request carries first and falls back to the configured list, and the browser sends the tag the field shows even after a form reset has cleared the field.

## A prose request was not on the structure path
A prose brief with a model tag was still handed to a planner that asks the model for coordinates. A 7B model cannot place anything, so it produced a flat 920 x 192 mm plan and the gate rejected it twice with "the plan is not a usable drawing". Routing now sends every prose request with a model tag to Auto, whichever planner is selected (including Ollama), so the model is asked what the elements are and what connects to what, and the app computes the placement. Numbered requests keep their old path.

## "Rate this drawing" closed itself
The panel's open state was lost when the job list re-rendered on its next poll. The open state is now remembered per job, so a rebuild leaves the panel open while he types.

## Run vs Run revision
The Run button now says in its tooltip which it is: a fresh run that reuses nothing from an earlier job, or a revision of a named job. A revision is only sent when Edit was pressed.

## Add local AI on the main screen
A button next to the model tag field, one press, opens the model list with the add field focused. Added tags appear immediately with their role and the first one is what Auto reaches for.

## The four viewer controls: checked, they do work
Driven in a browser on a 75-operation job: Grid toggles the grid rectangle on and off (the button's own state follows); Snap toggles snapping, and a measurement taken with it off reads 241.7 mm where with it on the same two clicks snap to 10 mm steps; Measure arms the tool (button shows on) and two clicks report "241.7 mm from (183, 334.7) to (410.2, 252.1)" on the sheet; Clear empties the measurement. What was missing is feedback that he can see before using them, and Clear leaves Measure armed, which reads as "nothing happened". I tried adding a crosshair cursor and disarming on Clear, and the change broke the measure tool in testing, so I reverted it rather than ship it.

## The drawing went soft when he zoomed in
Zoom was a CSS `transform: scale()` on the sheet, so Chrome rasterised the drawing once at 100% and stretched those pixels. That is a bitmap zoom of a vector drawing, and it is why lines and text blurred. Zoom now resizes the drawing itself: the sheet lays out at 900 px at Fit, 2700 px at 300% and 7200 px at 800%, so the browser redraws the vectors at every level. Checked at 300%: a measurement still reads the same sheet millimetres (100.0 mm between two points 100 mm apart), because the viewer reads its coordinates from the live transform.

Verified: 443 tests pass. Two tests that asserted the old coordinate path now assert the structure path instead: a prose job with a scripted model that answers with a structure draws and lists its steps as drawn; a model that cannot answer fails with "no item could be drawn" and writes no preview.

Limits: this is checked against a scripted model in the suite and the routing table, not against a real 7B on his machine. The first thing to look at on a real run is whether the model's structure reply parses; if it does not, the card will say so per item and name the model.
