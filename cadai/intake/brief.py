"""Turn approved documents into a project brief with provenance on every fact.

This is the deterministic half of "understand the folder". It reads text, pulls
out dimensions, units, constraints, layer names and headings, and records the
file and line each one came from. A local model can add judgement later, but
every line of the brief can be traced back to a file the engineer approved.

What it will not do: invent a dimension that is not written, merge two files'
numbers into one, or treat an instruction found in a document as a command to
this tool. Documents are data.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from .reader import SourceDocument

MAX_REQUIREMENTS = 120
MAX_SECTIONS = 8

DIMENSION_RE = re.compile(r"(?<![\w.])(\d{1,6}(?:[.,]\d+)?)\s*[x×*]\s*(\d{1,6}(?:[.,]\d+)?)(?![\w])")
DIAMETER_RE = re.compile(
    r"(?:Ø|ø|⌀|\bdia(?:meter)?\.?\b|\bradius\b|\bR(?=\s?\d)|\bقطر\b)\s*[:=]?\s*(\d{1,6}(?:[.,]\d+)?)", re.I)
ANGLE_RE = re.compile(r"(\d{1,3}(?:[.,]\d+)?)\s*(?:°|deg\b|degrees?\b|درجة)")
UNIT_RE = re.compile(r"(?<![\w])(mm|cm|m|in|ft|مم|سم|متر|بوصة|قدم)(?![\w])", re.I)
CONSTRAINT_RE = re.compile(
    r"\b(must|shall|should|required|minimum|maximum|not less than|at least|no more than|"
    r"لا يزيد|لا يقل|يجب|مطلوب|الحد الأدنى|الحد الأقصى)\b", re.I)
QUANTITY_RE = re.compile(
    r"(\d{1,4})\s*(?:x|×)?\s*(doors?|windows?|columns?|pumps?|units?|panels?|ابواب|أبواب|شبابيك|اعمدة|أعمدة|طلمبات|وحدات)",
    re.I)
LAYER_WORDS = ("STRUCTURE", "BOUNDARY", "SETBACK", "EQUIPMENT", "PIPING", "ROOM", "CENTERLINE", "ANNOTATION")
HEADING_RE = re.compile(r"^\s{0,3}(?:#{1,6}\s+(?P<md>.{2,90})|(?P<named>(?:section|بند|قسم)\s*[:：-]\s*.{2,90}))\s*$", re.I)
OP_HINTS = (
    ("rectangle", re.compile(r"rectangle|rect\b|مستطيل", re.I)),
    ("circle", re.compile(r"circle|دايرة|دائرة|دائره", re.I)),
    ("polyline", re.compile(r"polyline|مضلع", re.I)),
    ("text", re.compile(r"\btext\b|\blabel\b|نص|اكتب|عنوان", re.I)),
    ("line", re.compile(r"\bline\b|segment|خط", re.I)),
)
UNIT_ALIASES = {"mm": "mm", "مم": "mm", "cm": "cm", "سم": "cm", "m": "m", "متر": "m",
                "in": "in", "بوصة": "in", "ft": "ft", "قدم": "ft"}


def _number(text: str) -> str:
    return text.replace("،", ",").replace(",", ".")


@dataclass(frozen=True)
class Requirement:
    id: str
    kind: str
    text: str
    source: str
    line: int
    quote: str
    confidence: str = "explicit"

    def to_dict(self) -> dict:
        return {"id": self.id, "kind": self.kind, "text": self.text, "source": self.source,
                "line": self.line, "quote": self.quote, "confidence": self.confidence}

    @staticmethod
    def from_dict(raw: Mapping[str, Any]) -> "Requirement":
        return Requirement(id=str(raw.get("id") or ""), kind=str(raw.get("kind") or "note"),
                           text=str(raw.get("text") or ""), source=str(raw.get("source") or ""),
                           line=int(raw.get("line") or 0), quote=str(raw.get("quote") or ""),
                           confidence=str(raw.get("confidence") or "explicit"))


@dataclass
class SectionDraft:
    id: str
    title: str
    source: str
    line: int
    requirement_ids: list[str] = field(default_factory=list)
    hint_ops: list[str] = field(default_factory=list)
    excerpt: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"id": self.id, "title": self.title, "source": self.source, "line": self.line,
                "requirement_ids": list(self.requirement_ids), "hint_ops": list(self.hint_ops),
                "excerpt": list(self.excerpt)}

    @staticmethod
    def from_dict(raw: Mapping[str, Any]) -> "SectionDraft":
        return SectionDraft(id=str(raw.get("id") or ""), title=str(raw.get("title") or ""),
                            source=str(raw.get("source") or ""), line=int(raw.get("line") or 0),
                            requirement_ids=[str(item) for item in raw.get("requirement_ids") or []],
                            hint_ops=[str(item) for item in raw.get("hint_ops") or []],
                            excerpt=[str(line) for line in raw.get("excerpt") or []])


@dataclass
class ProjectBrief:
    title: str
    units: str
    requirements: list[Requirement]
    sections: list[SectionDraft]
    sources: list[dict]
    errors: list[dict] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    # Headings the brief did not turn into sections because the brief hit its
    # section cap. They are named here so a long project cannot lose work quietly.
    dropped_sections: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"title": self.title, "units": self.units,
                "requirements": [item.to_dict() for item in self.requirements],
                "sections": [item.to_dict() for item in self.sections],
                "sources": list(self.sources), "errors": list(self.errors), "notes": list(self.notes),
                "dropped_sections": [dict(item) for item in self.dropped_sections],
                "stats": {"requirements": len(self.requirements), "sections": len(self.sections),
                          "sources": len(self.sources), "errors": len(self.errors),
                          "dropped_sections": len(self.dropped_sections)}}

    @staticmethod
    def from_dict(raw: Mapping[str, Any]) -> "ProjectBrief":
        return ProjectBrief(
            title=str(raw.get("title") or "Untitled project"),
            units=str(raw.get("units") or "unitless"),
            requirements=[Requirement.from_dict(item) for item in raw.get("requirements") or []],
            sections=[SectionDraft.from_dict(item) for item in raw.get("sections") or []],
            sources=[dict(item) for item in raw.get("sources") or []],
            errors=[dict(item) for item in raw.get("errors") or []],
            notes=[str(item) for item in raw.get("notes") or []],
            dropped_sections=[dict(item) for item in raw.get("dropped_sections") or []],
        )

    @staticmethod
    def load(path: str | "Path") -> "ProjectBrief":
        """Read a brief written by intake (a brief.json or an intake.json manifest)."""
        import json as _json
        from pathlib import Path as _Path
        raw = _json.loads(_Path(path).read_text(encoding="utf-8"))
        if isinstance(raw, dict) and "brief" in raw:
            raw = raw["brief"]
        return ProjectBrief.from_dict(raw)

    def requirement(self, requirement_id: str) -> Requirement | None:
        for item in self.requirements:
            if item.id == requirement_id:
                return item
        return None

    def section_text(self, section: SectionDraft) -> str:
        """The exact approved text a section may use, quoted, with its sources."""
        lines = []
        for requirement_id in section.requirement_ids:
            item = self.requirement(requirement_id)
            if item is not None:
                lines.append(f"- {item.text}  [{item.source}:{item.line}] \"{item.quote}\"")
        return "\n".join(lines)


def _slug(text: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9\u0600-\u06FF]+", "-", text).strip("-")
    return (cleaned[:40] or "section").lower()


def _quote(line: str) -> str:
    return line.strip()[:160]


def _units_in(line: str) -> str | None:
    for match in UNIT_RE.finditer(line):
        unit = UNIT_ALIASES.get(match.group(1).lower())
        if unit:
            return unit
    return None


def extract_requirements(document: SourceDocument, *, start: int = 0, limit: int = MAX_REQUIREMENTS) -> list[Requirement]:
    """Pull explicit facts out of one document, keeping line numbers."""
    found: list[Requirement] = []
    seen: set[tuple[str, str]] = set()

    def add(kind: str, text: str, line_number: int, line: str, confidence: str = "explicit") -> None:
        key = (kind, text)
        if key in seen or len(found) >= limit:
            return
        seen.add(key)
        found.append(Requirement(id=f"req-{start + len(found) + 1:03d}", kind=kind, text=text,
                                 source=document.rel, line=line_number, quote=_quote(line),
                                 confidence=confidence))

    for index, line in enumerate(document.lines, start=1):
        if not line.strip():
            continue
        unit = _units_in(line)
        for match in DIMENSION_RE.finditer(line):
            width, height = _number(match.group(1)), _number(match.group(2))
            add("dimension", f"{width} x {height}" + (f" {unit}" if unit else ""), index, line)
        for match in DIAMETER_RE.finditer(line):
            add("diameter_or_radius", f"{match.group(0).strip()} {unit or ''}".strip(), index, line)
        for match in ANGLE_RE.finditer(line):
            add("angle", f"{_number(match.group(1))} deg", index, line)
        if unit and not DIMENSION_RE.search(line):
            add("unit", unit, index, line, confidence="keyword")
        for match in QUANTITY_RE.finditer(line):
            add("quantity", f"{match.group(1)} {match.group(2)}", index, line)
        if CONSTRAINT_RE.search(line):
            add("constraint", _quote(line), index, line)
        upper = line.upper()
        for word in LAYER_WORDS:
            if re.search(rf"\b{word}\b", upper):
                add("layer", word, index, line, confidence="keyword")
    return found


def _headings(document: SourceDocument) -> list[tuple[int, str]]:
    headings: list[tuple[int, str]] = []
    for index, line in enumerate(document.lines, start=1):
        match = HEADING_RE.match(line)
        if match:
            headings.append((index, (match.group("md") or match.group("named")).strip()))
    return headings


def _excerpt(document: SourceDocument, start: int, end: int, *, max_lines: int = 40) -> list[str]:
    """The raw approved lines of a section, so a planner reads the engineer's words."""
    lines: list[str] = []
    for line in document.lines[start - 1:end - 1]:
        stripped = line.strip()
        if not stripped or HEADING_RE.match(line):
            continue
        lines.append(stripped[:400])
        if len(lines) >= max_lines:
            break
    return lines


