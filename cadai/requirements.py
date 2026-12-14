"""Requirements first: what the request asks for, then whether the plan did it.

The rule used to be "draw the prompt and hope". A local model returned a legal
spec, the job said succeeded, and two of twelve requested items were not on the
sheet. This module turns an enumerated request into atomic requirements, each
with a stable id and its own numbers, and checks the plan against them one by
one. No model is asked for an opinion anywhere in this file.

* ``extract`` reads a numbered request into requirements (R1, R2, ...). A
  requirement may reference an earlier one instead of repeating a derived
  coordinate: the note lines are "below R12", not "at y = 52".
* ``resolve`` applies those references to a plan, so a planner never has to
  compute a derived coordinate. An operation that says ``ref: R12, dy: -8``
  becomes an absolute position once, here.
* ``audit`` is a set comparison plus geometric assertions: the entity the
  requirement asked for must exist, with its own endpoints, radius, count and
  label. A requirement with no entity makes the run partial and is named.

An operation may carry ``requirement: "R5"``. When any operation does, the
audit uses that binding and a requirement with no operation is missing, full
stop. When none does, each requirement is matched by geometry and the report
says ``mode: matched`` so a plan that never declared its ids is not mistaken
for a checked one.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Sequence

ITEM_LINE = re.compile(r"^\s*(?:\(?(\d{1,2})[).]\s*|[-*\u2022]\s+)(\S.*)$")
POINT = re.compile(r"\(\s*(-?\d+(?:\.\d+)?)\s*[,;\s]\s*(-?\d+(?:\.\d+)?)\s*\)")
QUOTED = re.compile(r"[\"\u201c\u201d]([^\"\u201c\u201d]{1,80})[\"\u201c\u201d]")
WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
         "seven": 7, "eight": 8, "nine": 9, "ten": 10}
TOL = 0.01      # a coordinate the request wrote is expected exactly
NEAR = 0.5      # a shape half a millimetre off is still the shape that was asked for
MAX_REQUIREMENTS = 120
# A coordinate pair or a size, written the way the composer reads them. Used to
# tell "this request states its own geometry" from "this request states an
# intention and expects someone else to lay it out".
GEOMETRY = re.compile(r"\(\s*-?\d+(?:\.\d+)?\s*[,;،]\s*-?\d+(?:\.\d+)?\s*\)"
                      r"|\d+(?:\.\d+)?\s*[x×]\s*\d+(?:\.\d+)?")

RECT_AT = re.compile(r"(?:rect(?:angle)?\s+)?(\d+(?:\.\d+)?)\s*[x\u00d7]\s*(\d+(?:\.\d+)?)\s*"
                     r"(?:mm\s*)?at\s*\(\s*(-?\d+(?:\.\d+)?)\s*[,;\s]\s*(-?\d+(?:\.\d+)?)\s*\)", re.I)
RECT_SIZE = re.compile(r"rect(?:angle)?\s+at\s*\(\s*(-?\d+(?:\.\d+)?)\s*[,;\s]\s*(-?\d+(?:\.\d+)?)\s*\)"
                       r"\s*(?:size\s*)?(\d+(?:\.\d+)?)\s*[x\u00d7]\s*(\d+(?:\.\d+)?)", re.I)
CIRCLES = re.compile(r"\b(\d+|one|two|three|four|five|six|seven|eight|nine|ten)\s+"
                     r"(?:[a-z]+\s+){0,3}circles?\s+r\s*=?\s*(\d+(?:\.\d+)?)\b(.*)$", re.I)
ONE_CIRCLE = re.compile(r"\bcircle\s+r\s*=?\s*(\d+(?:\.\d+)?)\s+at\s*\(\s*(-?\d+(?:\.\d+)?)"
                        r"\s*[,;\s]\s*(-?\d+(?:\.\d+)?)\s*\)", re.I)
CONCENTRIC = re.compile(r"concentric\s+circle\s+r\s*=?\s*(\d+(?:\.\d+)?)", re.I)
X_LIST = re.compile(r"at\s+x\s*=\s*(-?\d+(?:\.\d+)?(?:\s*(?:,|\band\b|\u060c)\s*-?\d+(?:\.\d+)?)+)", re.I)
TEXT = re.compile(r"\btext\s+" + QUOTED.pattern + r"(?:\s+height\s*=?\s*(\d+(?:\.\d+)?))?"
                  r"\s+at\s*\(\s*(-?\d+(?:\.\d+)?)\s*[,;\s]\s*(-?\d+(?:\.\d+)?)\s*\)", re.I)
# A label does not have to say the word "text". "DWG MIX-001" height 5 at
# (580,34) is a label with its own height and its own point, and it used to be
# read as prose because the sentence did not start with the word. That put a
# fixed label on the model path for no reason.
BARE_TEXT = re.compile(QUOTED.pattern + r"(?:\s+height\s*=?\s*(\d+(?:\.\d+)?))?"
                       r"\s+at\s*\(\s*(-?\d+(?:\.\d+)?)\s*[,;\s]\s*(-?\d+(?:\.\d+)?)\s*\)", re.I)
DIMENSION = re.compile(r"\bdimension\b[^()]*?\(\s*(-?\d+(?:\.\d+)?)\s*[,;\s]\s*(-?\d+(?:\.\d+)?)\s*\)"
                       r"\s*(?:to|\u2192)\s*\(\s*(-?\d+(?:\.\d+)?)\s*[,;\s]\s*(-?\d+(?:\.\d+)?)\s*\)"
                       r"(?:[^\"\u201c]*labell?ed\s*" + QUOTED.pattern + r")?", re.I)
VERTICAL_DROP = re.compile(r"\bvertical\b[^.]*?\bfrom\s+each\s+\w+\s+cent(?:re|er)\b[^.]*?\bdown\s+to\b", re.I)
POLYLINE = re.compile(r"\bfrom\s*\(\s*(-?\d+(?:\.\d+)?)\s*[,;\s]\s*(-?\d+(?:\.\d+)?)\s*\)\s*to\s*"
                      r"\(\s*(-?\d+(?:\.\d+)?)\s*[,;\s]\s*(-?\d+(?:\.\d+)?)\s*\)"
                      r"(?:\s*then\s+(?:up|down|across)?\s*to\s*\(\s*(-?\d+(?:\.\d+)?)\s*[,;\s]\s*"
                      r"(-?\d+(?:\.\d+)?)\s*\))?", re.I)
LINE = re.compile(r"\bline\b[^()]*?\(\s*(-?\d+(?:\.\d+)?)\s*[,;\s]\s*(-?\d+(?:\.\d+)?)\s*\)\s*to\s*"
                  r"\(\s*(-?\d+(?:\.\d+)?)\s*[,;\s]\s*(-?\d+(?:\.\d+)?)\s*\)", re.I)
# The same statements without the brackets, which is how they are often typed:
# "line from 10,20 to 100,120", "rectangle at 10,20 size 100x50", "circle
# radius 25 at (100,100)". An item that states its own numbers is not prose just
# because it left the brackets out.
POINT_BARE = r"(?<![\d.])(-?\d+(?:\.\d+)?)\s*[,;\u060c]\s*(-?\d+(?:\.\d+)?)(?![\d.])"
RECT_AT_BARE = re.compile(r"(?:rect(?:angle)?\s+)?(\d+(?:\.\d+)?)\s*[x\u00d7]\s*(\d+(?:\.\d+)?)\s*"
                          r"(?:mm\s*)?at\s+" + POINT_BARE, re.I)
RECT_POINT_SIZE = re.compile(r"at\s*\(\s*(-?\d+(?:\.\d+)?)\s*[,;\u060c]\s*(-?\d+(?:\.\d+)?)\s*\)"
                             r"\s*,?\s*(?:size\s*)?(\d+(?:\.\d+)?)\s*[x\u00d7]\s*(\d+(?:\.\d+)?)", re.I)
LINE_BARE = re.compile(r"\bline\b[^()]*?\bfrom\s+" + POINT_BARE + r"\s*to\s+" + POINT_BARE, re.I)
LINE_DASH = re.compile(r"\bline\b[^()]*?\(\s*(-?\d+(?:\.\d+)?)\s*[,;\u060c]\s*(-?\d+(?:\.\d+)?)\s*\)"
                       r"\s*[-\u2013\u2014]\s*\(\s*(-?\d+(?:\.\d+)?)\s*[,;\u060c]\s*"
                       r"(-?\d+(?:\.\d+)?)\s*\)", re.I)
CIRCLE_RADIUS_AT = re.compile(r"\bcircle\b[^()]*?\bradius\s*=?\s*(\d+(?:\.\d+)?)[^()]*?\bat\s*"
                              r"\(\s*(-?\d+(?:\.\d+)?)\s*[,;\u060c]\s*(-?\d+(?:\.\d+)?)\s*\)", re.I)
CIRCLE_AT_R = re.compile(r"\bcircle\b[^()]*?\bat\s*\(\s*(-?\d+(?:\.\d+)?)\s*[,;\u060c]\s*"
                         r"(-?\d+(?:\.\d+)?)\s*\)[^.]*?\br\s*=?\s*(\d+(?:\.\d+)?)", re.I)
TEXT_LINES = re.compile(r"\b(\d+|one|two|three|four|five|six)\s+lines?\s+of\s+text"
                        r"(?:\s+height\s*=?\s*(\d+(?:\.\d+)?))?(?:\s+below\s+it)?"
                        r"(?:\s+at\s+(\d+(?:\.\d+)?)\s*mm\s*(?:spacing|apart))?", re.I)
SPACING = re.compile(r"(\d+(?:\.\d+)?)\s*mm\s*(?:spacing|apart)", re.I)


def _count(word: str) -> int | None:
    word = (word or "").strip().lower()
    return int(word) if word.isdigit() else WORDS.get(word)


@dataclass(frozen=True)
class Requirement:
    id: str
    index: int
    text: str
    kind: str
    params: Mapping[str, Any] = field(default_factory=dict)
    refs: tuple[str, ...] = ()
    needs_input: str = ""

    def to_dict(self) -> dict:
        return {"id": self.id, "item": self.index, "kind": self.kind, "text": self.text,
                "params": dict(self.params), "refs": list(self.refs), "needs_input": self.needs_input}


def states_geometry(prompt: str) -> bool:
    """Does the request carry a point or a size of its own?

    The requirement executor and the rule parser both read numbers. A request
    with no numbers anywhere in it cannot be laid out by code, and pretending
    otherwise is how a sheet of stacked lines gets drawn: this is the question
    the router asks before choosing a planner.
    """
    return bool(GEOMETRY.search(QUOTED.sub("", prompt or "")))


def split_items(prompt: str) -> list[dict]:
    items: list[dict] = []
    for line in (prompt or "").splitlines():
        found = ITEM_LINE.match(line)
        if found and not found.group(2).strip().rstrip(".").isdecimal():
            number = found.group(1)
            items.append({"index": int(number) if number else len(items) + 1, "text": found.group(2).strip()})
    return items


def _last(so_far: Sequence[Requirement], *kinds: str) -> Requirement | None:
    for req in reversed(so_far):
        if req.kind in kinds:
            return req
    return None


def extract(prompt: str) -> list[Requirement]:
    """The request as atomic requirements with stable ids, in request order."""
    out: list[Requirement] = []
    for item in split_items(prompt):
        rows = _parse_item(item["index"], item["text"], out)
        if len(out) + len(rows) > MAX_REQUIREMENTS:
            out.append(Requirement(f"R{len(out)+1}", item["index"], item["text"], "unparsed",
                                   {"remaining": f"requirement limit {MAX_REQUIREMENTS}; split at this item"}))
            break
        out.extend(rows)
    return out


def _parse_item(index: int, text: str, so_far: Sequence[Requirement]) -> list[Requirement]:
    found: list[Requirement] = []
    work = text

    def add(kind: str, params: dict, refs: tuple[str, ...] = (), needs_input: str = "") -> Requirement:
        req = Requirement(id=f"R{len(so_far) + len(found) + 1}", index=index, text=text,
                          kind=kind, params=params, refs=refs, needs_input=needs_input)
        found.append(req)
        return req

    def cut(match: re.Match) -> None:
        nonlocal work
        work = work[:match.start()] + " " * (match.end() - match.start()) + work[match.end():]

    from .arabic_requirements import AR, parse as parse_arabic
    if AR.search(QUOTED.sub("", text)):
        parse_arabic(text, add)
        if not found:
            add("unparsed", {})
        return found

    for match in TEXT.finditer(work):
        value, height, x, y = match.groups()
        add("text", {"value": value, "height": float(height) if height else None,
                     "x": float(x), "y": float(y)})
        cut(match)

    for match in BARE_TEXT.finditer(work):
        value, height, x, y = match.groups()
        add("text", {"value": value, "height": float(height) if height else None,
                     "x": float(x), "y": float(y)})
        cut(match)

    for match in TEXT_LINES.finditer(work):
        count = _count(match.group(1)) or 0
        height = float(match.group(2)) if match.group(2) else None
        spacing = float(match.group(3)) if match.group(3) else None
        if spacing is None:
            spacing_match = SPACING.search(text)
            spacing = float(spacing_match.group(1)) if spacing_match else None
        anchor = _last(found, "text") or _last(so_far, "text")
        values = QUOTED.findall(text)
        anchor_here = any(anchor is req for req in found)
        body = values[1:] if (anchor_here and values) else list(values)
        missing = "" if len(body) >= count else (
            f"{count} line(s) of text are asked for and the request gives no text for them "
            "(write the lines in quotes, e.g. \"NOTE ONE\", \"NOTE TWO\", \"NOTE THREE\")")
        add("text_lines", {"count": count, "height": height, "spacing": spacing, "values": body},
            refs=(anchor.id,) if anchor else (), needs_input=missing)
        cut(match)
        # The quoted note values were consumed as data by the relative clause.
        for quoted in QUOTED.finditer(work, match.end()):
            if quoted.group(1) in body:
                cut(quoted)

    for match in VERTICAL_DROP.finditer(work):
        circles = _last(found, "circles") or _last(so_far, "circles")
        header = _last(found, "line") or _last(so_far, "line")
        add("vertical_drop", {"centres": list((circles.params.get("centres") if circles else []) or []),
                              "header_y": (header.params.get("y1") if header else None)},
            refs=tuple(req.id for req in (circles, header) if req))
        cut(match)

    for match in DIMENSION.finditer(work):
        groups = match.groups()
        add("dimension", {"x1": float(groups[0]), "y1": float(groups[1]),
                          "x2": float(groups[2]), "y2": float(groups[3]),
                          "label": groups[4] if len(groups) > 4 else None})
        cut(match)

    for match in ONE_CIRCLE.finditer(work):
        add("circles", {"radius": float(match.group(1)), "count": 1,
                        "centres": [[float(match.group(2)), float(match.group(3))]]})
        cut(match)

    for match in CIRCLES.finditer(work):
        count = _count(match.group(1)) or 1
        radius = float(match.group(2))
        rest = match.group(3)
        centres = [[float(x), float(y)] for x, y in POINT.findall(rest)]
        if not centres:
            listed = X_LIST.search(rest)
            header = _last(found, "line") or _last(so_far, "line")
            header_y = float(header.params.get("y1")) if header else None
            if listed and header_y is not None:
                centres = [[float(value), header_y]
                           for value in re.findall(r"-?\d+(?:\.\d+)?", listed.group(1))]
        add("circles", {"radius": radius, "count": count, "centres": centres})
        # Only the part that named the centres is consumed: what follows on the
        # same line can be another requirement ("each with a concentric circle
        # r 20"), and consuming the rest of the line is how that one vanished.
        points = list(POINT.finditer(rest))
        if points:
            keep = match.start(3) + points[-1].end()
            work = work[:match.start()] + " " * (keep - match.start()) + work[keep:]
        else:
            cut(match)

    for match in CONCENTRIC.finditer(work):
        circles = _last(found, "circles") or _last(so_far, "circles")
        centres = list((circles.params.get("centres") if circles else []) or [])
        add("circles", {"radius": float(match.group(1)), "count": len(centres) or 1, "centres": centres},
            refs=(circles.id,) if circles else ())
        cut(match)

    for match in LINE.finditer(work):
        groups = match.groups()
        add("line", {"x1": float(groups[0]), "y1": float(groups[1]),
                     "x2": float(groups[2]), "y2": float(groups[3])})
        cut(match)

    for match in LINE_DASH.finditer(work):
        groups = match.groups()
        add("line", {"x1": float(groups[0]), "y1": float(groups[1]),
                     "x2": float(groups[2]), "y2": float(groups[3])})
        cut(match)

    for match in LINE_BARE.finditer(work):
        groups = match.groups()
        add("line", {"x1": float(groups[0]), "y1": float(groups[1]),
                     "x2": float(groups[2]), "y2": float(groups[3])})
        cut(match)

    for match in CIRCLE_RADIUS_AT.finditer(work):
        radius, x, y = match.groups()
        add("circles", {"radius": float(radius), "count": 1,
                        "centres": [[float(x), float(y)]]})
        cut(match)

    for match in CIRCLE_AT_R.finditer(work):
        x, y, radius = match.groups()
        add("circles", {"radius": float(radius), "count": 1,
                        "centres": [[float(x), float(y)]]})
        cut(match)

    for match in POLYLINE.finditer(work):
        groups = match.groups()
        points = [[float(groups[i]), float(groups[i + 1])] for i in range(0, len(groups), 2)
                  if groups[i] is not None]
        if len(points) >= 2:
            add("polyline", {"points": points})
            cut(match)

    for pattern in (RECT_AT, RECT_SIZE):
        for match in pattern.finditer(work):
            groups = match.groups()
            if pattern is RECT_AT:
                width, height, x, y = (float(value) for value in groups[:4])
            else:
                x, y, width, height = (float(value) for value in groups[:4])
            add("rectangle", {"x": x, "y": y, "width": width, "height": height})
            cut(match)

    for match in RECT_POINT_SIZE.finditer(work):
        x, y, width, height = (float(value) for value in match.groups()[:4])
        add("rectangle", {"x": x, "y": y, "width": width, "height": height})
        cut(match)

    for match in RECT_AT_BARE.finditer(work):
        width, height, x, y = (float(value) for value in match.groups()[:4])
        add("rectangle", {"x": x, "y": y, "width": width, "height": height})
        cut(match)

    for match in TAIL.finditer(work):
        previous = _last(found, "line", "polyline")
        x, y = float(match.group(1)), float(match.group(2))
        start = (previous.params["x2"], previous.params["y2"]) if previous and previous.kind == "line" \
            else ((previous.params["points"][-1][0], previous.params["points"][-1][1])
                  if previous else None)
        if start:
            add("line", {"x1": start[0], "y1": start[1], "x2": x, "y2": y})
            cut(match)

    if not found:
        add("unparsed", {"remaining": " ".join(work.split())[:200]})
    elif re.search(r'[()"“”]|\d\s*[x×]\s*\d|\b(?:arc|ellipse|spline|hatch|fillet|chamfer)\b', work, re.I):
        add("unparsed", {"remaining": " ".join(work.split())[:200]})
    return found


TAIL = re.compile(r"\bthen\s+(?:up|down|across)?\s*to\s*\(\s*(-?\d+(?:\.\d+)?)\s*[,;\s]\s*"
                  r"(-?\d+(?:\.\d+)?)\s*\)", re.I)


# -- assertions ------------------------------------------------------------

def _coords(op: Mapping[str, Any]) -> list[tuple[float, float]]:
    kind = str(op.get("op") or "")
    if kind in ("rectangle", "rounded_rectangle", "text", "slot"):
        return [(float(op.get("x", 0.0)), float(op.get("y", 0.0)))]
    if kind in ("circle", "arc", "semicircle", "bolt_circle"):
        return [(float(op.get("cx", 0.0)), float(op.get("cy", 0.0)))]
    if kind in ("line", "dimension"):
        return [(float(op.get("x1", 0.0)), float(op.get("y1", 0.0))),
                (float(op.get("x2", 0.0)), float(op.get("y2", 0.0)))]
    if kind == "polyline":
        return [(float(px), float(py)) for px, py in op.get("points") or []]
    return []


def _near(a, b, tol: float = TOL) -> bool:
    return abs(a[0] - b[0]) <= tol and abs(a[1] - b[1]) <= tol


def _segments(ops: Iterable[Mapping[str, Any]]):
    for op in ops:
        kind = str(op.get("op"))
        if kind in ("line", "dimension"):
            yield ((float(op.get("x1", 0.0)), float(op.get("y1", 0.0))),
                   (float(op.get("x2", 0.0)), float(op.get("y2", 0.0))))
        elif kind == "polyline":
            points = [(float(px), float(py)) for px, py in op.get("points") or []]
            yield from zip(points, points[1:])


def _has_segment(ops, a, b, tol: float = TOL) -> bool:
    return any((_near(a, s[0], tol) and _near(b, s[1], tol)) or
               (_near(a, s[1], tol) and _near(b, s[0], tol)) for s in _segments(ops))


def _texts(ops: Iterable[Mapping[str, Any]]):
    return [op for op in ops if str(op.get("op")) == "text" and str(op.get("value") or "").strip()]


def _text_box(op: Mapping[str, Any]):
    """A text's box: the origin is the baseline, the glyphs rise from it."""
    x, y = float(op.get("x", 0.0)), float(op.get("y", 0.0))
    height = float(op.get("height", 2.5))
    return x, y, x + height * 0.62 * max(1, len(str(op.get("value") or ""))), y + height


