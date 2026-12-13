"""A bounded local reference library: uploaded files, approved paths, inert links.

Three kinds of reference, one rule: nothing here is fetched, executed or sent.

* **Upload** - the page sends one or more files as base64. Each is size-capped,
  must have a text-ish extension, must decode as text, and is stored as text in
  ``data/library``. No binary is kept, so a stray executable is refused rather
  than copied.
* **Approved path** - a file inside an approved intake root is read once, in
  place, and only its text and provenance are kept. The company folder is never
  written to, and a path outside the approved roots is refused.
* **Link** - an https URL is stored as metadata and never requested. In company
  mode there is no fetch path at all; the public-demo importer in
  :mod:`cadai.online.service` is a separate, approved step.

A reference is marked ``company``, ``public`` or ``synthetic``. Company
references are used by the local planner only; the online payload builder never
sees them.
"""
from __future__ import annotations

import base64
import hashlib
import ipaddress
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence
from urllib.parse import urlsplit

from .config import REPO_ROOT
from .intake.policy import ApprovedRoots, IntakeError
from .online import OnlineRefused, root_contents

MAX_REFS = 60
MAX_FILE_BYTES = 262_144
MAX_TOTAL_BYTES = 2_097_152
MAX_FILES_PER_IMPORT = 20
MAX_TEXT_CHARS = 20_000
MAX_TITLE = 120
CLASSES = ("company", "public", "synthetic")
SUFFIXES = (".md", ".markdown", ".txt", ".rst", ".json", ".csv", ".tsv", ".yaml", ".yml",
            ".toml", ".ini", ".cfg", ".conf", ".dxf", ".svg", ".xml", ".html")
CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
REF_ID_RE = re.compile(r"ref-[0-9a-f]{12}\Z")
NAME_RE = re.compile(r"[^A-Za-z0-9._\- \u0600-\u06FF]+")
HOST_RE = re.compile(r"[a-z0-9]([a-z0-9\-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9\-]{0,61}[a-z0-9])?)+\Z")


