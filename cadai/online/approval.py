"""One exact payload, one explicit approval.

An approval record names the payload by SHA-256 and records who approved it and
when. Changing one byte of the payload changes the digest, so a stale approval
cannot authorise a different request. A record is written with the review
material next to it: the engineer reads that file, not a summary.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from .policy import OnlineRefused


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def create_request(payload: Any, path: str | Path, *, kind: str = "online_section",
                   note: str = "", extra: Mapping[str, Any] | None = None) -> dict:
    """Write the review file for one payload. Status starts at ``pending``."""
    record = {
        "kind": kind,
        "created_at": _now(),
        "status": "pending",
        "approved_by": "",
        "approved_at": "",
        "digest": payload.digest,
        "url": payload.url,
        "host": payload.host,
        "model": getattr(payload, "model", ""),
        "bytes": len(payload.body),
        "content_class": payload.content_class,
        "preview": payload.preview,
        "note": note,
        "instructions": (
            "Read 'preview' and the exact 'body' below. If it is exactly what may leave this machine, run "
            "`python -m cadai.cli online approve --approval <this file> --digest <digest>`. "
            "If anything in it is company data, delete the file instead."
        ),
        "body": payload.body.decode("utf-8", "replace"),
    }
    if extra:
        record.update({key: value for key, value in extra.items() if key not in record})
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_suffix(target.suffix + ".tmp")
    temp.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(target)
    return record


def load(path: str | Path) -> dict:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or "digest" not in raw:
        raise OnlineRefused(f"{path} is not an approval record")
    return raw


def approve(path: str | Path, digest: str, *, approved_by: str = "engineer") -> dict:
    """Approve exactly one payload. A wrong digest refuses rather than overwrites."""
    record = load(path)
    if str(digest).strip().lower() != str(record["digest"]).lower():
        raise OnlineRefused("the digest does not match this approval record; nothing was approved")
    if record.get("status") == "approved":
        return record
    record["status"] = "approved"
    record["approved_by"] = approved_by
    record["approved_at"] = _now()
    target = Path(path)
    temp = target.with_suffix(target.suffix + ".tmp")
    temp.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(target)
    return record


def check(record: Mapping[str, Any], digest: str) -> None:
    """Refuse unless this record approves exactly this digest."""
    if record.get("status") != "approved":
        raise OnlineRefused("this request has no approval yet; review the approval file and approve its digest")
    if str(record.get("digest", "")).lower() != str(digest).lower():
        raise OnlineRefused("the approval is for a different payload (digest mismatch); nothing was sent")
