# Patch notes 1.0.3

The two failed jobs he ran on 1.0.2 were three design faults, not three bugs.
Both of his prompts are now fixtures in the test suite, verbatim.

## 1. A prose brief was split into thirteen little drawings

His substation brief describes ONE drawing. The app read it clause by clause and
made thirteen model items out of it, then gave each one a cell of a fixed grid
and asked for a drawing that would fit a cell. Every one was too small, so every
one failed.

A brief with no numbered items is now one structure request for the whole sheet.
The model answers what the drawing contains and how the parts connect, once; the
app lays the whole answer out across the drawing area. Numbered requests keep the
per-item routing, because those really are a list of separate things.

What that produces on his brief: one sub-task row, one model call, and a sheet
with the 15 elements he described laid out across the page in flow order.

## 2. The sheet's own blocks are drawn by code

His brief asks for a title block, a notes block, a north arrow, a unit card, a
dimension line and a border. None of that needs a model: where a title block goes
is a convention. The app now draws those itself, from the brief's own words, and
reserves the top and bottom bands of the sheet for them. The diagram gets one
clean rectangle in between, so no line can cross the title block, which is what
he asked for in the brief.

Anything the brief did not give is left blank: the title block says "DWG -" and
"REV -" rather than a number that was invented.

## 3. Area is allocated by what each item needs

The fixed grid is gone. Each item's need is measured from its own words - the
elements it names, the counts it gives, a doubling for "each", a bonus for a
plan or a schematic - and the sheet is cut into small cells that each item grows
across until it holds its share. A pump-house schematic now claims roughly a
third of an A1 sheet instead of one cell.

Regions grow as rectangles, so two items' areas cannot overlap, and each region
is trimmed back from the request's own items (title block, notes, unit card).

The same run of his mixed prompt, with a twelve-element answer from the model:
7 items from their own numbers, 3 schematics each in its own large area, no
overlapping labels, 10 of 10 drawn.

## 4. Labels are fitted to their box

A long label in a narrow box was drawn at a fixed 6 mm and spilled over its
neighbour. Twelve of those on one sheet is the "12 label(s) are drawn on top of
each other" he saw, and it rejected the whole drawing. A label is now sized to
its box and split at a space before it is allowed to run over.

A model item that would still make the sheet unreadable is now the item that
fails, with the reason - not the whole sheet.

## 5. A partial sheet is written, not thrown away

A job that draws some of its items writes the sheet it has, marks itself
`partial`, puts the counts on the card ("partial sheet written, 5 of 13 items
drawn"), names every failed item with its reason, and names the file
`<job>-partial.svg`. Writing nothing is now only for a sheet with nothing on it.

## 6. Items that state coordinates are read in more shapes

The reader now accepts the forms that were being classed as prose: coordinates
without brackets ("line from 10,20 to 100,120"), a size after the point
("rectangle at (10, 20), 100 x 50"), "circle radius 25 at (100,100)", "circle at
(100,100) r 25", a dash between two points, and the Arabic circle
("دائرة نصف قطرها 25 عند (100,100)").

An item that still cannot be read now says what was left over instead of
"unparseable": `not stated as geometry (arc r 50 at ... from 0 to 90)`.

`scripts/diagnose_parse.py <prompt.txt>` prints, per item, what was read, what
was left over and why the item is or is not drawable. `--battery` runs 25 known
coordinate forms.

## Also fixed

- A model item that returned a dimension or an arc was failed with "0 element(s)
  outside the area reserved for this item": the position check knew only lines,
  boxes, circles, polylines and text. Every kind the engine draws now answers it,
  and the message names the kinds it actually found.
- Two boxes that touch in the layout produced a zero-length connector, which the
  gate called nonsense and rejected.

## What still cannot be drawn

- An arc, ellipse, spline, hatch, fillet or chamfer clause is not read by the
  requirement reader; it goes to the model and, for a 7B, usually fails with the
  leftover text named.
- A model answer is a block diagram of what it was asked about, not a drafting
  convention: busbars come out as boxes in flow order, not as horizontal bars.
  The layout is the app's; the elements and their connections are the model's.
- Everything above was checked against a scripted model. Whether his 7B returns
  a structure that parses is still the first thing to look at on a real run.
