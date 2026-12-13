"""The company database connector: local, read-only, configured by the engineer.

What it is for: the drawing office keeps its parts, projects and revision lists
in a database. The tool should be able to read from it at any time, and nothing
about that data may leave the machine.

The rules this module enforces, not just documents:

* **Off by default.** With no ``database`` block in the config, every call says
  what is missing and where to put it. Nothing is guessed.
* **Read only.** Only ``SELECT`` and ``WITH`` are accepted. Anything that could
  write, attach a file, or run a procedure is refused before a connection is
  opened, and the connection itself is opened read-only where the driver allows
  it (SQLite URI ``mode=ro``, a read-only transaction on Postgres/MySQL).
* **Local only.** SQLite is a file. A server is reachable only on loopback, or on
  a host the engineer listed in ``database.allow_hosts``. There is no default
  that reaches the network.
* **No credentials in the config.** The config holds the *names* of environment
  variables, never a user name or a password. Nothing is logged from a row.
* **Bounded.** A statement timeout and a row cap, both configurable, so a
  mistaken query cannot hang the dashboard.
"""
from __future__ import annotations

import os
import re
import sqlite3
import time
from pathlib import Path
from typing import Any, Mapping, Sequence

from .netguard import OfflineViolation, is_loopback

DEFAULTS = {
    "driver": "",          # sqlite, postgres or mysql
    "path": "",            # sqlite file
    "host": "",            # server host (loopback or an allowed host)
    "port": 0,
    "database": "",
    "user_env": "CADAI_DB_USER",
    "password_env": "CADAI_DB_PASSWORD",
    "allow_hosts": [],
    "timeout": 30,
    "max_rows": 500,
}
WRITE_WORDS = re.compile(
    r"\b(insert|update|delete|drop|alter|create|replace|attach|detach|pragma|vacuum|grant|revoke|"
    r"truncate|copy|call|exec|execute|merge|into)\b", re.I)
START_OK = re.compile(r"^\s*(select|with)\b", re.I)


class DbNotConfigured(RuntimeError):
    """No database is configured yet; the message says exactly what to add."""


class DbError(RuntimeError):
    """The database was configured but the call failed."""


def settings(config: Any) -> dict:
    block = {}
    if config is not None and hasattr(config, "get"):
        block = dict(config.get("database", {}) or {})
    merged = dict(DEFAULTS)
    merged.update({key: value for key, value in block.items() if value not in (None, "")})
    return merged


def status(config: Any) -> dict:
    """What is configured, without opening anything and without any secret."""
    settings_ = settings(config)
    driver = str(settings_.get("driver") or "").strip().lower()
    report: dict = {"configured": False, "driver": driver or None, "read_only": True,
                    "target": None, "driver_available": False, "note": "", "missing": []}
    if not driver:
        report["note"] = ("no database is configured. Add a \"database\" block to "
                          "config/cadai.config.json: {\"driver\": \"sqlite\", \"path\": \"/path/to/company.db\"} "
                          "or {\"driver\": \"postgres\", \"host\": \"127.0.0.1\", \"port\": 5432, "
                          "\"database\": \"cad\", \"user_env\": \"CADAI_DB_USER\", "
                          "\"password_env\": \"CADAI_DB_PASSWORD\"}.")
        report["missing"].append("driver")
        return report
    if driver == "sqlite":
        path = str(settings_.get("path") or "")
        report["driver_available"] = True
        report["target"] = f"sqlite file {path}" if path else None
        if not path:
            report["missing"].append("path")
        elif not Path(path).expanduser().is_file():
            report["missing"].append("path does not exist")
        else:
            report["configured"] = True
    elif driver in ("postgres", "postgresql", "mysql", "mariadb"):
        canonical = "postgres" if driver.startswith("postgres") else "mysql"
        report["driver"] = canonical
        module = "psycopg2" if canonical == "postgres" else "pymysql"
        try:
            __import__(module)
            report["driver_available"] = True
        except ImportError:
            report["driver_available"] = False
            report["missing"].append(f"the {canonical} driver ({module}) is not installed")
        host = str(settings_.get("host") or "")
        report["target"] = f"{canonical} {host or '?'}:{settings_.get('port') or '?'}/{settings_.get('database') or '?'}"
        if not host:
            report["missing"].append("host")
        if not report["missing"]:
            report["configured"] = True
    else:
        report["missing"].append(f"unknown driver {driver!r}; use sqlite, postgres or mysql")
    report["note"] = ("read-only queries only; credentials come from "
                      f"{settings_.get('user_env')} and {settings_.get('password_env')} in this machine's "
                      "environment, never from the config file")
    return report


def _check_read_only(sql: str) -> str:
    text = re.sub(r"--[^\n]*", " ", sql or "")
    text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S).strip()
    if not text:
        raise DbError("the query is empty")
    if ";" in text.rstrip(";").strip():
        raise DbError("one statement per query: a second statement is refused")
    if not START_OK.match(text):
        raise DbError("only SELECT and WITH are accepted: this connection is read-only")
    if WRITE_WORDS.search(text):
        raise DbError("the query contains a word that can change data; this connection is read-only")
    return text


