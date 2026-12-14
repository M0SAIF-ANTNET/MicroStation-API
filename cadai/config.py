"""Configuration: one JSON file, offline-safe defaults, no secrets in code.

Relative paths resolve against the repository root, so a fresh clone works
without editing anything. Company settings (seed DGN, storage path, V8i
paths) belong in ``config/cadai.config.json``, which is git-ignored.
"""
from __future__ import annotations

import copy
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = REPO_ROOT / "config" / "cadai.config.json"
EXAMPLE_CONFIG_PATH = REPO_ROOT / "config" / "cadai.config.example.json"

DEFAULTS: dict[str, Any] = {
    "paths": {
        "jobs": "jobs",
        "logs": "logs",
        "storage": "data/projects.sqlite3",
        "seed": "",
        "rules": "backend/engineering-knowledge/rules/default_rules.json",
        "symbols": ["drawing-engine/symbols/library/basic.json"],
        "web": "apps/web-platform",
        "library": "data/library",
        "archive_state": "data/company-archive.json",
    },
    "network": {
        # Deny by default. Even when allowed, only loopback hosts are reachable
        # unless a company policy explicitly lists another internal host.
        "allow_outbound": False,
        "allowed_hosts": [],
        "local_model": {"host": "127.0.0.1", "port": 11434},
    },
    # timeout 0 means a drawing run waits for the model however long it takes.
    # structure_timeout / structure_budget bound only the model phase of a mixed
    # request (items that state no geometry), so a parse stage cannot hang the
    # queue for a quarter of an hour. 0 disables either limit.
    "planner": {"default": "rule_based", "max_attempts": 2, "retrieval_results": 2, "timeout": 0,
                "structure_timeout": 150, "structure_budget": 480},
    "database": {
        # The company database. Off until an engineer fills this in; every value
        # here is a location or the NAME of an environment variable, never a
        # credential. Read-only queries only, and a server host has to be
        # loopback or listed in allow_hosts.
        "driver": "",
        "path": "",
        "host": "",
        "port": 0,
        "database": "",
        "user_env": "CADAI_DB_USER",
        "password_env": "CADAI_DB_PASSWORD",
        "allow_hosts": [],
        "timeout": 30,
        "max_rows": 500,
    },
    "backend": {
        "default": "svg",
        "microstation_v8i": {"exe": "", "mvba": "", "timeout": 180},
    },
    "intake": {
        # Folders an engineer approved for reading. Nothing outside them is read.
        # A root may carry "content": "public" | "synthetic" | "company" (default company).
        "roots": [],
        "limits": {"max_files": 400, "max_file_bytes": 1048576, "max_total_bytes": 8388608, "max_depth": 6},
    },
    "project": {
        "planners": ["rule_based"],
        "model": "",
        "max_sections": 8,
        "max_ops_per_section": 200,
        "max_ops": 2000,
    },
    "online": {
        # Off by default. Company mode is offline; public_demo is a separate,
        # approved path for independently sourced public or synthetic material.
        "mode": "disabled",
        "provider": {"kind": "openai_compatible", "base_url": "", "model": "", "api_key_env": ""},
        "allowed_hosts": [],
        "max_payload_bytes": 32768,
        "timeout": 60,
    },
    "retrieval": {
        # The company's old drawings: one read-only folder or mounted share.
        # It must sit inside an approved intake root. Nothing here is ever sent.
        "company": {"label": "company archive", "path": "", "max_files": 200,
                    "max_file_bytes": 1048576, "max_total_bytes": 8388608, "max_depth": 4},
    },
    "logging": {"include_content": False, "max_bytes": 8388608},
    "api": {
        "host": "127.0.0.1",
        "port": 8765,
        # How many jobs may run at once per scarce resource. Each resource has
        # its own queue and its own workers, so a pile of local-model jobs never
        # blocks a local drawing. Clamped to 1..8 by cadai.executor.
        "limits": {"local": 2, "ollama": 1, "v8i": 1},
    },
}


def _merge(base: dict, override: Mapping[str, Any]) -> dict:
    for key, value in override.items():
        if isinstance(value, Mapping) and isinstance(base.get(key), dict):
            _merge(base[key], value)
        else:
            base[key] = value
    return base


@dataclass
class Config:
    data: dict[str, Any] = field(default_factory=lambda: copy.deepcopy(DEFAULTS))
    root: Path = REPO_ROOT
    source: Path | None = None

    # -- access --------------------------------------------------------
    def get(self, dotted: str, default: Any = None) -> Any:
        node: Any = self.data
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    def path(self, dotted: str) -> Path:
        """Resolve a configured path against the repository root."""
        value = self.get(dotted)
        if not value:
            raise KeyError(f"configuration value {dotted!r} is empty")
        candidate = Path(value)
        return candidate if candidate.is_absolute() else (self.root / candidate)

    def resolve_paths(self) -> None:
        for key in ("jobs", "logs", "library", "archive_state"):
            value = self.get(f"paths.{key}")
            if value and "://" not in str(value):
                self.data["paths"][key] = str(self.path(f"paths.{key}"))
        storage = self.get("paths.storage")
        if storage and "://" not in str(storage):
            self.data["paths"]["storage"] = str(self.path("paths.storage"))

    def to_dict(self, *, redact: bool = True) -> dict:
        """A JSON-safe view for the API. Nothing secret lives here by design."""
        return copy.deepcopy(self.data)


def load_config(path: str | Path | None = None, *, overrides: Mapping[str, Any] | None = None) -> Config:
    data = copy.deepcopy(DEFAULTS)
    source: Path | None = None
    candidate = Path(path) if path else DEFAULT_CONFIG_PATH
    if candidate.exists():
        raw = json.loads(candidate.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError(f"{candidate}: configuration must be a JSON object.")
        _merge(data, raw)
        source = candidate
    if overrides:
        _merge(data, overrides)
    env = {
        "CADAI_ALLOW_NETWORK": lambda value: data["network"].__setitem__("allow_outbound", value not in ("0", "", "false", "False")),
        "CADAI_JOBS": lambda value: data["paths"].__setitem__("jobs", value),
        "CADAI_LOGS": lambda value: data["paths"].__setitem__("logs", value),
        "CADAI_STORAGE": lambda value: data["paths"].__setitem__("storage", value),
        "CADAI_SEED": lambda value: data["paths"].__setitem__("seed", value),
        "CADAI_LOG_CONTENT": lambda value: data["logging"].__setitem__("include_content", value not in ("0", "", "false", "False")),
    }
    for name, apply in env.items():
        if name in os.environ:
            apply(os.environ[name])
    config = Config(data=data, root=REPO_ROOT, source=source)
    config.resolve_paths()
    return config
