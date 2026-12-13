"""Read approved text files into bounded, provenance-carrying documents.

Reading is deliberately dumb: bytes become text, and a few cheap facts are
counted (DXF entities, SVG elements, JSON shape). Nothing is imported, nothing
is executed, and no file outside an approved root is opened.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

from ..backends.dxf_backend import count_entities
from .policy import MAX_TEXT_CHARS, ApprovedRoots, FileEntry, IntakeError, _limits

CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
SVG_TAG_RE = re.compile(r"<\s*([A-Za-z][A-Za-z0-9:-]*)")


@dataclass
class SourceDocument:
    root_label: str
    rel: str
    path: Path
    bytes: int
    sha256: str
    text: str
    truncated: bool
    kind: str
    facts: dict = field(default_factory=dict)

    @property
    def lines(self) -> list[str]:
        return self.text.splitlines()

    def to_dict(self, *, include_text: bool = True) -> dict:
        data = {"root": self.root_label, "path": self.rel, "bytes": self.bytes, "sha256": self.sha256,
                "kind": self.kind, "facts": dict(self.facts), "truncated": self.truncated,
                "chars": len(self.text)}
        if include_text:
            data["text"] = self.text
        return data


def _decode(raw: bytes) -> tuple[str, str]:
    for encoding in ("utf-8", "cp1256", "latin-1"):
        try:
            return raw.decode(encoding), encoding
        except UnicodeDecodeError:
            continue
    raise IntakeError("the file is not decodable text")


def read_document(roots: ApprovedRoots, entry: FileEntry, *, limits: Mapping[str, Any] | None = None) -> SourceDocument:
    active = _limits(limits)
    root, path = roots.locate(entry.path)
    if not path.is_file():
        raise IntakeError(f"{path} is not a regular file")
    if not entry.supported:
        raise IntakeError(entry.note or f"{entry.suffix or 'this file type'} cannot be read offline")
    size = path.stat().st_size
    if size > active["max_file_bytes"]:
        raise IntakeError(f"{entry.rel} is {size} bytes, over the {active['max_file_bytes']} byte per-file budget")
    raw = path.read_bytes()[: active["max_file_bytes"] + 1]
    if b"\x00" in raw[:4096]:
        raise IntakeError(f"{entry.rel} looks binary; only text files are read")
    text, encoding = _decode(raw)
    text = CONTROL_RE.sub(" ", text.replace("\r\n", "\n").replace("\r", "\n"))
    truncated = len(text) > MAX_TEXT_CHARS
    text = text[:MAX_TEXT_CHARS]
    facts: dict[str, Any] = {"encoding": encoding}
    suffix = path.suffix.lower()
    if suffix == ".dxf":
        facts["dxf_entities"] = count_entities(text)
        facts["kind"] = "cad_reference"
    elif suffix == ".svg":
        facts["svg_elements"] = len(SVG_TAG_RE.findall(text))
        facts["kind"] = "cad_reference"
    elif suffix == ".json":
        try:
            parsed = json.loads(text)
            facts["json_root"] = type(parsed).__name__
            if isinstance(parsed, dict):
                facts["json_keys"] = sorted(str(key) for key in list(parsed)[:20])
        except json.JSONDecodeError:
            facts["json_root"] = "invalid"
    else:
        facts["kind"] = "text"
    return SourceDocument(root_label=root.label, rel=roots.relative(path), path=path, bytes=size,
                          sha256=hashlib.sha256(raw).hexdigest(), text=text, truncated=truncated,
                          kind="cad_reference" if suffix in (".dxf", ".svg") else "text", facts=facts)


def read_all(roots: ApprovedRoots, entries: list[FileEntry], *, limits: Mapping[str, Any] | None = None
             ) -> tuple[list[SourceDocument], list[dict]]:
    documents: list[SourceDocument] = []
    errors: list[dict] = []
    for entry in entries:
        if not entry.supported:
            errors.append({"path": entry.rel, "root": entry.root_label, "error": entry.note or "unsupported format"})
            continue
        try:
            documents.append(read_document(roots, entry, limits=limits))
        except (IntakeError, OSError) as exc:
            errors.append({"path": entry.rel, "root": entry.root_label, "error": str(exc)})
    return documents, errors
