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
    kind = op.get("op")
    if kind == "line":
        return [(float(op["x1"]), float(op["y1"])), (float(op["x2"]), float(op["y2"]))]
    if kind == "rectangle":
        x, y = float(op["x"]), float(op["y"])
        return [(x, y), (x + float(op["width"]), y + float(op["height"]))]
    if kind == "circle":
        cx, cy, r = float(op["cx"]), float(op["cy"]), float(op["radius"])
        return [(cx - r, cy - r), (cx + r, cy + r)]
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
            grid = regions(sheet, len(pending), avoid=occupied_boxes(operations, sheet))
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
                    rows.append({"id": f"item-{item['index']}", "item": item["index"], "title": title,
                                 "state": "failed", "route": "local_model",
                                 "reason": (f"{why}; the model drew {len(stray)} element(s) outside the "
                                            f"area reserved for this item")[:300]})
                    continue
                operations.extend(raw)
                rows.append({"id": f"item-{item['index']}", "item": item["index"], "title": title,
                             "state": "drawn", "route": "local_model", "reason": why})
                if self.progress is not None:
                    self.progress(min(len(rows), len(items)), len(items))

        drawn_rows = [row for row in rows if row["state"] == "drawn"]
        failed_rows = [row for row in rows if row["state"] != "drawn"]
        if not operations:
            raise PlannerError("no item could be drawn: " + "; ".join(
                f"#{row['item']}: {row['reason']}" for row in failed_rows)[:600])
        # A sheet with most of its items missing is not a drawing, however many
        # operations survived: say so instead of writing it.
        if len(drawn_rows) < max(1, len(rows) / 2):
            raise PlannerError(
                f"only {len(drawn_rows)} of {len(rows)} item(s) could be drawn, so nothing usable was "
                "produced: " + "; ".join(f"#{row['item']}: {row['reason']}" for row in failed_rows)[:500])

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