def _allowed_host(settings_: Mapping[str, Any], host: str) -> None:
    if is_loopback(host):
        return
    allowed = [str(item).strip().lower() for item in settings_.get("allow_hosts") or []]
    if host.strip().lower() not in allowed:
        raise OfflineViolation(
            f"the database host {host!r} is not loopback and is not listed in database.allow_hosts. "
            "Nothing leaves this machine unless you list the host yourself.")


def _sqlite(config: Any) -> tuple[sqlite3.Connection, dict]:
    settings_ = settings(config)
    path = Path(str(settings_.get("path") or "")).expanduser()
    if not path.is_file():
        raise DbNotConfigured(f"the sqlite file {path} does not exist")
    timeout = float(settings_.get("timeout") or 30)
    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=timeout)
    deadline = time.monotonic() + timeout

    def _guard() -> int:
        return 1 if time.monotonic() > deadline else 0

    connection.set_progress_handler(_guard, 10_000)
    return connection, settings_


def _server(config: Any) -> tuple[Any, dict]:
    settings_ = settings(config)
    driver = str(settings_.get("driver") or "").lower()
    host = str(settings_.get("host") or "")
    _allowed_host(settings_, host)
    user = os.environ.get(str(settings_.get("user_env") or ""), "")
    password = os.environ.get(str(settings_.get("password_env") or ""), "")
    if not user:
        raise DbNotConfigured(
            f"the database user is not set: export {settings_.get('user_env')} on this machine "
            "(the config file holds the variable name, never the value)")
    if driver.startswith("postgres"):
        try:
            import psycopg2  # type: ignore
        except ImportError as exc:
            raise DbError("the postgres driver is not installed: pip install psycopg2-binary") from exc
        connection = psycopg2.connect(host=host, port=int(settings_.get("port") or 5432),
                                      dbname=str(settings_.get("database") or ""),
                                      user=user, password=password,
                                      connect_timeout=int(settings_.get("timeout") or 30))
        connection.set_session(readonly=True, autocommit=False)
        with connection.cursor() as cursor:
            cursor.execute("SET statement_timeout = %s", (int(float(settings_.get("timeout") or 30) * 1000),))
        return connection, settings_
    try:
        import pymysql  # type: ignore
    except ImportError as exc:
        raise DbError("the mysql driver is not installed: pip install pymysql") from exc
    connection = pymysql.connect(host=host, port=int(settings_.get("port") or 3306),
                                 database=str(settings_.get("database") or ""),
                                 user=user, password=password,
                                 connect_timeout=int(settings_.get("timeout") or 30))
    with connection.cursor() as cursor:
        cursor.execute("SET SESSION TRANSACTION READ ONLY")
    return connection, settings_


def connect(config: Any) -> tuple[Any, dict]:
    settings_ = settings(config)
    driver = str(settings_.get("driver") or "").lower()
    if not driver:
        raise DbNotConfigured(status(config)["note"])
    if driver == "sqlite":
        return _sqlite(config)
    return _server(config)


def query(config: Any, sql: str, params: Sequence[Any] = (), *, limit: int | None = None) -> dict:
    """Run one read-only statement and return the rows, bounded."""
    statement = _check_read_only(sql)
    connection, settings_ = connect(config)
    cap = int(limit or settings_.get("max_rows") or 500)
    started = time.monotonic()
    try:
        if isinstance(connection, sqlite3.Connection):
            cursor = connection.execute(statement, tuple(params))
            columns = [column[0] for column in cursor.description or ()]
            rows = cursor.fetchmany(cap + 1)
        else:
            cursor = connection.cursor()
            cursor.execute(statement, tuple(params) or None)
            columns = [column[0] for column in cursor.description or ()]
            rows = list(cursor.fetchmany(cap + 1))
        truncated = len(rows) > cap
        rows = rows[:cap]
        return {"columns": columns, "rows": [list(row) for row in rows], "truncated": truncated,
                "row_count": len(rows), "limit": cap,
                "elapsed_ms": round((time.monotonic() - started) * 1000, 1)}
    except (sqlite3.Error, DbError) as exc:
        raise DbError(str(exc)) from exc
    finally:
        try:
            connection.close()
        except Exception:  # a close failure must not hide the real result
            pass


def test(config: Any) -> dict:
    """Open, ask one harmless question, report the round trip."""
    report = status(config)
    if not report["configured"]:
        return {**report, "ok": False, "message": report.get("note") or "not configured"}
    started = time.monotonic()
    try:
        if report["driver"] == "sqlite":
            result = query(config, "SELECT 1 AS ok", limit=1)
        else:
            result = query(config, "SELECT 1 AS ok", limit=1)
        return {**report, "ok": True, "latency_ms": round((time.monotonic() - started) * 1000, 1),
                "message": f"connected to {report['target']}; the connection is read-only",
                "probe": result["rows"]}
    except (DbError, DbNotConfigured, OfflineViolation) as exc:
        return {**report, "ok": False, "message": str(exc),
                "latency_ms": round((time.monotonic() - started) * 1000, 1)}
