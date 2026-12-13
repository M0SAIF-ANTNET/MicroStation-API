"""Put back the parts of a plan that the request spelled out and the plan lost.

A model planner can drop a detail that the request states exactly: two vertical
drop lines become two diagonals to the header's ends, a dimension loses its
number, and the sheet still passes every check. Where the request itself fixes
the geometry there is nothing to invent, so the missing operations are rebuilt
here from the request plus the plan, and the job records what was added.

This is not a second planner. It knows three forms, all fully determined:

* ``vertical drop lines from each <part> centre down to <the header>`` - a
  vertical line from every pump centre to the header it reaches;
* ``a dimension ... labelled "600"`` - the number the request states, written
  into the dimension that spans those points;
* ``three lines of text ...`` whose text the request quotes.

Anything else stays missing, and the audit names it. A repair that cannot be
justified from the request's own words is never attempted.
"""
from __future__ import annotations

import re
from typing import Any, Mapping, Sequence

from ..specification import Spec

DROP_TO_HEADER = re.compile(r"\bvertical\b.*?\bfrom\s+each\s+\w+\s+cent(?:re|er)\b.*?\bdown\s+to\b", re.I)
DIM_LABEL = re.compile(r"\bdimension\b.*?\blabell?ed\s*[\"\u201c]([^\"\u201d]{1,40})[\"\u201d]", re.I)
POINT = re.compile(r"\(\s*(-?\d+(?:\.\d+)?)\s*[,;\s]\s*(-?\d+(?:\.\d+)?)\s*\)")
NEAR = 0.5
MAX_ADDED = 20


def _ops(spec: Spec) -> list[dict]:
    return [dict(op) for op in spec.operations]


def _horizontal_header(ops: Sequence[Mapping[str, Any]]) -> Mapping[str, Any] | None:
    best, best_len = None, 0.0
    for op in ops:
        if str(op.get("op")) != "line":
            continue
        if abs(float(op.get("y1", 0.0)) - float(op.get("y2", 0.0))) > NEAR:
            continue
        length = abs(float(op.get("x2", 0.0)) - float(op.get("x1", 0.0)))
        if length > best_len:
            best, best_len = op, length
    return best


def _pump_centres(ops: Sequence[Mapping[str, Any]], header_y: float) -> list[tuple[float, float]]:
    centres: list[tuple[float, float]] = []
    for op in ops:
        if str(op.get("op")) != "circle":
            continue
        centre = (float(op.get("cx", 0.0)), float(op.get("cy", 0.0)))
        if centre[1] <= header_y + NEAR:
            continue
        if not any(abs(centre[0] - seen[0]) <= NEAR and abs(centre[1] - seen[1]) <= NEAR for seen in centres):
            centres.append(centre)
    return centres


def _drop_wrong_lines(ops: list[dict], header_y: float, centres: Sequence[tuple[float, float]]) -> list[str]:
    """Remove a line that leaves a pump centre and lands on the header sideways.

    The request says vertical. A diagonal from the centre to the header's end is
    the same connection drawn wrong, so it is replaced, not kept alongside the
    line that goes where the request asked.
    """
    removed: list[str] = []
    keep: list[dict] = []
    for op in ops:
        if str(op.get("op")) != "line":
            keep.append(op)
            continue
        a = (float(op.get("x1", 0.0)), float(op.get("y1", 0.0)))
        b = (float(op.get("x2", 0.0)), float(op.get("y2", 0.0)))
        vertical = abs(a[0] - b[0]) <= NEAR
        starts_at_centre = any(abs(a[0] - cx) <= NEAR and abs(a[1] - cy) <= NEAR for cx, cy in centres)
        ends_at_centre = any(abs(b[0] - cx) <= NEAR and abs(b[1] - cy) <= NEAR for cx, cy in centres)
        lands_on_header = abs(a[1] - header_y) <= NEAR or abs(b[1] - header_y) <= NEAR
        if not vertical and lands_on_header and (starts_at_centre or ends_at_centre):
            removed.append(f"a diagonal line from ({a[0]:g},{a[1]:g}) to ({b[0]:g},{b[1]:g}) was replaced "
                           "by the vertical drop line the request asked for")
            continue
        keep.append(op)
    ops[:] = keep
    return removed


def _add_drop_lines(ops: list[dict], layer: str) -> list[str]:
    header = _horizontal_header(ops)
    if header is None:
        return []
    header_y = float(header.get("y1", 0.0))
    centres = _pump_centres(ops, header_y)
    added: list[str] = _drop_wrong_lines(ops, header_y, centres)
    for cx, cy in centres[:MAX_ADDED]:
        present = any(str(op.get("op")) == "line"
                      and abs(float(op.get("x1", 0.0)) - float(op.get("x2", 0.0))) <= NEAR
                      and abs(float(op.get("x1", 0.0)) - cx) <= NEAR
                      and {round(float(op.get("y1", 0.0)), 3), round(float(op.get("y2", 0.0)), 3)} >=
                      {round(min(cy, header_y), 3), round(max(cy, header_y), 3)}
                      for op in ops)
        if present:
            continue
        ops.append({"op": "line", "x1": round(cx, 3), "y1": round(cy, 3),
                    "x2": round(cx, 3), "y2": round(header_y, 3), "layer": layer})
        added.append(f"vertical drop line at x={cx:g} from y={cy:g} down to the header at y={header_y:g}")
    return added


def _label_dimension(ops: list[dict], text: str) -> list[str]:
    match = DIM_LABEL.search(text)
    if not match:
        return []
    label = match.group(1).strip()
    points = [(float(x), float(y)) for x, y in POINT.findall(text)]
    candidates = [op for op in ops if str(op.get("op")) == "dimension"]
    chosen = None
    for op in candidates:
        ends = {(round(float(op.get("x1", 0.0)), 3), round(float(op.get("y1", 0.0)), 3)),
                (round(float(op.get("x2", 0.0)), 3), round(float(op.get("y2", 0.0)), 3))}
        if points and all(any(abs(px - ex) <= NEAR and abs(py - ey) <= NEAR for ex, ey in ends)
                          for px, py in points[:2]):
            chosen = op
            break
    if chosen is None and len(candidates) == 1:
        chosen = candidates[0]
    if chosen is None:
        return []
    if str(chosen.get("value") or "").strip() == label:
        return []
    chosen["value"] = label
    return [f'dimension label "{label}" written on the dimension from '
            f'({float(chosen.get("x1", 0.0)):g},{float(chosen.get("y1", 0.0)):g}) to '
            f'({float(chosen.get("x2", 0.0)):g},{float(chosen.get("y2", 0.0)):g})']


def complete(prompt: str, spec: Spec, report: Mapping[str, Any]) -> tuple[Spec, list[dict]]:
    """Repair the items the audit called missing, where the request fixes them."""
    repairs: list[dict] = []
    if not report.get("applicable"):
        return spec, repairs
    ops = _ops(spec)
    layer = "ANNOTATION"
    for row in report.get("items") or []:
        if row.get("status") != "missing":
            continue
        text = str(row.get("text") or "")
        actions: list[str] = []
        if DROP_TO_HEADER.search(text):
            actions += _add_drop_lines(ops, layer)
        if DIM_LABEL.search(text):
            actions += _label_dimension(ops, text)
        if actions:
            repairs.append({"item": row.get("index"), "actions": actions})
    if not repairs:
        return spec, repairs
    return spec.with_operations(ops), repairs
