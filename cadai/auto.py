"""Auto: the app picks the planner for each item, and more than one model shares the work.

The engineer used to choose the route: No model, or one model. That put the
decision in the wrong place. An item that states its own geometry has an exact
answer and must never be guessed at; an item that states an intention needs a
model. Which of the two an item is can be read from the item itself.

So the route is decided per item:

* an item whose clauses the requirement executor can draw is drawn from its own
  numbers, and never reaches a model;
* an item that states no drawable geometry goes to a local model, inside an area
  of the sheet reserved for it, so several models can work at once without
  drawing over each other;
* the online route is refused inside the decision. Company content does not
  leave the machine, and a refusal is recorded rather than attempted.

The results are collected into one spec, on one sheet, and rendered once. Every
item keeps a row: what it was, which route drew it, which model, and what
happened.
"""
from __future__ import annotations

import math
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Sequence

from .geometry import bbox
from .layout_check import problems as layout_problems
from .sheet import diagram_area, furniture
from .structure import StructureError, ask as ask_structure, layout as layout_structure
from .planner.base import PlannerCancelled
from .planner.base import PlanRequest, PlannerError, PlannerResult
from .requirements import build, extract, split_items, states_geometry

NAME = "auto"
DRAWABLE = ("rectangle", "circles", "line", "polyline", "text", "dimension", "vertical_drop")
ONLINE_REFUSED = ("company mode: the online route is refused inside the routing decision, so company "
                  "content never leaves the machine")
SHEET_FALLBACK = {"width": 841.0, "height": 594.0, "margin": 0.0}
REGION_PAD = 6.0
CLAUSE_SPLIT = re.compile(r"(?<=[.؟!،;])\s+|\n+")
SENTENCE = re.compile(r"^.{12,}$")


def items_of(prompt: str) -> list[dict]:
    """The request as items: the numbered lines, or the sentences of a prose brief."""
    numbered = split_items(prompt)
    if numbered:
        return [{"index": row["index"], "text": row["text"]} for row in numbered]
    rows: list[dict] = []
    for chunk in CLAUSE_SPLIT.split(prompt or ""):
        text = " ".join(chunk.split())
        if SENTENCE.match(text):
            rows.append({"index": len(rows) + 1, "text": text})
    if not rows and (prompt or "").strip():
        rows.append({"index": 1, "text": " ".join(prompt.split())})
    return rows


def drawable_ops(text: str, index: int) -> tuple[list[dict], str]:
    """The operations an item states itself, or the reason it cannot be read."""
    requirements = extract(f"{index}) {text}")
    if not requirements:
        return [], "no numbered clause to read"
    hard = [req for req in requirements if req.kind not in DRAWABLE]
    if hard:
        first = hard[0]
        detail = first.params.get("remaining") or first.kind
        return [], f"not stated as geometry ({detail})"[:200]
    operations, unresolved = build(requirements)
    if unresolved or not operations:
        return [], "the executor could not draw this clause"
    return operations, ""


# What an item needs, measured from the elements it names. A fixed grid gave a
# pump-house schematic the same cell as a single label, and the schematic then
# failed with "the area reserved for this item is too small". Area is allocated
# by this number instead, so an item that describes a room can claim a room.
ELEMENT = re.compile(
    r"\b(lines?|pipes?|pipelines?|valves?|pumps?|tanks?|vessels?|walls?|doors?|windows?|"
    r"boxes?|rectangles?|circles?|arrows?|headers?|motors?|sensors?|panels?|feeders?|"
    r"busbars?|bars?|legends?|symbols?|notes?|dimensions?|rooms?|columns?|beams?|flanges?|"
    r"fittings?|elbows?|tees?|gauges?|switches?|breakers?|transformers?|cables?|trays?|"
    r"ducts?|fans?|blowers?|filters?|compressors?|boilers?|exchangers?|pads?|footings?|"
    r"grids?|axes|axis|labels?|rooms?)\b", re.I)
NUMBER_WORD = re.compile(r"\b(\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten|"
                         r"eleven|twelve)\s+(?:[a-z-]+\s+){0,2}(?:pumps?|valves?|tanks?|lines?|"
                         r"walls?|doors?|pipes?|circles?|rooms?|symbols?|boxes?)\b", re.I)
