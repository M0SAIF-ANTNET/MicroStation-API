"""Command line entry point: cadai plan|run|serve|worker|search|ingest|doctor|selftest|schema."""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

from . import __version__, netguard
from .backends import build_backend, describe_backends
from .config import load_config
from .jobs import JobManager, JobRequest
from .knowledge import load_rules
from .planner import PlannerError, build_planner
from .retrieval import index_fixtures, index_jobs, open_store
from .runlog import RunLog
from .specification import UNITS, SpecError, schema
from .symbols import load_library


def _install_guard(config) -> None:
    netguard.install_guard(allow_outbound=bool(config.get("network.allow_outbound", False)),
                           allowed_hosts=config.get("network.allowed_hosts") or [])


def _manager(config, *, store_url: str | None = None) -> JobManager:
    symbols = [str(path) for path in (config.get("paths.symbols") or []) if Path(path).exists()]
    library = load_library(symbols) if symbols else {}
    store = None
    if store_url:
        store = open_store(store_url)
    return JobManager(config, library=library, store=store)


def _sheet(text: str | None):
    if not text:
        return None
    parts = text.lower().replace(" ", "").split("x")
    if len(parts) != 2:
        raise SystemExit("--sheet expects WIDTHxHEIGHT, for example 420x297")
    return {"width": float(parts[0]), "height": float(parts[1]), "margin": 10.0}


# -- commands ----------------------------------------------------------
def cmd_plan(args, config) -> int:
    manager = _manager(config, store_url=args.store)
    status = manager.submit(JobRequest(prompt=args.prompt or "", spec=_spec_arg(args), units=args.units,
                                       sheet=_sheet(args.sheet), backend=args.backend, planner=args.planner,
                                       model=args.model or "", title=args.title, dry_run=True))
    print(json.dumps(status, ensure_ascii=False, indent=2))
    return 0 if status["state"] == "planned" else 1


def cmd_run(args, config) -> int:
    manager = _manager(config, store_url=args.store)
    status = manager.submit(JobRequest(prompt=args.prompt or "", spec=_spec_arg(args), units=args.units,
                                       sheet=_sheet(args.sheet), backend=args.backend, planner=args.planner,
                                       model=args.model or "", title=args.title))
    print(json.dumps(status, ensure_ascii=False, indent=2))
    if status["state"] == "succeeded":
        print(f"\nartifact: {manager.artifact(status['job_id'])}")
        return 0
    print(f"\njob folder: {manager.jobs_root / status['job_id']}", file=sys.stderr)
    return 1


def _spec_arg(args) -> dict | None:
    if not getattr(args, "spec", None):
        return None
    return json.loads(Path(args.spec).read_text(encoding="utf-8"))


def cmd_serve(args, config) -> int:
    from .api.server import serve
    serve(config, host=args.host, port=args.port)
    return 0


def cmd_worker(args, config) -> int:
    from .worker import run_worker
    return run_worker(config, queue=args.queue, once=args.once, interval=args.interval)


def cmd_search(args, config) -> int:
    store = open_store(args.store or config.get("paths.storage"))
    results = store.search(args.query, limit=args.limit)
    print(json.dumps({"query": args.query, "results": results, "store": store.stats()}, ensure_ascii=False, indent=2))
    return 0 if results else 1


def cmd_ingest(args, config) -> int:
    store = open_store(args.store or config.get("paths.storage"))
    total = 0
    if args.fixtures:
        total += index_fixtures(args.fixtures, store)
    if args.jobs:
        total += index_jobs(config.get("paths.jobs"), store)
    print(json.dumps({"indexed": total, "store": store.stats()}, ensure_ascii=False, indent=2))
    return 0


def cmd_backends(args, config) -> int:
    print(json.dumps(describe_backends(), indent=2))
    return 0


def cmd_schema(args, config) -> int:
    print(json.dumps(schema(), indent=2))
    return 0


def cmd_doctor(args, config) -> int:
    checks: list[dict] = []

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append({"check": name, "ok": bool(ok), "detail": detail})

    add("python", sys.version_info >= (3, 10), f"{sys.version.split()[0]} (needs 3.10+)")
    add("network policy", True, netguard.guard_status()["policy"] + " (enforced in-process)")
    for key in ("jobs", "logs"):
        path = Path(config.get(f"paths.{key}"))
        try:
            path.mkdir(parents=True, exist_ok=True)
            add(f"{key} folder", True, str(path))
        except OSError as exc:
            add(f"{key} folder", False, f"{path}: {exc}")
    rules_path = config.get("paths.rules")
    try:
        load_rules(rules_path if rules_path and Path(rules_path).exists() else None)
        add("engineering rules", True, str(rules_path or "built-in defaults"))
    except (OSError, SpecError) as exc:
        add("engineering rules", False, str(exc))
    try:
        store = open_store(config.get("paths.storage") or "memory://")
        add("historical store", True, json.dumps(store.stats()))
    except Exception as exc:
        add("historical store", False, str(exc))
    seed = config.get("paths.seed")
    add("blank 2D seed DGN", bool(seed) and Path(seed).is_file(), str(seed or "not configured"))
    v8i = config.get("backend.microstation_v8i") or {}
    add("V8i ustation.exe", bool(v8i.get("exe")) and Path(v8i["exe"]).is_file(), str(v8i.get("exe") or "not configured"))
    add("CadBridge.mvba", bool(v8i.get("mvba")) and Path(v8i["mvba"]).is_file(), str(v8i.get("mvba") or "not configured"))
    print(json.dumps({"version": __version__, "checks": checks}, indent=2))
    return 0 if all(check["ok"] for check in checks[:6]) else 1


