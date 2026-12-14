"""The model says what is on the sheet. The app decides where it goes.

Every failure in this series had one cause: a small local model was asked for
coordinates. It answers with a strip, a stray diagonal, or nothing usable,
because placing geometry on a sheet is not what it is good at. Gates could only
reject that output; they could never produce good output.

So the model is asked a smaller question, one it can answer: what are the
elements, what are they called, and what connects to what. It returns structure
only. This module lays that structure out: boxes on a grid in flow order, labels
inside them, connections routed orthogonally with an arrowhead, everything inside
the area reserved for the item. Whatever the model's quality, the geometry is
computed here, so a reply that parses always draws cleanly.

A reply that does not parse fails that item with the reason, and nothing is
invented to fill the gap.
"""
from __future__ import annotations

import json
from typing import Any, Mapping, Sequence

from .planner.base import PlannerError

MAX_NODES = 24
MAX_LABEL = 28
BOX_HEIGHT = 58.0
MIN_BOX_WIDTH = 46.0
GAP = 26.0
ARROW = 6.0
LABEL_HEIGHT = 6.0
TAG_HEIGHT = 4.0

SCHEMA = {
    "type": "object",
    "properties": {
        "nodes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "label": {"type": "string"},
                    "tag": {"type": "string"},
                },
                "required": ["id", "label"],
            },
        },
        "links": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "from": {"type": "string"},
                    "to": {"type": "string"},
                    "label": {"type": "string"},
                },
                "required": ["from", "to"],
            },
        },
    },
    "required": ["nodes"],
}

INSTRUCTION = (
    "You are describing one item of an engineering drawing. Do not give coordinates, sizes or positions: "
    "the drawing program places everything.\n"
    "Answer with JSON only: {\"nodes\":[{\"id\":\"n1\",\"label\":\"short English name\",\"tag\":\"optional "
    "equipment tag\"}],\"links\":[{\"from\":\"n1\",\"to\":\"n2\",\"label\":\"optional flow name\"}]}.\n"
    "Give the elements in process order, left to right, and connect them the way the item describes. "
    f"At most {MAX_NODES} elements, labels of a few words each.\n"
    "Item: "
)


class StructureError(PlannerError):
    """The model's reply was not a structure this module can lay out."""


def parse(reply: str) -> dict:
    """The reply as nodes and links, or a reason naming what is missing."""
    text = (reply or "").strip()
    if text.startswith("```"):
        text = text.strip("`")
        text = text.split("\n", 1)[1] if "\n" in text else text
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise StructureError("the model did not answer with JSON")
    try:
        raw = json.loads(text[start:end + 1])
    except json.JSONDecodeError as exc:
        raise StructureError(f"the model's JSON did not parse: {exc.msg}") from exc
    nodes_in = raw.get("nodes") if isinstance(raw, Mapping) else None
    if not isinstance(nodes_in, list) or not nodes_in:
        raise StructureError("the reply has no nodes")
    nodes: list[dict] = []
    seen: set[str] = set()
    for index, item in enumerate(nodes_in[:MAX_NODES]):
        if not isinstance(item, Mapping):
            continue
        identifier = str(item.get("id") or f"n{index + 1}").strip()
        label = " ".join(str(item.get("label") or "").split())[:MAX_LABEL]
        if not label:
            continue
        if identifier in seen:
            identifier = f"{identifier}-{index + 1}"
        seen.add(identifier)
        nodes.append({"id": identifier, "label": label,
                      "tag": " ".join(str(item.get("tag") or "").split())[:MAX_LABEL]})
    if not nodes:
        raise StructureError("the reply's nodes had no usable labels")
    links: list[dict] = []
    for item in raw.get("links") or []:
        if not isinstance(item, Mapping):
            continue
        source, target = str(item.get("from") or ""), str(item.get("to") or "")
        if source in seen and target in seen and source != target:
            links.append({"from": source, "to": target,
                          "label": " ".join(str(item.get("label") or "").split())[:MAX_LABEL]})
    return {"nodes": nodes, "links": links}


def _order(nodes: Sequence[Mapping[str, Any]], links: Sequence[Mapping[str, Any]]) -> list[str]:
    """Flow order: follow the links from the elements nothing feeds, then the rest."""
    ids = [node["id"] for node in nodes]
    incoming: dict[str, int] = {identifier: 0 for identifier in ids}
    outgoing: dict[str, list[str]] = {identifier: [] for identifier in ids}
    for link in links:
        incoming[link["to"]] += 1
        outgoing[link["from"]].append(link["to"])
    queue = [identifier for identifier in ids if incoming[identifier] == 0] or ids[:1]
    order: list[str] = []
    while queue:
        current = queue.pop(0)
        if current in order:
            continue
        order.append(current)
        queue.extend(target for target in outgoing[current] if target not in order)
    order.extend(identifier for identifier in ids if identifier not in order)
    return order