EACH = re.compile(r"\b(each|every|both)\b", re.I)
PLAN = re.compile(r"\b(plan view|layout|floor plan|room|arrangement|schematic|diagram|legend|"
                  r"single line|flow)\b", re.I)
WORD_NUMBER = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
               "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12}


def item_need(text: str) -> float:
    """How much sheet an item asks for, in square millimetres of drawing.

    Measured from the item's own words: every element it names, every count it
    gives ("two pumps"), a doubling for "each", and a bonus for a plan or a
    schematic, which need room around their elements as well as for them.
    """
    body = text or ""
    elements = len(ELEMENT.findall(body)) or 1
    counted = 0
    for match in NUMBER_WORD.finditer(body):
        raw = match.group(1).lower()
        counted += int(raw) if raw.isdigit() else WORD_NUMBER.get(raw, 1)
    if counted:
        elements = max(elements, counted)
    if EACH.search(body):
        elements += 3
    if PLAN.search(body):
        elements += 2
    elements = max(1, min(18, elements))
    # A box of 120 x 90 mm per element, plus room to route between them.
    return 120.0 * 90.0 * (elements + 1)


def _cell_grid(sheet: Mapping[str, Any] | None, cols: int = 8, rows: int = 5):
    width = float((sheet or SHEET_FALLBACK)["width"])
    height = float((sheet or SHEET_FALLBACK)["height"])
    left, right = 20.0, width - 20.0
    bottom, top = 90.0, height - 34.0
    cell_w, cell_h = (right - left) / cols, (top - bottom) / rows
    cells = []
    for row in range(rows):
        for column in range(cols):
            x0 = left + column * cell_w + REGION_PAD
            x1 = left + (column + 1) * cell_w - REGION_PAD
            y1 = top - row * cell_h - REGION_PAD
            y0 = top - (row + 1) * cell_h + REGION_PAD
            cells.append({"row": row, "column": column, "rect": (x0, y0, x1, y1)})
    return cells


def _trim(rect: tuple[float, float, float, float],
          avoid: Sequence[tuple[float, float, float, float]],
          min_w: float = 110.0, min_h: float = 90.0) -> tuple[float, float, float, float]:
    """Cut a region back to the largest part that misses the request's own items."""
    x0, y0, x1, y1 = rect
    for box in avoid:
        if not boxes_touch((x0, y0, x1, y1), box):
            continue
        options = [
            (box[2] + REGION_PAD, y0, x1, y1),
            (x0, y0, box[0] - REGION_PAD, y1),
            (x0, box[3] + REGION_PAD, x1, y1),
            (x0, y0, x1, box[1] - REGION_PAD),
        ]
        best = None
        for candidate in options:
            width, height = candidate[2] - candidate[0], candidate[3] - candidate[1]
            if width < min_w or height < min_h:
                continue
            loss = (x1 - x0) * (y1 - y0) - width * height
            if best is None or loss < best[0]:
                best = (loss, candidate)
        if best is not None:
            x0, y0, x1, y1 = best[1]
    return (x0, y0, x1, y1)