def _boxes_meet(a, b, pad: float = 0.0) -> bool:
    return not (a[2] + pad < b[0] or b[2] + pad < a[0] or a[3] + pad < b[1] or b[3] + pad < a[1])


def check(req: Requirement, ops: Sequence[Mapping[str, Any]]) -> list[dict]:
    """Every assertion this requirement makes, each with a yes or a no."""
    out: list[dict] = []

    def assertion(name: str, ok: bool, detail: str = "") -> None:
        out.append({"check": name, "ok": bool(ok), "detail": detail})

    kind, params = req.kind, dict(req.params)
    if kind == "unparsed":
        return out
    if kind == "rectangle":
        hit = [op for op in ops if str(op.get("op")) in ("rectangle", "rounded_rectangle")
               and abs(float(op.get("width", 0.0)) - params["width"]) <= TOL
               and abs(float(op.get("height", 0.0)) - params["height"]) <= TOL]
        assertion(f"a {params['width']:g}x{params['height']:g} rectangle", bool(hit),
                  "none is drawn")
        assertion(f"its corner at ({params['x']:g},{params['y']:g})",
                  any(_near((float(op.get("x", 0.0)), float(op.get("y", 0.0))),
                            (params["x"], params["y"]), NEAR) for op in hit),
                  "it is drawn at another corner")
    elif kind == "circles":
        circles = [op for op in ops if str(op.get("op")) == "circle"
                   and abs(float(op.get("radius", 0.0)) - params["radius"]) <= TOL]
        assertion(f"{params['count']} circle(s) of r {params['radius']:g}",
                  len(circles) >= params["count"], f"{len(circles)} drawn")
        for centre in params.get("centres") or []:
            assertion(f"a centre at ({centre[0]:g},{centre[1]:g})",
                      any(_near((float(op.get("cx", 0.0)), float(op.get("cy", 0.0))), centre, NEAR)
                          for op in circles),
                      "nothing is drawn there")
    elif kind == "line":
        a, b = (params["x1"], params["y1"]), (params["x2"], params["y2"])
        assertion(f"a line from ({a[0]:g},{a[1]:g}) to ({b[0]:g},{b[1]:g})", _has_segment(ops, a, b),
                  "no segment joins those two points")
    elif kind == "polyline":
        points = [(float(px), float(py)) for px, py in params["points"]]
        for a, b in zip(points, points[1:]):
            assertion(f"a segment from ({a[0]:g},{a[1]:g}) to ({b[0]:g},{b[1]:g})",
                      _has_segment(ops, a, b), "missing")
    elif kind == "text":
        want = str(params["value"]).strip().casefold()
        hits = [op for op in _texts(ops) if str(op.get("value") or "").strip().casefold() == want]
        assertion(f'text "{params["value"]}"', bool(hits), "not drawn")
        if hits:
            assertion(f"its baseline at ({params['x']:g},{params['y']:g})",
                      any(_near((float(op.get("x", 0.0)), float(op.get("y", 0.0))),
                                (params["x"], params["y"]), NEAR) for op in hits),
                      "drawn at another position")
            if params.get("height"):
                # A rule may raise a label above the height the brief asked for
                # (a project minimum text size, from feedback). Smaller is still
                # a failure; larger is the rule doing its job.
                asked = float(params["height"])
                assertion(f"height {asked:g} or the project minimum, whichever is larger",
                          any(float(op.get("height", 0.0)) + TOL >= asked for op in hits),
                          "drawn smaller than the brief asked for")
    elif kind == "dimension":
        a, b = (params["x1"], params["y1"]), (params["x2"], params["y2"])
        assertion(f"a dimension from ({a[0]:g},{a[1]:g}) to ({b[0]:g},{b[1]:g})",
                  _has_segment(ops, a, b), "no dimension spans those points")
        label = params.get("label")
        if label:
            hits = [op for op in ops if str(op.get("op")) == "dimension" and op.get("value")
                    and str(op.get("value")).strip() == str(label).strip()]
            texts = [op for op in _texts(ops) if str(op.get("value") or "").strip() == str(label).strip()]
            assertion(f'the label "{label}" on the dimension', bool(hits or texts),
                      "the dimension is drawn without its number")
            # The number has to sit on the line it measures, not float elsewhere.
            if hits or texts:
                line_box = (min(a[0], b[0]), min(a[1], b[1]) - 1.0, max(a[0], b[0]), max(a[1], b[1]) + 1.0)
                boxes = [_text_box(op) for op in texts]
                boxes += [_text_box({"x": (a[0] + b[0]) / 2, "y": a[1], "value": label,
                                     "height": float(op.get("height", 2.5))}) for op in hits]
                assertion("the label touches its dimension line",
                          any(_boxes_meet(box, line_box, pad=1.5) for box in boxes),
                          "the number is not on the line it measures")
    elif kind == "vertical_drop":
        header_y = params.get("header_y")
        centres = [(float(cx), float(cy)) for cx, cy in params.get("centres") or []]
        assertion("a header line to drop down to", header_y is not None, "the header is not drawn")
        for cx, cy in centres:
            vertical = any(abs(a[0] - b[0]) <= NEAR and _near(a, (cx, cy), NEAR)
                           and abs(b[1] - float(header_y)) <= NEAR for a, b in _segments(ops))
            diagonal = any(abs(a[0] - b[0]) > NEAR and (_near(a, (cx, cy), NEAR) or _near(b, (cx, cy), NEAR))
                           and (abs(a[1] - float(header_y)) <= NEAR or abs(b[1] - float(header_y)) <= NEAR)
                           for a, b in _segments(ops))
            assertion(f"a vertical drop line from ({cx:g},{cy:g}) down to y={float(header_y):g}", vertical,
                      "the line that reaches the header is diagonal" if diagonal else "not drawn")
    elif kind == "text_lines":
        if req.needs_input:
            return out
        values = [str(value) for value in params.get("values") or []]
        for value in values:
            assertion(f'text "{value}"', any(str(op.get("value") or "").strip().casefold() == value.casefold()
                                             for op in _texts(ops)), "not drawn")
        height = params.get("height")
        spacing = params.get("spacing")
        if height and spacing:
            rows = [op for op in _texts(ops) if abs(float(op.get("height", 0.0)) - height) <= TOL]
            assertion(f"{len(values)} line(s) at height {height:g}", len(rows) >= len(values),
                      f"{len(rows)} drawn")
    return out