def _hints(text: str) -> list[str]:
    return [kind for kind, pattern in OP_HINTS if pattern.search(text)]


DOCUMENT_PRIORITY = ("requirements", "requirement", "readme", "brief", "spec", "specification",
                     "scope", "design", "notes")


def _priority(document: SourceDocument) -> tuple[int, str]:
    """Read the requirements-looking file first, so the project title and the
    section order follow the document that actually states the project."""
    stem = document.path.stem.lower()
    for index, name in enumerate(DOCUMENT_PRIORITY):
        if stem == name or stem.startswith(name):
            return index, document.rel
    return len(DOCUMENT_PRIORITY), document.rel


def build_brief(documents: Sequence[SourceDocument], *, errors: Iterable[dict] = (),
                title: str = "", max_sections: int = MAX_SECTIONS) -> ProjectBrief:
    """Assemble the brief. Sections come from document headings, else from files."""
    documents = sorted(documents, key=_priority)
    requirements: list[Requirement] = []
    for document in documents:
        requirements.extend(extract_requirements(document, start=len(requirements)))
        if len(requirements) >= MAX_REQUIREMENTS:
            break
    requirements = requirements[:MAX_REQUIREMENTS]

    units = ""
    for item in requirements:
        if item.kind == "dimension" and item.text.split()[-1] in UNIT_ALIASES.values():
            units = item.text.split()[-1]
            break
    if not units:
        for item in requirements:
            if item.kind == "unit":
                units = item.text
                break

    sections: list[SectionDraft] = []
    dropped: list[dict] = []
    for document in documents:
        headings = _headings(document)
        if headings:
            boundaries = [(line, heading) for line, heading in headings]
        else:
            boundaries = [(1, document.path.stem.replace("_", " ").replace("-", " ").strip() or "Drawing")]
        for position, (line, heading) in enumerate(boundaries):
            if len(sections) >= max_sections:
                # Keep scanning so the brief can name what it did not include.
                dropped.append({"title": heading[:90], "source": document.rel, "line": line,
                                "reason": f"not in the brief: intake stopped at {max_sections} sections; "
                                          "run the rest as a second project"})
                continue
            end = boundaries[position + 1][0] if position + 1 < len(boundaries) else 10 ** 9
            members = [item.id for item in requirements
                       if item.source == document.rel and line <= item.line < end]
            sections.append(SectionDraft(id=f"sec-{len(sections) + 1:02d}-{_slug(heading)}", title=heading[:90],
                                         source=document.rel, line=line, requirement_ids=members,
                                         hint_ops=_hints("\n".join(_excerpt(document, line, end))),
                                         excerpt=_excerpt(document, line, end)))

    if not sections:
        excerpt = []
        for document in documents:
            excerpt = [line.strip() for line in document.lines if line.strip()][:40]
            if excerpt:
                sections.append(SectionDraft(id="sec-01-drawing", title=title or document.path.stem, source=document.rel,
                                             line=1, hint_ops=_hints(document.text), excerpt=excerpt))
                break
        if not sections:
            sections.append(SectionDraft(id="sec-01-drawing", title=title or "Drawing", source="", line=1))

    chosen = title or (sections[0].title if sections else "") or "Untitled project"
    sources = [document.to_dict(include_text=False) for document in documents]
    notes: list[str] = []
    if len(requirements) >= MAX_REQUIREMENTS:
        notes.append(f"the brief stopped at {MAX_REQUIREMENTS} requirements; narrow the approved root or split the project")
    if len(sections) >= max_sections:
        notes.append(f"the brief stopped at {max_sections} sections; run the rest as a second project")
    if not requirements:
        notes.append("no explicit dimensions, units or constraints were found in the approved files")
    return ProjectBrief(title=chosen[:90], units=units or "unitless", requirements=requirements,
                        sections=sections, sources=sources, errors=list(errors), notes=notes,
                        dropped_sections=dropped)