def layout(structure: Mapping[str, Any], region: tuple[float, float, float, float],
           *, title: str = "") -> list[dict]:
    """Place the structure inside the region: boxes, labels, routed connections."""
    nodes = list(structure.get("nodes") or [])
    links = list(structure.get("links") or [])
    if not nodes:
        raise StructureError("there is nothing to place")
    x0, y0, x1, y1 = region
    width, height = x1 - x0, y1 - y0
    if width < MIN_BOX_WIDTH or height < BOX_HEIGHT:
        raise StructureError("the area reserved for this item is too small to lay out")
    per_row = 1 if len(nodes) == 1 else min(5, max(2, int((width + GAP) // (MIN_BOX_WIDTH + GAP))))
    per_row = min(per_row, len(nodes))
    rows = (len(nodes) + per_row - 1) // per_row
    box_width = min(110.0, (width - GAP * (per_row - 1)) / per_row)
    box_height = min(BOX_HEIGHT, (height - GAP * (rows - 1)) / rows)
    if box_width < MIN_BOX_WIDTH or box_height < 24:
        raise StructureError("the area reserved for this item is too small for its elements")

    order = _order(nodes, links)
    by_id = {node["id"]: node for node in nodes}
    boxes: dict[str, tuple[float, float, float, float]] = {}
    operations: list[dict] = []
    top = y1
    for index, identifier in enumerate(order):
        row, column = divmod(index, per_row)
        x = x0 + column * (box_width + GAP)
        y = top - (row + 1) * box_height - row * GAP
        boxes[identifier] = (x, y, x + box_width, y + box_height)
        node = by_id[identifier]
        operations.append({"op": "rectangle", "x": round(x, 3), "y": round(y, 3),
                           "width": round(box_width, 3), "height": round(box_height, 3)})
        label_height = LABEL_HEIGHT if box_height >= 40 else 4.5
        operations.append({"op": "text", "value": node["label"], "height": label_height,
                           "x": round(x + 6, 3), "y": round(y + box_height * 0.62, 3)})
        if node.get("tag"):
            operations.append({"op": "text", "value": node["tag"], "height": TAG_HEIGHT,
                               "x": round(x + 6, 3), "y": round(y + box_height * 0.34, 3)})

    for link in links:
        source, target = boxes[link["from"]], boxes[link["to"]]
        start = (source[2], (source[1] + source[3]) / 2)
        # The arrow has to land on the box, and the box may sit on the region's
        # edge, so the tip is kept a full arrowhead inside the region.
        finish = (max(target[0], x0 + ARROW + 1), (target[1] + target[3]) / 2)
        if abs(start[1] - finish[1]) < 1e-6 and finish[0] > start[0]:
            operations.append({"op": "line", "x1": round(start[0], 3), "y1": round(start[1], 3),
                               "x2": round(finish[0] - ARROW, 3), "y2": round(finish[1], 3)})
        else:
            # Out of the source, across a channel between the rows, into the target.
            # The channel has to stay on the page: a box at the right edge routes
            # out of its left side instead of off the sheet.
            if start[0] + GAP / 2 <= x1 - 1:
                channel = start[0] + GAP / 2
                exit_point = start
            else:
                channel = max(x0 + 1, source[0] - GAP / 2)
                exit_point = (source[0], (source[1] + source[3]) / 2)
            operations.append({"op": "line", "x1": round(exit_point[0], 3), "y1": round(exit_point[1], 3),
                               "x2": round(channel, 3), "y2": round(exit_point[1], 3)})
            operations.append({"op": "line", "x1": round(channel, 3), "y1": round(start[1], 3),
                               "x2": round(channel, 3), "y2": round(finish[1], 3)})
            operations.append({"op": "line", "x1": round(channel, 3), "y1": round(finish[1], 3),
                               "x2": round(finish[0] - ARROW, 3), "y2": round(finish[1], 3)})
        operations.append({"op": "line", "x1": round(finish[0] - ARROW, 3),
                           "y1": round(finish[1] + ARROW * 0.7, 3),
                           "x2": round(finish[0], 3), "y2": round(finish[1], 3)})
        operations.append({"op": "line", "x1": round(finish[0] - ARROW, 3),
                           "y1": round(finish[1] - ARROW * 0.7, 3),
                           "x2": round(finish[0], 3), "y2": round(finish[1], 3)})
        if link.get("label"):
            operations.append({"op": "text", "value": link["label"], "height": TAG_HEIGHT,
                               "x": round((start[0] + finish[0]) / 2 - 10, 3),
                               "y": round(start[1] + 4, 3)})

    if title:
        operations.append({"op": "text", "value": title[:MAX_LABEL], "height": LABEL_HEIGHT,
                           "x": round(x0 + 2, 3), "y": round(y1 - 2, 3)})
    return operations


def ask(planner: Any, item_text: str, *, timeout: int = 0) -> dict:
    """Ask one local model for the structure of one item, and parse the reply."""
    endpoint = planner._endpoint()
    model = planner._model(planner.model)
    payload = {
        "model": model,
        "stream": False,
        "format": SCHEMA,
        "options": {"temperature": 0, "num_predict": 900},
        "messages": [{"role": "user", "content": INSTRUCTION + item_text}],
    }
    wait = int(timeout or getattr(planner, "timeout", 0) or 0)
    body, failure, kind, elapsed = planner._post(endpoint, payload, wait)
    if body is None:
        if kind == "timeout":
            raise StructureError(f"the local model did not finish within {wait}s (waited {elapsed:.0f}s)")
        raise StructureError(f"the model did not answer: {failure or kind}")
    try:
        reply = json.loads(body)
        content = reply["message"]["content"]
    except (json.JSONDecodeError, KeyError, TypeError) as exc:
        raise StructureError("the model returned an unexpected reply") from exc
    return parse(content)


__all__ = ["SCHEMA", "INSTRUCTION", "StructureError", "parse", "layout", "ask", "MAX_NODES"]