# -- resolving a plan against the requirements -----------------------------

def resolve_raw(raw: Any, requirements: Sequence[Requirement] | None = None) -> dict:
    """Turn ``ref`` + offset into an absolute position, once, before validation.

    A planner is not asked to compute a derived coordinate ("below the previous
    text by 8 mm"). It references the element and the offset; this is where the
    arithmetic happens, and it is the same arithmetic every time.
    """
    if not isinstance(raw, Mapping):
        return raw
    operations = raw.get("operations")
    if not isinstance(operations, list):
        return dict(raw)
    by_requirement: dict[str, Mapping[str, Any]] = {}
    for op in operations:
        if isinstance(op, Mapping) and op.get("requirement"):
            by_requirement.setdefault(str(op["requirement"]), op)
    by_id = {req.id: req for req in requirements or ()}
    out: list[dict] = []
    for op in operations:
        if not isinstance(op, Mapping):
            out.append(op)
            continue
        item = dict(op)
        ref = item.pop("ref", None)
        if ref is None:
            out.append(item)
            continue
        anchor = by_requirement.get(str(ref))
        if anchor is not None:
            base = (float(anchor.get("x", anchor.get("cx", 0.0))),
                    float(anchor.get("y", anchor.get("cy", 0.0))))
        elif str(ref) in by_id and "x" in by_id[str(ref)].params:
            base = (float(by_id[str(ref)].params["x"]), float(by_id[str(ref)].params["y"]))
        else:
            out.append(item)
            continue
        dx, dy = float(item.pop("dx", 0.0)), float(item.pop("dy", 0.0))
        if str(item.get("op")) in ("circle", "arc", "semicircle", "bolt_circle", "slot"):
            item["cx"], item["cy"] = round(base[0] + dx, 6), round(base[1] + dy, 6)
        else:
            item["x"], item["y"] = round(base[0] + dx, 6), round(base[1] + dy, 6)
        item["resolved_from"] = str(ref)
        out.append(item)
    resolved = dict(raw)
    resolved["operations"] = out
    return resolved