def allocate(sheet: Mapping[str, Any] | None, needs: Sequence[float],
             avoid: Sequence[tuple[float, float, float, float]] = (),
             *, cols: int = 8, rows: int = 5) -> list[tuple[float, float, float, float]]:
    """One region per item, sized by what that item asks for.

    The sheet is cut into small cells, cells covered by the request's own items
    are worth less, and each item grows from the freest cell outwards - a whole
    row or a whole column at a time - until it holds its share of the free area.
    Growing as a rectangle is what keeps two items' regions from overlapping:
    a region shaped like an L has a bounding box that contains its neighbour's
    cells, and two drawings then land on each other.
    """
    cells = _cell_grid(sheet, cols, rows)
    for cell in cells:
        rect = cell["rect"]
        area = max(1e-6, (rect[2] - rect[0]) * (rect[3] - rect[1]))
        covered = sum(overlap_area(rect, box) for box in avoid)
        cell["free"] = max(0.0, area - covered)
        cell["area"] = area
    index_of = {(cell["row"], cell["column"]): position for position, cell in enumerate(cells)}
    total_free = sum(cell["free"] for cell in cells) or 1.0
    count = len(needs)
    if not count:
        return []
    weights = [max(1.0, float(value)) for value in needs]
    share = total_free / sum(weights)
    order = sorted(range(count), key=lambda index: -weights[index])
    taken: set[tuple[int, int]] = set()
    regions: dict[int, tuple[float, float, float, float]] = {}

    def block(row0: int, row1: int, col0: int, col1: int) -> list[tuple[int, int]] | None:
        if row0 < 0 or col0 < 0 or row1 >= rows or col1 >= cols:
            return None
        members = [(row, column) for row in range(row0, row1 + 1)
                   for column in range(col0, col1 + 1)]
        if any(member in taken for member in members):
            return None
        return members

    for index in order:
        target = share * weights[index]
        seeds = [position for position, cell in enumerate(cells)
                 if (cell["row"], cell["column"]) not in taken]
        if not seeds:
            break
        seed = max(seeds, key=lambda position: cells[position]["free"])
        row, column = cells[seed]["row"], cells[seed]["column"]
        row0 = row1 = row
        col0 = col1 = column
        held = cells[seed]["free"]
        while held < target:
            options = []
            for members in (block(row0 - 1, row0 - 1, col0, col1),
                            block(row1 + 1, row1 + 1, col0, col1),
                            block(row0, row1, col0 - 1, col0 - 1),
                            block(row0, row1, col1 + 1, col1 + 1)):
                if members:
                    options.append((sum(cells[index_of[m]]["free"] for m in members), members))
            if not options:
                break
            gain, members = max(options, key=lambda pair: pair[0])
            for member in members:
                taken.add(member)
            held += gain
            row0 = min(row0, members[0][0]); row1 = max(row1, members[0][0])
            col0 = min(col0, members[0][1]); col1 = max(col1, members[0][1])
        for member in [(r, c) for r in range(row0, row1 + 1) for c in range(col0, col1 + 1)]:
            taken.add(member)
        # y grows downward in the grid: the bottom edge comes from the last row,
        # the top edge from the first. Reading both from the last row is what
        # produced one-cell-tall regions for items that had grown three rows.
        rect = (cells[index_of[(row0, col0)]]["rect"][0], cells[index_of[(row1, col0)]]["rect"][1],
                cells[index_of[(row0, col1)]]["rect"][2], cells[index_of[(row0, col1)]]["rect"][3])
        regions[index] = _trim(rect, avoid)
    # An item the free area could not cover still gets a place rather than none.
    for index in range(count):
        if index not in regions:
            free = [cell["rect"] for cell in cells if (cell["row"], cell["column"]) not in taken]
            regions[index] = free[0] if free else _cell_grid(sheet, 2, 2)[0]["rect"]
    return [regions[index] for index in range(count)]


def regions(sheet: Mapping[str, Any] | None, count: int,
            avoid: Sequence[tuple[float, float, float, float]] = ()) -> list[tuple[float, float, float, float]]:
    """One reserved rectangle per model item, in a grid that cannot overlap.

    A sheet that already carries fixed items (a border, a title block, a note
    column) hands those boxes in as ``avoid``: a model item is then placed in a
    cell with the least of it covered, so a schematic does not land on top of
    the notes the request itself placed.
    """
    width = float((sheet or SHEET_FALLBACK)["width"])
    height = float((sheet or SHEET_FALLBACK)["height"])
    left, right = 20.0, width - 20.0
    bottom, top = 90.0, height - 34.0
    # Twice as many candidate columns as a plain grid: a request that placed its
    # own items leaves uneven gaps, and a fine set of cells almost always has
    # enough clean ones for every model item.
    columns = min(6, max(2, 2 * int(math.ceil(math.sqrt(max(1, count))))))
    rows = max(2, int(math.ceil(count / columns)) * 2)
    cell_w = (right - left) / columns
    cell_h = (top - bottom) / rows
    cells: list[tuple[float, float, float, float]] = []
    for index in range(columns * rows):
        column, row = index % columns, index // columns
        x0 = left + column * cell_w + REGION_PAD
        x1 = left + (column + 1) * cell_w - REGION_PAD
        y1 = top - row * cell_h - REGION_PAD
        y0 = top - (row + 1) * cell_h + REGION_PAD
        cells.append((x0, y0, x1, y1))

    def covered(cell) -> float:
        return sum(overlap_area(cell, box) for box in avoid)

    # Least covered first, then the largest; a cell that touches one already
    # picked is skipped so two model items never share a place.
    ordered = sorted(cells, key=lambda cell: (round(covered(cell), 3),
                                              -((cell[2] - cell[0]) * (cell[3] - cell[1]))))
    picked: list[tuple[float, float, float, float]] = []
    for cell in ordered:
        if len(picked) == count:
            break
        if any(boxes_touch(cell, other) for other in picked):
            continue
        picked.append(cell)
    # A very full sheet can leave too few clean cells. Every item still gets its
    # own place; the caller reports an element drawn outside its region.
    for cell in ordered:
        if len(picked) == count:
            break
        if cell not in picked:
            picked.append(cell)
    return picked[:max(0, count)]


