"""Shared helpers for the offline test suite."""
from __future__ import annotations

import json
import sys
from pathlib import Path

from cadai.config import load_config
from cadai.jobs import JobManager
from cadai.runlog import RunLog

FAKE_STATION = Path(__file__).resolve().parent / "integration" / "fake_ustation.py"
DGN_HEADER = bytes.fromhex("D0CF11E0A1B11AE1")


def temp_config(tmp: Path, **paths):
    overrides = {
        "paths": {
            "jobs": str(tmp / "jobs"),
            "logs": str(tmp / "logs"),
            "storage": "memory://",
            "rules": "",
            "symbols": [],
            "web": "",
            "seed": "",
            **paths,
        },
        "logging": {"include_content": False},
    }
    return load_config(None, overrides=overrides)


def make_manager(tmp: Path, **kwargs) -> JobManager:
    config = kwargs.pop("config", None) or temp_config(tmp)
    log = kwargs.pop("log", None) or RunLog(config.get("paths.logs"), jobs_root=config.get("paths.jobs"))
    return JobManager(config, log=log, **kwargs)


def write_fake_seed(path: Path) -> Path:
    path.write_bytes(DGN_HEADER + b"seed-fixture")
    return path


def fake_station_runner() -> list[str]:
    return [sys.executable, str(FAKE_STATION)]


def read_events(config) -> list[dict]:
    path = Path(config.get("paths.logs")) / "jobs.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