def cmd_selftest(args, config) -> int:
    """Draw a rectangle twice (svg and dxf) in a temp folder, with no network."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        overrides = {"paths": {"jobs": str(root / "jobs"), "logs": str(root / "logs"), "storage": "memory://"}}
        test_config = load_config(None, overrides=overrides)
        manager = JobManager(test_config, log=RunLog(root / "logs", jobs_root=root / "jobs"), library={})
        results = []
        for backend in ("svg", "dxf"):
            status = manager.submit(JobRequest(prompt="rectangle 100x60 at (0,0)", units="mm", backend=backend))
            results.append({"backend": backend, "state": status["state"], "artifact": (status.get("artifact") or {}).get("name"),
                            "error": status.get("error")})
        blocked = None
        try:
            import socket
            socket.create_connection(("example.com", 443), timeout=2)
            blocked = False
        except netguard.OfflineViolation:
            blocked = True
        except OSError:
            blocked = True
        print(json.dumps({"jobs": results, "outbound_blocked": blocked,
                          "note": "MicroStation V8i is not exercised here; run the Windows acceptance test."},
                         indent=2))
        return 0 if all(item["state"] == "succeeded" for item in results) and blocked else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="cadai", description="Offline prompt-to-CAD pipeline")
    parser.add_argument("--version", action="version", version=f"cadai {__version__}")
    parser.add_argument("--config", help="path to cadai.config.json")
    sub = parser.add_subparsers(dest="command", required=True)

    def add_job_flags(sp):
        sp.add_argument("--prompt", help="the engineer's request")
        sp.add_argument("--spec", help="a JSON spec file instead of a prompt")
        sp.add_argument("--units", choices=UNITS, default="unitless")
        sp.add_argument("--sheet", help="sheet size as WIDTHxHEIGHT, e.g. 420x297")
        sp.add_argument("--backend", default="", help="svg, dxf or microstation_v8i")
        sp.add_argument("--planner", default="", help="rule_based, ollama or openai_compatible")
        sp.add_argument("--model", default="", help="local model tag for the ollama planner")
        sp.add_argument("--title", default="")
        sp.add_argument("--store", default="", help="override the historical store URL")

    plan = sub.add_parser("plan", help="plan and preview without drawing")
    add_job_flags(plan)
    plan.set_defaults(func=cmd_plan)

    run = sub.add_parser("run", help="plan and draw a full job")
    add_job_flags(run)
    run.set_defaults(func=cmd_run)

    serve = sub.add_parser("serve", help="start the local web API")
    serve.add_argument("--host", default=None)
    serve.add_argument("--port", type=int, default=None)
    serve.set_defaults(func=cmd_serve)

    worker = sub.add_parser("worker", help="run the folder-queue worker")
    worker.add_argument("--queue", default="queue")
    worker.add_argument("--once", action="store_true")
    worker.add_argument("--interval", type=float, default=5.0)
    worker.set_defaults(func=cmd_worker)

    search = sub.add_parser("search", help="search historical drawings")
    search.add_argument("query")
    search.add_argument("--limit", type=int, default=5)
    search.add_argument("--store", default="")
    search.set_defaults(func=cmd_search)

    ingest = sub.add_parser("ingest", help="index fixtures and finished jobs")
    ingest.add_argument("--fixtures", default="")
    ingest.add_argument("--jobs", action="store_true")
    ingest.add_argument("--store", default="")
    ingest.set_defaults(func=cmd_ingest)

    backends = sub.add_parser("backends", help="list drawing backends")
    backends.set_defaults(func=cmd_backends)

    schema_cmd = sub.add_parser("schema", help="print the drawing spec JSON Schema")
    schema_cmd.set_defaults(func=cmd_schema)

    doctor = sub.add_parser("doctor", help="check this machine's readiness")
    doctor.set_defaults(func=cmd_doctor)

    selftest = sub.add_parser("selftest", help="draw a rectangle offline in a temp folder")
    selftest.set_defaults(func=cmd_selftest)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    config = load_config(args.config)
    _install_guard(config)
    try:
        return int(args.func(args, config))
    except (PlannerError, SpecError, netguard.OfflineViolation) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
