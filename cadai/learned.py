"""Rules learned from the user's feedback on a finished drawing.

A local model does not train, so feedback is not fed back as text: each note is
turned into structured rules that the same engine that applies company
standards (``cadai/knowledge.py``) enforces on every later job. Only keys the
engine actually enforces are accepted, so a stored rule always changes output
and never sits in a prompt as advice.

The file is JSON so it can be read, copied or deleted without this module:

    {"version": 1, "entries": [{"id": "...", "created": "...", "job_id": "...",
                                "rating": 3, "note": "...", "rules": {...}}]}
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping
from uuid import uuid4

from .knowledge import DEFAULT_RULES, SpecError

#: Rule keys feedback may set, with the sentence the UI shows for each.
ENFORCED: dict[str, str] = {
    "min_text_height_mm": "Text is drawn at least this tall, in mm.",
    "default_layer": "Elements that arrive without a layer are put on this layer.",
    "min_line_length_mm": "Lines shorter than this are dropped.",
    "require_sheet": "A drawing without a sheet size is refused.",
    "units_allowed": "Only these units are accepted.",
}
#: Keys feedback may never set, even though the engine reads them.
RESERVED = {"max_operations", "version", "layer_by_kind"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class LearnedRules:
    """Per-project rules carried forward from feedback, newest last."""

    def __init__(self, path: str | Path | None) -> None:
        self.path = Path(path) if path else None
        self._entries: list[dict[str, Any]] = []
        self._load()

    # -- storage -------------------------------------------------------
    def _load(self) -> None:
        if not self.path or not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        entries = raw.get("entries") if isinstance(raw, dict) else None
        if isinstance(entries, list):
            self._entries = [entry for entry in entries if isinstance(entry, dict) and isinstance(entry.get("rules"), dict)]

    def _save(self) -> None:
        if not self.path:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"version": 1, "entries": self._entries}
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temp.replace(self.path)

    # -- reading -------------------------------------------------------
    def entries(self) -> list[dict[str, Any]]:
        return [dict(entry) for entry in self._entries]

    def overrides(self) -> dict[str, Any]:
        """The rule values in force now, later feedback winning."""
        active: dict[str, Any] = {}
        for entry in self._entries:
            for key, value in entry["rules"].items():
                if key in ENFORCED:
                    active[key] = value
        return active

    # -- writing -------------------------------------------------------
    def add(self, rules: Mapping[str, Any], *, job_id: str = "", rating: int | None = None,
            note: str = "", item: str = "") -> dict[str, Any]:
        clean: dict[str, Any] = {}
        for key, value in (rules or {}).items():
            if key in RESERVED:
                raise SpecError(f"{key} cannot be set from feedback.")
            if key not in ENFORCED:
                raise SpecError(f"{key} is not a rule this build enforces; feedback sets only: {', '.join(sorted(ENFORCED))}.")
            if key == "min_text_height_mm" or key == "min_line_length_mm":
                try:
                    number = float(value)
                except (TypeError, ValueError):
                    raise SpecError(f"{key} must be a number.") from None
                if number <= 0 or number > 100:
                    raise SpecError(f"{key} must be above 0 and at most 100.")
                clean[key] = number
            elif key == "default_layer":
                text = str(value).strip()
                if not text or len(text) > 32:
                    raise SpecError("default_layer must be a layer name of 1 to 32 characters.")
                clean[key] = text
            elif key == "require_sheet":
                clean[key] = bool(value)
            elif key == "units_allowed":
                units = [str(unit) for unit in (value or [])]
                if not units:
                    raise SpecError("units_allowed must list at least one unit.")
                clean[key] = units
        if not clean:
            raise SpecError("A feedback rule needs at least one setting: " + ", ".join(sorted(ENFORCED)) + ".")
        entry = {"id": f"rule-{uuid4().hex[:8]}", "created": _now(), "job_id": job_id,
                 "rating": rating, "note": str(note or "")[:500], "item": str(item or "")[:200],
                 "rules": clean}
        self._entries.append(entry)
        self._save()
        return dict(entry)

    def remove(self, rule_id: str) -> bool:
        before = len(self._entries)
        self._entries = [entry for entry in self._entries if entry.get("id") != rule_id]
        if len(self._entries) != before:
            self._save()
            return True
        return False

    def to_dict(self) -> dict[str, Any]:
        return {"path": str(self.path) if self.path else None, "entries": self.entries(),
                "active": self.overrides(), "enforced": dict(ENFORCED),
                "defaults": {key: DEFAULT_RULES[key] for key in ENFORCED if key in DEFAULT_RULES}}