def overlap_area(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    dx = min(a[2], b[2]) - max(a[0], b[0])
    dy = min(a[3], b[3]) - max(a[1], b[1])
    return max(0.0, dx) * max(0.0, dy)


def boxes_touch(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> bool:
    return not (a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1])


def occupied_boxes(operations: Sequence[Mapping[str, Any]],
                   sheet: Mapping[str, Any] | None = None) -> list[tuple[float, float, float, float]]:
    """The boxes the request already fixed, so model items are placed around them.

    A border that spans the sheet is the frame, not an occupied area: reserving
    around it would leave nowhere to draw.
    """
    width = float((sheet or SHEET_FALLBACK)["width"])
    height = float((sheet or SHEET_FALLBACK)["height"])
    frame = 0.6 * width * height
    boxes: list[tuple[float, float, float, float]] = []
    for op in operations:
        points = _op_points(op)
        if not points:
            continue
        xs = [x for x, _ in points]
        ys = [y for _, y in points]
        box = (min(xs), min(ys), max(xs), max(ys))
        if (box[2] - box[0]) * (box[3] - box[1]) >= frame:
            continue
        boxes.append(box)
    return boxes


def _op_points(op: Mapping[str, Any]) -> list[tuple[float, float]]:
    """Every point a drawn operation occupies.

    A kind with no entry here used to look like an element with no position, so
    a model item that returned a dimension or an arc was reported as "0
    element(s) outside the area reserved for this item" and thrown away. Every
    kind the engine can draw has to answer this question.
    """
    kind = str(op.get("op") or "")
    if kind in ("line", "dimension"):
        return [(float(op["x1"]), float(op["y1"])), (float(op["x2"]), float(op["y2"]))]
    if kind in ("rectangle", "rounded_rectangle"):
        x, y = float(op["x"]), float(op["y"])
        return [(x, y), (x + float(op["width"]), y + float(op["height"]))]
    if kind == "slot":
        x, y = float(op["x"]), float(op["y"])
        return [(x, y), (x + float(op["width"]), y + float(op["height"]))]
    if kind == "circle":
        cx, cy, r = float(op["cx"]), float(op["cy"]), float(op["radius"])
        return [(cx - r, cy - r), (cx + r, cy + r)]
    if kind == "arc":
        cx, cy, r = float(op["cx"]), float(op["cy"]), float(op["radius"])
        return [(cx - r, cy - r), (cx + r, cy + r)]
    if kind == "semicircle":
        cx, cy, r = float(op["cx"]), float(op["cy"]), float(op["radius"])
        return [(cx - r, cy - r), (cx + r, cy + r)]
    if kind == "bolt_circle":
        cx, cy = float(op["cx"]), float(op["cy"])
        radius = float(op.get("radius") or op.get("bolt_circle_radius") or 0.0)
        return [(cx - radius, cy - radius), (cx + radius, cy + radius)]
    if kind == "polyline":
        return [(float(x), float(y)) for x, y in op.get("points") or []]
    if kind == "text":
        height = float(op.get("height") or 3.0)
        x, y = float(op["x"]), float(op["y"])
        return [(x, y - 0.8 * height), (x + 0.6 * height * len(str(op.get("value") or "")), y + 0.2 * height)]
    return []


def outside(op: Mapping[str, Any], region: tuple[float, float, float, float]) -> bool:
    points = _op_points(op)
    if not points:
        return True
    x0, y0, x1, y1 = region
    return any(not (x0 <= x <= x1 and y0 <= y <= y1) for x, y in points)


@dataclass
class AutoPlanner:
    """Route each item, draw what code can draw, hand the rest to the models."""

    name: str = NAME
    model: str = ""
    models: Sequence[str] = ()
    planner_for: Callable[[str], Any] | None = None
    log: Any = None
    # Called after each item with (done, total), so the card can show real work
    # instead of a stage index.
    progress: Callable[[int, int], None] | None = None
    # Called when the work moves from reading the numbers to asking a model, so
    # the card never says "reading numbered requirements (no model)" while a
    # model is being asked. The job turns this into its own stage row.
    on_stage: Callable[[str, str], None] | None = None
    # The job's cancel event, handed to the model planner so Cancel closes the
    # connection instead of waiting for a reply that will be thrown away.
    cancel_event: Any = None
    # Seconds one structure reply may take, and the seconds the whole model
    # phase may take. 0 means no limit, which is the default for a drawing run;
    # the job sets a limit for the model phase so a mixed request cannot hang.
    structure_timeout: int = 0
    structure_budget: int = 0
    steps: list[dict] = field(default_factory=list)

    def _stage(self, name: str, detail: str) -> None:
        if self.on_stage is not None:
            self.on_stage(name, detail)

    def _model_planner(self, tag: str):
        if self.planner_for is not None:
            planner = self.planner_for(tag)
        else:
            from .planner.ollama import OllamaPlanner
            planner = OllamaPlanner(model=tag)
        if self.cancel_event is not None and hasattr(planner, "cancel_event"):
            planner.cancel_event = self.cancel_event
        return planner

    def _wait_for(self, started: float) -> int:
        """Seconds this item may wait for a reply, or -1 when the budget is spent."""
        waits: list[int] = []
        if self.structure_timeout > 0:
            waits.append(int(self.structure_timeout))
        if self.structure_budget > 0:
            left = int(self.structure_budget - (time.monotonic() - started))
            if left <= 0:
                return -1
            waits.append(left)
        return min(waits) if waits else 0

    def _tags(self) -> list[str]:
        """The request's own tag first, then the configured ones.

        The tag on the screen is what the engineer chose for this job; the config
        list is the fallback for jobs that do not name one.
        """
        raw = [part for part in str(self.model or "").split(",")] + list(self.models)
        tags: list[str] = []
        for tag in raw:
            clean = tag.strip()
            if clean and clean not in tags:
                tags.append(clean)
        return tags

    def plan(self, request: PlanRequest, **_retry: Any) -> PlannerResult:
        """Route every item. ``feedback`` from a rejected plan is not used.

        Auto reads each item from the request itself, so a rejection is already
        reported per item and re-reading the same lines would produce the same
        result. The pipeline asks once and reports, rather than paying for the
        model a second time.
        """
        if not split_items(request.prompt):
            # A brief with no numbered items describes ONE drawing, however many
            # things it lists. Splitting it by clause is what turned a substation
            # brief into thirteen little cells, each too small to hold what it
            # asked for. It is one structure request for the whole sheet instead.
            return self._plan_brief(request)
        items = items_of(request.prompt)
        if not items:
            raise PlannerError("this request has no items to route: write it as numbered items or as a "
                               "short brief in sentences")
        tags = self._tags()
        sheet = request.sheet or (SHEET_FALLBACK if _names_a1(request.prompt) else None)
        rows: list[dict] = []
        operations: list[dict] = []
        notes: list[str] = []
        pending: list[tuple[dict, str]] = []

        for position, item in enumerate(items):
            ops, why = drawable_ops(item["text"], item["index"])
            if ops:
                operations.extend(ops)
                rows.append({"id": f"item-{item['index']}", "item": item["index"],
                             "title": item["text"][:120], "state": "drawn",
                             "route": "deterministic", "reason": ""})
            else:
                pending.append((item, why))
            if self.progress is not None:
                self.progress(position + 1, len(items))

        if pending and not tags:
            for item, why in pending:
                rows.append({"id": f"item-{item['index']}", "item": item["index"],
                             "title": item["text"][:120], "state": "needs_input",
                             "route": "not run",
                             "reason": f"needs a model ({why}) and no model tag is set"})
            notes.append("no model tag is set, so the items that need a model were not drawn")
        elif pending:
            grid = allocate(sheet, [item_need(item["text"]) for item, _why in pending],
                            avoid=occupied_boxes(operations, sheet))
            seen_problems = layout_problems(operations, prompt=request.prompt, sheet=sheet,
                                            check_sheet=False) if operations else []
            started = time.monotonic()
            self._stage("structure",
                        f"{len(rows)} of {len(items)} item(s) drawn from their own numbers; "
                        f"asking {', '.join(tags)} for the {len(pending)} that state no geometry")
            for position, (item, why) in enumerate(pending):
                tag = tags[position % len(tags)]
                region = grid[position]
                title = f"{item['text'][:96]} - {tag}"
                wait = self._wait_for(started)
                if wait < 0:
                    rows.append({"id": f"item-{item['index']}", "item": item["index"], "title": title,
                                 "state": "failed", "route": "local_model",
                                 "reason": (f"{why}; the {self.structure_budget}s budget for model items ran "
                                            "out before this one was asked, so it was left off this sheet")[:300]})
                    continue
                self._stage("structure",
                            f"item {item['index']} of {len(items)}: asking {tag} for its structure "
                            f"({position + 1} of {len(pending)} model item(s))")
                try:
                    raw = self._ask(tag, item, region, request, timeout=wait)
                except PlannerCancelled:
                    raise
                except (PlannerError, StructureError) as exc:
                    rows.append({"id": f"item-{item['index']}", "item": item["index"], "title": title,
                                 "state": "failed", "route": "local_model",
                                 "reason": f"{why}; the model could not draw it: {exc}"[:300]})
                    continue
                stray = [op for op in raw if outside(op, region)]
                if stray:
                    kinds = ", ".join(sorted({str(op.get("op")) for op in stray}))
                    rows.append({"id": f"item-{item['index']}", "item": item["index"], "title": title,
                                 "state": "failed", "route": "local_model",
                                 "reason": (f"{why}; {len(stray)} element(s) ({kinds}) landed outside the "
                                            f"area reserved for this item")[:300]})
                    continue
                # A model item can be placed inside its own area and still make
                # the sheet unreadable, by piling its labels on a neighbour's.
                # Judge the sheet with this item in it: if it makes a problem
                # that was not there before, this item is the one that goes, not
                # the whole drawing.
                candidate = operations + raw
                problems = layout_problems(candidate, prompt=request.prompt, sheet=sheet,
                                           check_sheet=False)
                fresh_problems = [row for row in problems if row not in seen_problems]
                if fresh_problems:
                    rows.append({"id": f"item-{item['index']}", "item": item["index"], "title": title,
                                 "state": "failed", "route": "local_model",
                                 "reason": ("its drawing would make the sheet unreadable: "
                                            + "; ".join(fresh_problems))[:280]})
                    if self.progress is not None:
                        self.progress(min(len(rows), len(items)), len(items))
                    continue
                seen_problems = problems
                operations = candidate
                rows.append({"id": f"item-{item['index']}", "item": item["index"], "title": title,
                             "state": "drawn", "route": "local_model", "reason": why})
                if self.progress is not None:
                    self.progress(min(len(rows), len(items)), len(items))

        drawn_rows = [row for row in rows if row["state"] == "drawn"]
        failed_rows = [row for row in rows if row["state"] != "drawn"]
        if not operations:
            raise PlannerError("no item could be drawn: " + "; ".join(
                f"#{row['item']}: {row['reason']}" for row in failed_rows)[:600])
        # A sheet that drew something is worth having, even when most of it is
        # missing: the five items that worked are five items he does not have to
        # draw by hand. The job is marked partial, the file name says so, and
        # every failed item keeps its reason. Only a sheet with nothing on it is
        # refused outright.

        self.steps = rows
        drawn = sum(1 for row in rows if row["state"] == "drawn")
        notes.append(f"{drawn} of {len(rows)} item(s) drawn: "
                     f"{sum(1 for row in rows if row['route'] == 'deterministic')} from their own numbers, "
                     f"{sum(1 for row in rows if row['route'] == 'local_model')} by a model")
        if any(row["state"] != "drawn" for row in rows):
            notes.append("items not drawn: " + ", ".join(
                f"#{row['item']}" for row in rows if row["state"] != "drawn"))
        spec: dict = {"spec_version": 1, "units": request.units or "unitless", "operations": operations}
        if sheet:
            spec["sheet"] = dict(sheet)
        used = sorted({row["title"].rsplit(" - ", 1)[-1] for row in rows if row["route"] == "local_model"})
        return PlannerResult(raw=spec, planner=NAME, model=", ".join(used) or None, notes=notes, steps=rows)

    def _plan_brief(self, request: PlanRequest) -> PlannerResult:
        """One prose brief, one drawing, laid out across the whole sheet.

        The sheet's own furniture (border, title block, notes, north arrow, unit
        card, dimension line) is drawn here, from the brief's own words, because
        none of it needs a model. The model is asked one question about the whole
        brief, and its answer is laid out in the area the furniture leaves free.
        """
        prompt = request.prompt or ""
        sheet = request.sheet or (SHEET_FALLBACK if _names_a1(prompt) else None)
        sheet_size = dict(sheet or SHEET_FALLBACK)
        furniture_ops, furniture_boxes, furniture_notes = furniture(prompt, sheet)
        region = diagram_area(sheet_size, furniture_boxes)
        tags = self._tags()
        if not tags:
            raise PlannerError("this brief needs a local model to say what the drawing contains, and no "
                               "model tag is set: type a tag from `ollama list` in Draw")
        tag = tags[0]
        started = time.monotonic()
        wait = self._wait_for(started)
        self._stage("structure", f"asking {tag} for the elements of the whole brief "
                                 f"({len(prompt)} characters, one request for the sheet)")
        try:
            raw = self._ask(tag, {"index": 1, "text": prompt}, region, request, timeout=wait)
        except PlannerCancelled:
            raise
        except (PlannerError, StructureError) as exc:
            raise PlannerError(
                f"the local model {tag} could not describe this brief: {exc}. The sheet furniture "
                f"({', '.join(furniture_notes) or 'none'}) is known, but nothing of the drawing itself was "
                "produced, so no file was written") from exc
        operations = list(furniture_ops) + list(raw)
        outside_region = [op for op in raw if outside(op, region)]
        if outside_region:
            raise PlannerError(
                f"the layout put {len(outside_region)} element(s) outside the area left for the drawing")
        row = {"id": "brief-1", "item": 1, "title": " ".join(prompt.split())[:120],
               "state": "drawn", "route": "local_model", "reason": ""}
        if self.progress is not None:
            self.progress(1, 1)
        notes = [f"one brief drawn as one structure: {len(raw)} element(s) from the model, "
                 f"{len(furniture_ops)} sheet element(s) from the brief itself"]
        if furniture_notes:
            notes.append("sheet furniture: " + ", ".join(furniture_notes))
        spec: dict = {"spec_version": 1, "units": request.units or "unitless", "operations": operations}
        if request.sheet or _names_a1(prompt):
            spec["sheet"] = sheet_size
        return PlannerResult(raw=spec, planner=NAME, model=tag, notes=notes, steps=[row])

    def _ask(self, tag: str, item: dict, region: tuple[float, float, float, float], request: PlanRequest,
             *, timeout: int | None = None):
        """Ask for the structure of one item, then place it here.

        The model is not asked for coordinates: it answers what the elements are
        and what connects to what, and this module decides where each one goes.
        """
        planner = self._model_planner(tag)
        wait = int(timeout if timeout is not None else (self.structure_timeout or 0))
        structure = ask_structure(planner, item["text"], timeout=wait)
        return layout_structure(structure, region)


def _names_a1(prompt: str) -> bool:
    return bool(re.search(r"\bA1\b", (prompt or "").split("\n", 1)[0], re.I))


__all__ = ["AutoPlanner", "NAME", "items_of", "drawable_ops", "regions", "outside", "occupied_boxes",
           "overlap_area", "boxes_touch", "ONLINE_REFUSED"]