class LibraryError(ValueError):
    """A reference could not be added. The message is shown to the engineer."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _clean_text(raw: bytes) -> str:
    if b"\x00" in raw[:4096]:
        raise LibraryError("this file looks binary; the library stores text only")
    for encoding in ("utf-8", "cp1256", "latin-1"):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:  # pragma: no cover - latin-1 never fails
        raise LibraryError("this file is not decodable text")
    text = CONTROL_RE.sub("", text)
    return text[:MAX_TEXT_CHARS]


def _clean_name(name: str) -> str:
    base = Path(str(name or "")).name
    cleaned = NAME_RE.sub("_", base).strip(" ._")[:80]
    return cleaned or "reference.txt"


@dataclass
class Reference:
    id: str
    title: str
    kind: str
    content_class: str
    provenance: str
    added_at: str
    suffix: str = ""
    sha256: str = ""
    bytes: int = 0
    url: str = ""
    note: str = ""
    text: str = ""

    def to_dict(self, *, include_text: bool = False) -> dict:
        data = {"id": self.id, "title": self.title, "kind": self.kind, "content_class": self.content_class,
                "provenance": self.provenance, "added_at": self.added_at, "suffix": self.suffix,
                "sha256": self.sha256, "bytes": self.bytes, "url": self.url, "note": self.note,
                "chars": len(self.text),
                "excerpt": " ".join(self.text.split())[:240]}
        if include_text:
            data["text"] = self.text
        return data

    @staticmethod
    def from_dict(raw: Mapping[str, Any]) -> "Reference":
        return Reference(id=str(raw["id"]), title=str(raw.get("title") or raw["id"]), kind=str(raw.get("kind") or "file"),
                         content_class=str(raw.get("content_class") or "company"),
                         provenance=str(raw.get("provenance") or ""), added_at=str(raw.get("added_at") or ""),
                         suffix=str(raw.get("suffix") or ""), sha256=str(raw.get("sha256") or ""),
                         bytes=int(raw.get("bytes") or 0), url=str(raw.get("url") or ""),
                         note=str(raw.get("note") or ""), text=str(raw.get("text") or ""))


class ReferenceLibrary:
    def __init__(self, config: Any) -> None:
        configured = config.get("paths.library") if hasattr(config, "get") else ""
        self.root = Path(configured) if configured else REPO_ROOT / "data" / "library"
        self.index = self.root / "references.json"
        self.config = config

    # -- storage -------------------------------------------------------
    def _load(self) -> list[Reference]:
        if not self.index.is_file():
            return []
        try:
            raw = json.loads(self.index.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []
        rows = raw.get("references") if isinstance(raw, dict) else None
        out: list[Reference] = []
        for item in rows or []:
            try:
                out.append(Reference.from_dict(item))
            except (KeyError, TypeError, ValueError):
                continue
        return out

    def _save(self, refs: Sequence[Reference]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        payload = {"version": 1, "updated_at": _now(), "references": [ref.to_dict(include_text=True) for ref in refs]}
        temp = self.index.with_suffix(".json.tmp")
        temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temp.replace(self.index)
        try:
            self.index.chmod(0o600)
        except OSError:  # pragma: no cover - windows
            pass

    def _new_id(self, seed: str) -> str:
        return "ref-" + hashlib.sha256(f"{seed}:{_now()}".encode("utf-8")).hexdigest()[:12]

    def _add(self, ref: Reference) -> dict:
        refs = self._load()
        if len(refs) >= MAX_REFS:
            raise LibraryError(f"the library is full ({MAX_REFS} references); remove one first")
        refs.append(ref)
        self._save(refs)
        return ref.to_dict()

    # -- listing -------------------------------------------------------
    def listing(self) -> dict:
        refs = self._load()
        return {"references": [ref.to_dict() for ref in refs],
                "count": len(refs),
                "limits": {"max_references": MAX_REFS, "max_file_bytes": MAX_FILE_BYTES,
                           "max_files_per_import": MAX_FILES_PER_IMPORT,
                           "max_total_bytes_per_import": MAX_TOTAL_BYTES, "max_text_chars": MAX_TEXT_CHARS},
                "formats": list(SUFFIXES),
                "classes": list(CLASSES),
                "notes": ["a link is saved as metadata and never requested",
                          "company references are used locally only and never enter an online payload",
                          "files are stored as text, never as the original bytes"]}

    def get(self, ref_id: str) -> Reference | None:
        for ref in self._load():
            if ref.id == ref_id:
                return ref
        return None

    def remove(self, ref_id: str) -> dict:
        if not REF_ID_RE.match(str(ref_id or "")):
            raise LibraryError("bad reference id")
        refs = self._load()
        kept = [ref for ref in refs if ref.id != ref_id]
        if len(kept) == len(refs):
            raise LibraryError("no such reference")
        self._save(kept)
        return {"removed": ref_id, "count": len(kept)}

    # -- adding --------------------------------------------------------
    def add_uploads(self, files: Iterable[Mapping[str, Any]], *, content_class: str = "company") -> dict:
        items = list(files)
        if not items:
            raise LibraryError("no files were sent")
        if len(items) > MAX_FILES_PER_IMPORT:
            raise LibraryError(f"at most {MAX_FILES_PER_IMPORT} files per import")
        if content_class not in CLASSES:
            raise LibraryError(f"content class must be one of {', '.join(CLASSES)}")
        prepared: list[tuple[str, bytes]] = []
        total = 0
        for item in items:
            name = _clean_name(str(item.get("name") or ""))
            suffix = Path(name).suffix.lower()
            if suffix not in SUFFIXES:
                raise LibraryError(f"{name}: {suffix or 'no extension'} is not a text format the library stores "
                                   f"({', '.join(SUFFIXES)})")
            try:
                raw = base64.b64decode(str(item.get("data") or ""), validate=True)
            except Exception as exc:
                raise LibraryError(f"{name}: the content is not valid base64") from exc
            if len(raw) > MAX_FILE_BYTES:
                raise LibraryError(f"{name}: {len(raw)} bytes is over the {MAX_FILE_BYTES} byte limit")
            total += len(raw)
            if total > MAX_TOTAL_BYTES:
                raise LibraryError(f"this import is over the {MAX_TOTAL_BYTES} byte total limit")
            prepared.append((name, raw))
        added = []
        for name, raw in prepared:
            text = _clean_text(raw)
            ref = Reference(id=self._new_id(name), title=name, kind="file", content_class=content_class,
                            provenance="uploaded in the dashboard", added_at=_now(), suffix=Path(name).suffix.lower(),
                            sha256=hashlib.sha256(raw).hexdigest(), bytes=len(raw), text=text)
            added.append(self._add(ref))
        return {"added": added, "count": len(added), "content_class": content_class}

    def add_paths(self, paths: Iterable[str], *, title: str = "", content_class: str = "") -> dict:
        wanted = [str(item).strip() for item in paths if str(item).strip()]
        if not wanted:
            raise LibraryError("no paths were sent")
        if len(wanted) > MAX_FILES_PER_IMPORT:
            raise LibraryError(f"at most {MAX_FILES_PER_IMPORT} files per import")
        try:
            roots = ApprovedRoots.from_config(self.config)
        except IntakeError as exc:
            raise LibraryError(f"{exc}. Approve the folder first with `cadai approve-root`.") from exc
        contents = root_contents(self.config)
        added = []
        for raw_path in wanted:
            try:
                root, real = roots.locate(raw_path)
            except IntakeError as exc:
                raise LibraryError(f"{raw_path}: {exc}") from exc
            if not real.is_file():
                raise LibraryError(f"{raw_path} is not a file")
            suffix = real.suffix.lower()
            if suffix not in SUFFIXES:
                raise LibraryError(f"{real.name}: {suffix or 'no extension'} is not a text format the library stores")
            if real.stat().st_size > MAX_FILE_BYTES:
                raise LibraryError(f"{real.name}: over the {MAX_FILE_BYTES} byte limit")
            raw = real.read_bytes()
            text = _clean_text(raw)
            ref = Reference(id=self._new_id(str(real)), title=title.strip()[:MAX_TITLE] or real.name,
                            kind="file", content_class=content_class or contents.get(root.label, "company"),
                            provenance=f"{root.label}:{real}", added_at=_now(), suffix=suffix,
                            sha256=hashlib.sha256(raw).hexdigest(), bytes=len(raw), text=text,
                            note="read in place from an approved root; the original file is untouched")
            added.append(self._add(ref))
        return {"added": added, "count": len(added)}

    def add_link(self, url: str, *, title: str = "", note: str = "") -> dict:
        text = str(url or "").strip()
        parts = urlsplit(text)
        if parts.scheme != "https":
            raise LibraryError("a reference link must be https")
        if parts.username or parts.password:
            raise LibraryError("a link with credentials in it is refused")
        host = (parts.hostname or "").lower()
        if not host or not HOST_RE.match(host):
            raise LibraryError("a link must name a public host, not an IP address or a local name")
        if host in ("localhost",) or host.endswith((".local", ".internal", ".lan", ".home")):
            raise LibraryError("private and local hosts are refused")
        try:
            ipaddress.ip_address(host)
        except ValueError:
            pass
        else:
            raise LibraryError("a link must name a public host, not an IP address")
        if len(text) > 2048:
            raise LibraryError("that link is too long")
        ref = Reference(id=self._new_id(text), title=(title.strip()[:MAX_TITLE] or host), kind="link",
                        content_class="public", provenance="link added in the dashboard", added_at=_now(),
                        url=text, note=(note.strip()[:300] or "saved as a reference; never fetched"),
                        text="")
        return self._add(ref)

    def add_imported_page(self, url: str, *, title: str, text: str, sha256: str = "") -> dict:
        """Store one curated public page that was fetched after an explicit approval."""
        ref = Reference(id=self._new_id(url), title=(title.strip()[:MAX_TITLE] or url), kind="page",
                        content_class="public", provenance=f"imported from {url}", added_at=_now(),
                        url=url, sha256=sha256, bytes=len(text.encode("utf-8")), text=text[:MAX_TEXT_CHARS],
                        note="public page imported once after a digest approval; markup stripped")
        return self._add(ref)

    # -- using ---------------------------------------------------------
    def resolve(self, ids: Iterable[str]) -> list[Reference]:
        wanted = [str(item) for item in ids]
        refs = {ref.id: ref for ref in self._load()}
        out: list[Reference] = []
        for ref_id in wanted:
            if ref_id not in refs:
                raise LibraryError(f"unknown reference {ref_id!r}")
            out.append(refs[ref_id])
        return out

    def notes(self, ids: Iterable[str], *, limit: int = 6) -> list[str]:
        """Short context lines for the local planner. Never sent to a provider."""
        lines: list[str] = []
        for ref in self.resolve(ids):
            if len(lines) >= limit:
                break
            if ref.kind == "link":
                lines.append(f"{ref.title} (saved link, not fetched): {ref.url}")
            else:
                first = " ".join(ref.text.split())[:180]
                lines.append(f"{ref.title}: {first}")
        return lines

    def public_notes(self, ids: Iterable[str], *, limit: int = 6) -> list[str]:
        """Reference lines that may appear in an online payload: public/synthetic only."""
        lines: list[str] = []
        for ref in self.resolve(ids):
            if ref.content_class not in ("public", "synthetic"):
                continue
            if len(lines) >= limit:
                break
            if ref.kind == "link":
                continue
            lines.append(f"{ref.title}: {' '.join(ref.text.split())[:160]}")
        return lines