# -- the audit -------------------------------------------------------------

def audit(prompt: str, spec: Any) -> dict:
    """Compare the plan to the requirements, requirement by requirement."""
    requirements = extract(prompt)
    if not requirements:
        return {"applicable": False, "mode": "none",
                "reason": "the request has no enumerated items to check", "items": [],
                "requirements": [],
                "counts": {"requested": 0, "verified": 0, "missing": 0,
                           "needs_input": 0, "unverified": 0}, "not_drawn": 0}
    ops = list(getattr(spec, "operations", ()) or ())
    declared = any(op.get("requirement") for op in ops)
    rows: list[dict] = []
    for req in requirements:
        scope = [op for op in ops if str(op.get("requirement") or "") == req.id] if declared else ops
        if declared and not scope:
            results = [{"check": f"{req.kind} for {req.id}", "ok": False,
                        "detail": "the plan declares no operation for this requirement"}]
        else:
            results = check(req, scope)
        failed = [row for row in results if not row["ok"]]
        if req.needs_input:
            status = "needs_input"
        elif failed:
            status = "missing"
        elif results:
            status = "verified"
        else:
            status = "unverified"
        rows.append({"requirement": req, "status": status, "assertions": results,
                     "problems": [f"{row['check']}: {row['detail']}".strip(": ") for row in failed]})

    items: list[dict] = []
    order = {"missing": 3, "needs_input": 2, "unverified": 1, "verified": 0}
    for item in split_items(prompt):
        own = [row for row in rows if row["requirement"].index == item["index"]]
        status = max((row["status"] for row in own), key=lambda name: order[name], default="unverified")
        items.append({
            "index": item["index"], "text": item["text"], "status": status,
            "requirement_ids": [row["requirement"].id for row in own],
            "checked": [assertion["check"] for row in own for assertion in row["assertions"]],
            "problems": [problem for row in own for problem in row["problems"]],
            "needs_input": next((row["requirement"].needs_input for row in own
                                 if row["requirement"].needs_input), ""),
        })
    counts = {"requested": len(items)}
    for name in ("verified", "missing", "needs_input", "unverified"):
        counts[name] = sum(1 for row in items if row["status"] == name)
    return {"applicable": True, "mode": "declared" if declared else "matched",
            "items": items,
            "requirements": [{"id": row["requirement"].id, "item": row["requirement"].index,
                              "kind": row["requirement"].kind, "status": row["status"],
                              "params": dict(row["requirement"].params),
                              "refs": list(row["requirement"].refs),
                              "assertions": row["assertions"]} for row in rows],
            "counts": counts, "not_drawn": counts["missing"] + counts["needs_input"]}


