"""Curated open-source learning sources, used as conventions, not as code.

The engineer asked the tool to learn from open-source projects. In this build
that means three honest things:

1. A curated catalog of real projects, with the licence recorded and the URL
   the note was checked against (``catalog.json``). The catalog ships with the
   tool, so it works offline.
2. Selected entries become *conventions* in the planner's context: short notes
   about how CAD software names layers, orders DXF sections, treats units. They
   never carry dimensions, and no source code is copied.
3. Fetching a source over the network is a separate, opt-in step owned by
   :mod:`cadai.online`. It is off by default and needs one exact approval.

Nothing here trains a model. See ``docs/learning-sources.md``.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from ..retrieval.store import tokens

CATALOG_PATH = Path(__file__).resolve().parent / "catalog.json"
REQUIRED_FIELDS = ("id", "name", "url", "license", "kind", "learn", "tags")


class LearningError(ValueError):
    """Raised when a source selection or the catalog is not usable."""


@dataclass(frozen=True)
class LearningSource:
    id: str
    name: str
    url: str
    license: str
    kind: str
    language: str
    learn: tuple[str, ...]
    tags: tuple[str, ...]

    def to_dict(self) -> dict:
        return {"id": self.id, "name": self.name, "url": self.url, "license": self.license,
                "kind": self.kind, "language": self.language, "learn": list(self.learn),
                "tags": list(self.tags)}

    def document(self) -> str:
        return " ".join([self.name, self.kind, self.language, " ".join(self.tags), " ".join(self.learn)])


@dataclass
class Selection:
    """The sources the engineer chose for one project, with a reason for each."""

    ids: list[str] = field(default_factory=list)
    reason: str = ""

    def to_dict(self) -> dict:
        return {"ids": list(self.ids), "reason": self.reason}


def load_catalog(path: str | Path | None = None) -> list[LearningSource]:
    raw = json.loads(Path(path or CATALOG_PATH).read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or not isinstance(raw.get("sources"), list):
        raise LearningError("the learning catalog needs a 'sources' list")
    sources: list[LearningSource] = []
    seen: set[str] = set()
    for item in raw["sources"]:
        if not isinstance(item, Mapping):
            raise LearningError("each catalog entry must be an object")
        missing = [name for name in REQUIRED_FIELDS if not item.get(name)]
        if missing:
            raise LearningError(f"catalog entry {item.get('id')!r} is missing: {', '.join(missing)}")
        if not str(item["url"]).startswith("https://"):
            raise LearningError(f"catalog entry {item['id']!r} must use an https URL")
        if item["id"] in seen:
            raise LearningError(f"duplicate catalog id {item['id']!r}")
        seen.add(item["id"])
        sources.append(LearningSource(
            id=str(item["id"]), name=str(item["name"]), url=str(item["url"]), license=str(item["license"]),
            kind=str(item["kind"]), language=str(item.get("language") or ""),
            learn=tuple(str(note) for note in item["learn"]), tags=tuple(str(tag) for tag in item["tags"]),
        ))
    if not sources:
        raise LearningError("the learning catalog is empty")
    return sources


def select(query: str, *, tags: Iterable[str] = (), limit: int = 3, catalog: Sequence[LearningSource] | None = None
           ) -> list[LearningSource]:
    """Rank catalog entries against a request. Deterministic, no model."""
    entries = list(catalog if catalog is not None else load_catalog())
    wanted_tags = {str(tag).lower() for tag in tags}
    words = set(tokens(query))
    scored: list[tuple[float, LearningSource]] = []
    for entry in entries:
        haystack = set(tokens(entry.document()))
        score = float(len(words & haystack))
        score += 2.0 * len(wanted_tags & {tag.lower() for tag in entry.tags})
        if query and query.lower() in entry.name.lower():
            score += 1.0
        if score:
            scored.append((score, entry))
    scored.sort(key=lambda pair: (-pair[0], pair[1].id))
    return [entry for _, entry in scored[: max(1, int(limit))]]


def chosen(ids: Iterable[str], *, catalog: Sequence[LearningSource] | None = None) -> list[LearningSource]:
    """Resolve ids the engineer selected, refusing unknown ones instead of ignoring them."""
    entries = {entry.id: entry for entry in (catalog if catalog is not None else load_catalog())}
    resolved: list[LearningSource] = []
    for source_id in ids:
        if source_id not in entries:
            raise LearningError(f"unknown learning source {source_id!r}; known: {', '.join(sorted(entries))}")
        resolved.append(entries[source_id])
    return resolved


def conventions(entries: Sequence[LearningSource], *, limit: int = 8) -> list[str]:
    """Short, dimension-free convention lines for the planner's context."""
    lines: list[str] = []
    for entry in entries:
        for note in entry.learn[:2]:
            if len(lines) >= limit:
                return lines
            lines.append(f"{entry.name} ({entry.license}): {note}")
    return lines


def selection_document(selection: Selection, *, catalog: Sequence[LearningSource] | None = None) -> dict:
    """A record of what was selected, so a job can show where its conventions came from."""
    entries = chosen(selection.ids, catalog=catalog)
    items = [{"text": f"{entry.name} ({entry.license}): {note}", "content_class": "public", "source_id": entry.id}
             for entry in entries for note in entry.learn[:2]]
    return {"reason": selection.reason, "sources": [entry.to_dict() for entry in entries],
            "conventions": conventions(entries), "convention_items": items}


def available_tags(catalog: Sequence[LearningSource] | None = None) -> list[str]:
    entries = catalog if catalog is not None else load_catalog()
    return sorted({tag for entry in entries for tag in entry.tags})