def summary(report: Mapping[str, Any], repairs: Sequence[Mapping[str, Any]] = ()) -> dict:
    """The short form written into the job status and shown on the job card."""
    counts = dict(report.get("counts") or {})
    return {
        "applicable": bool(report.get("applicable")),
        "mode": report.get("mode", "none"),
        "counts": counts,
        "not_drawn": int(report.get("not_drawn") or 0),
        "items": [{"index": row["index"], "status": row["status"], "text": row["text"][:200],
                   "requirement_ids": row.get("requirement_ids", []),
                   "problems": row["problems"], "needs_input": row.get("needs_input", "")}
                  for row in report.get("items") or [] if row["status"] in ("missing", "needs_input")],
        "requirements": len(report.get("requirements") or []),
        "repairs": list(repairs),
    }


# -- drawing the requirements without a model ------------------------------

def build(requirements: Sequence[Requirement], *, units: str = "unitless") -> tuple[list[dict], list[Requirement]]:
    """Draw every requirement from its own type and parameters.

    This is the part that makes the result repeatable: a requirement that states
    its geometry is drawn by this function, not by a model. A 7B model does not
    have to remember item 11 or compute where item 12 sits, because neither is
    its job any more. Anything this function cannot draw is returned as
    unresolved, with its id, so the caller can ask a model for exactly that
    line instead of the whole sheet.
    """
    ops: list[dict] = []
    unresolved: list[Requirement] = []
    anchors: dict[str, tuple[float, float]] = {}
    for req in requirements:
        params = dict(req.params)
        rid = req.id
        if req.kind == "rectangle":
            ops.append({"op": "rectangle", "x": params["x"], "y": params["y"],
                        "width": params["width"], "height": params["height"], "requirement": rid})
        elif req.kind == "circles":
            centres = [tuple(centre) for centre in params.get("centres") or []]
            if not centres:
                unresolved.append(req)
                continue
            for cx, cy in centres:
                ops.append({"op": "circle", "cx": cx, "cy": cy, "radius": params["radius"],
                            "requirement": rid})
            anchors[rid] = centres[0]
        elif req.kind == "line":
            ops.append({"op": "line", "x1": params["x1"], "y1": params["y1"],
                        "x2": params["x2"], "y2": params["y2"], "requirement": rid})
        elif req.kind == "polyline":
            ops.append({"op": "polyline", "points": [list(point) for point in params["points"]],
                        "requirement": rid})
        elif req.kind == "text":
            op = {"op": "text", "x": params["x"], "y": params["y"], "value": params["value"],
                  "requirement": rid}
            if params.get("height"):
                op["height"] = params["height"]
            ops.append(op)
            anchors[rid] = (params["x"], params["y"])
        elif req.kind == "dimension":
            op = {"op": "dimension", "x1": params["x1"], "y1": params["y1"],
                  "x2": params["x2"], "y2": params["y2"], "requirement": rid}
            if params.get("label"):
                op["value"] = params["label"]
            ops.append(op)
        elif req.kind == "vertical_drop":
            header_y = params.get("header_y")
            if header_y is None:
                unresolved.append(req)
                continue
            for cx, cy in params.get("centres") or []:
                ops.append({"op": "line", "x1": cx, "y1": cy, "x2": cx, "y2": float(header_y),
                            "requirement": rid})
        elif req.kind == "text_lines":
            values = [str(value) for value in params.get("values") or []]
            spacing = float(params.get("spacing") or 0.0)
            anchor = anchors.get((req.refs or ("",))[0])
            if not values or not spacing or anchor is None:
                unresolved.append(req)
                continue
            height = float(params.get("height") or 3.0)
            for index, value in enumerate(values):
                ops.append({"op": "text", "x": anchor[0], "y": round(anchor[1] - spacing * (index + 1), 6),
                            "value": value, "height": height, "requirement": rid,
                            "resolved_from": (req.refs or ("",))[0]})
        else:
            unresolved.append(req)
    return ops, unresolved


def executable(requirements: Sequence[Requirement]) -> list[Requirement]:
    """The requirements that need no model: every one ``build`` can draw."""
    _, unresolved = build(requirements)
    blocked = {id(req) for req in unresolved}
    return [req for req in requirements if id(req) not in blocked]
