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
from .demo_projects import DemoError, listing as demo_listing, run as demo_run
from .intake import ApprovedRoots, run_intake
from .intake.brief import ProjectBrief
from .jobs import JobManager, JobRequest
from .knowledge import load_rules
from .learning import LearningError, available_tags, chosen, load_catalog, select
from .online import OnlinePolicy, OnlineRefused, approve as approve_payload, load as load_approval
from .planner import PlannerError, build_planner
from .planner.ollama import OllamaPlanner, schema_compat
from .project import ProjectRunner
from .retrieval import index_fixtures, index_jobs, open_store
from .runlog import RunLog
from .specification import UNITS, SpecError, schema
from .symbols import load_library


def _install_guard(config) -> None:
    # The company database may sit on a host the engineer listed for it; that
    # list is part of the offline policy, not a second, looser rule.
    database_hosts = [str(host) for host in (config.get("database.allow_hosts") or [])]
    netguard.install_guard(allow_outbound=bool(config.get("network.allow_outbound", False)),
                           allowed_hosts=list(config.get("network.allowed_hosts") or []) + database_hosts)


def _manager(config, *, store_url: str | None = None) -> JobManager:
    symbols = [str(path) for path in (config.get("paths.symbols") or []) if Path(path).exists()]
    library = load_library(symbols) if symbols else {}
    store = None
    if store_url:
        store = open_store(store_url)
    return JobManager(config, library=library, store=store)


def _split(text: str | None) -> list[str]:
    if not text:
        return []
    return [item.strip() for item in str(text).replace(" ", ",").split(",") if item.strip()]


def _approved_roots(args, config) -> ApprovedRoots:
    raw = list(getattr(args, "root", []) or [])
    if not raw:
        configured = config.get("intake.roots") or []
        if not configured:
            raise SystemExit("no approved root: pass --root LABEL=PATH (repeatable) or set intake.roots")
        return ApprovedRoots(configured)
    roots = []
    for index, item in enumerate(raw):
        if "=" in item:
            label, path = item.split("=", 1)
        else:
            label, path = f"root{index + 1}", item
        roots.append({"label": label.strip(), "path": path.strip()})
    return ApprovedRoots(roots)


def _library(config) -> dict:
    symbols = [str(path) for path in (config.get("paths.symbols") or []) if Path(path).exists()]
    return load_library(symbols) if symbols else {}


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


def cmd_intake(args, config) -> int:
    roots = _approved_roots(args, config)
    limits = dict(config.get("intake.limits") or {})
    for flag in ("max_files", "max_file_bytes", "max_total_bytes", "max_depth"):
        value = getattr(args, flag, None)
        if value:
            limits[flag] = value
    if args.out:
        out = Path(args.out)
    else:
        from datetime import datetime, timezone
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        out = Path(config.get("paths.jobs")) / f"intake-{stamp}"
    manifest = run_intake(roots, limits=limits, out_dir=out, title=args.title)
    brief = manifest["brief"]
    print(json.dumps({
        "intake": str(out),
        "roots": manifest["roots"],
        "files_listed": len(manifest["scan"]["files"]),
        "files_read": len(manifest["sources"]),
        "skipped": manifest["scan"]["skipped"],
        "title": brief["title"],
        "units": brief["units"],
        "requirements": len(brief["requirements"]),
        "sections": [{"id": section["id"], "title": section["title"],
                      "requirements": len(section["requirement_ids"])} for section in brief["sections"]],
        "errors": manifest["errors"][:10],
        "notes": brief["notes"],
    }, ensure_ascii=False, indent=2))
    return 0


def cmd_approve_root(args, config) -> int:
    """Add one read-only folder to ``intake.roots`` without hand-editing JSON."""
    from .config import DEFAULT_CONFIG_PATH
    from .intake.policy import IntakeError
    raw_path = Path(str(args.path)).expanduser()
    try:
        approved = ApprovedRoots([{"label": args.label or raw_path.name, "path": str(raw_path)}])
    except IntakeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    root = approved.roots[0]
    target = Path(args.config) if args.config else DEFAULT_CONFIG_PATH
    document: dict = {}
    if target.exists():
        try:
            loaded = json.loads(target.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            print(f"error: {target} is not valid JSON ({exc.msg})", file=sys.stderr)
            return 2
        if not isinstance(loaded, dict):
            print(f"error: {target} must contain a JSON object", file=sys.stderr)
            return 2
        document = loaded
        backup = target.with_name(target.name + ".bak")
        if not backup.exists():
            backup.write_text(target.read_text(encoding="utf-8"), encoding="utf-8")
    intake = document.setdefault("intake", {})
    if not isinstance(intake, dict):
        print("error: intake in the config must be an object", file=sys.stderr)
        return 2
    roots = intake.setdefault("roots", [])
    if not isinstance(roots, list):
        print("error: intake.roots in the config must be a list", file=sys.stderr)
        return 2
    known = set()
    for item in roots:
        candidate = item.get("path") if isinstance(item, dict) else item
        try:
            known.add(str(Path(str(candidate)).expanduser().resolve()))
        except (OSError, RuntimeError):
            continue
    added = str(root.path) not in known
    if added:
        roots.append({"label": root.label, "path": str(root.path), "content": args.content})
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(target.name + ".tmp")
    temp.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(target)
    print(json.dumps({"config": str(target), "added": added, "roots": roots,
                      "next": "restart `cadai serve` so the web page sees the folder"},
                     ensure_ascii=False, indent=2))
    return 0


def cmd_learn(args, config) -> int:
    if args.tags:
        print(json.dumps({"tags": available_tags()}, indent=2))
        return 0
    if args.ids:
        entries = chosen(_split(args.ids))
    else:
        entries = select(args.query or "", tags=_split(args.tag), limit=args.limit)
    print(json.dumps({"query": args.query or "", "sources": [entry.to_dict() for entry in entries]},
                     ensure_ascii=False, indent=2))
    return 0 if entries else 1


def cmd_project(args, config) -> int:
    if not args.intake:
        raise SystemExit("--intake is required: a folder with brief.json, or a brief.json/intake.json file")
    path = Path(args.intake)
    brief_path = (path / "brief.json") if path.is_dir() else path
    if not brief_path.is_file():
        raise SystemExit(f"{brief_path} not found; run `cadai intake` first")
    brief = ProjectBrief.load(brief_path)
    runner = ProjectRunner(config, library=_library(config))
    status = runner.submit(
        brief, title=args.title, units=args.units or None, sheet=_sheet(args.sheet), backend=args.backend,
        planner_names=_split(args.planner), learning_ids=_split(args.learning),
        online_sections=_split(args.online_sections), approval_dir=args.approval_dir or None,
        dry_run=args.dry_run, max_sections=args.max_sections,
    )
    print(json.dumps(status, ensure_ascii=False, indent=2))
    if status.get("artifact"):
        print(f"\nartifact: {Path(config.get('paths.jobs')) / status['job_id'] / status['artifact']['name']}")
    else:
        print(f"\njob folder: {Path(config.get('paths.jobs')) / status['job_id']}", file=sys.stderr)
    return 0 if status["state"] in ("succeeded", "partial", "planned") else 1


def cmd_online(args, config) -> int:
    record = load_approval(args.approval)
    if args.digest:
        record = approve_payload(args.approval, args.digest, approved_by=args.approved_by)
        print(json.dumps({"status": record["status"], "digest": record["digest"],
                          "approved_by": record["approved_by"], "approved_at": record["approved_at"]}, indent=2))
        return 0
    shown = {key: value for key, value in record.items() if key != "body"}
    print(json.dumps(shown, ensure_ascii=False, indent=2))
    if args.body:
        print("\n--- exact payload body ---\n" + str(record.get("body") or ""))
    else:
        print("\n(the exact body is in the file; add --body to print it)")
    return 0


def cmd_probe(args, config) -> int:
    model_config = config.get("network.local_model") or {}
    planner = OllamaPlanner(host=model_config.get("host", "127.0.0.1"),
                            port=int(model_config.get("port", 11434)), model=args.model or "",
                            timeout=int(config.get("planner.timeout", 120)))
    report = planner.probe(model=args.model or "", timeout=args.timeout or None)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report.get("ok") else 1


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
    try:
        policy = OnlinePolicy.from_config(config)
        add("online provider", True, f"{policy.mode} (company mode stays offline)")
    except OnlineRefused as exc:
        add("online provider", False, str(exc))
    roots = config.get("intake.roots") or []
    add("approved intake roots", True, f"{len(roots)} configured" if roots else "none configured (intake needs --root)")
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


def cmd_demo(args, config) -> int:
    """List or run one of the bundled synthetic projects."""
    if args.list or not args.project:
        print(json.dumps({"projects": demo_listing(),
                          "next": "python3 -m cadai.cli demo --project 01-plate-basic --backend svg"}, indent=2))
        return 0
    try:
        status = demo_run(args.project, config, backend=args.backend or "svg",
                          planners=[args.planner or "rule_based"], model=args.model or "",
                          dry_run=args.dry_run, log=RunLog(config.get("paths.logs")))
    except DemoError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(status, ensure_ascii=False, indent=2))
    return 0 if status.get("state") in ("succeeded", "partial", "planned") else 1


def cmd_provider(args, config) -> int:
    """Show the provider catalog and whether a send path exists. The key is never set here."""
    from .online.credentials import ProviderSession
    from .online.service import OnlineService
    service = OnlineService(config, session=ProviderSession())
    state = service.state()
    if args.catalog:
        print(json.dumps({"catalog": state["catalog"]}, indent=2))
        return 0
    print(json.dumps({"mode": state["mode"], "company_mode": state["company_mode"],
                      "provider": state["provider"], "send_path": state["send_path"],
                      "limits": state["limits"], "network": state["network"]},
                     ensure_ascii=False, indent=2))
    return 0 if state["send_path"]["available"] else 1


def cmd_history(args, config) -> int:
    """Inspect or refresh the company's read-only history location."""
    from .history import CompanyArchive
    archive = CompanyArchive(config, store=open_store(config.get("paths.storage") or "memory://"))
    if args.refresh:
        print(json.dumps(archive.refresh(), ensure_ascii=False, indent=2))
        return 0
    if args.search:
        print(json.dumps(archive.search(args.search, limit=args.limit), ensure_ascii=False, indent=2))
        return 0
    print(json.dumps({"status": archive.status()}, ensure_ascii=False, indent=2))
    return 0


def cmd_db(args, config) -> int:
    from . import db as company_db
    if args.action == "status":
        print(json.dumps(company_db.status(config), ensure_ascii=False, indent=2))
        return 0
    if args.action == "test":
        report = company_db.test(config)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report.get("ok") else 1
    if not args.sql:
        print("db query needs --sql \"SELECT ...\"", file=sys.stderr)
        return 2
    try:
        result = company_db.query(config, args.sql, limit=args.limit or None)
    except (company_db.DbError, company_db.DbNotConfigured, OfflineViolation) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2))
        return 1
    print(json.dumps({"ok": True, **result}, ensure_ascii=False, indent=2, default=str))
    return 0


def cmd_v8i(args, config) -> int:
    from . import v8i as v8i_ready
    report = v8i_ready.probe(config) if args.probe else v8i_ready.status(config)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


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

    intake = sub.add_parser("intake", help="read an approved folder and write a traced brief")
    intake.add_argument("--root", action="append", default=[], metavar="LABEL=PATH",
                        help="an approved read-only folder; repeatable")
    intake.add_argument("--out", default="", help="where to write intake.json and brief.json")
    intake.add_argument("--title", default="")
    intake.add_argument("--max-files", dest="max_files", type=int)
    intake.add_argument("--max-file-bytes", dest="max_file_bytes", type=int)
    intake.add_argument("--max-total-bytes", dest="max_total_bytes", type=int)
    intake.add_argument("--max-depth", dest="max_depth", type=int)
    intake.set_defaults(func=cmd_intake)

    approve = sub.add_parser("approve-root", help="add one read-only folder to intake.roots")
    approve.add_argument("--path", required=True, help="the folder to approve for reading")
    approve.add_argument("--label", default="", help="a short name shown in the web page")
    approve.add_argument("--content", default="company", choices=("company", "synthetic", "public"),
                         help="what the folder holds; company content never leaves the machine")
    approve.add_argument("--config", default="", help="config file to update (default config/cadai.config.json)")
    approve.set_defaults(func=cmd_approve_root)

    learn = sub.add_parser("learn", help="list or select curated open-source learning sources")
    learn.add_argument("--query", default="")
    learn.add_argument("--tag", default="", help="comma-separated tags")
    learn.add_argument("--ids", default="", help="comma-separated catalog ids to resolve")
    learn.add_argument("--tags", action="store_true", help="list every available tag")
    learn.add_argument("--limit", type=int, default=5)
    learn.set_defaults(func=cmd_learn)

    project = sub.add_parser("project", help="plan and draw a whole project from an intake brief")
    project.add_argument("--intake", default="", help="folder with brief.json, or a brief.json/intake.json file")
    project.add_argument("--title", default="")
    project.add_argument("--units", default="", help="override the brief's units")
    project.add_argument("--sheet", default="", help="requested sheet as WIDTHxHEIGHT, e.g. 420x297")
    project.add_argument("--backend", default="", help="svg, dxf or microstation_v8i")
    project.add_argument("--planner", default="", help="ordered planners, e.g. rule_based,ollama")
    project.add_argument("--learning", default="", help="comma-separated catalog ids used as conventions")
    project.add_argument("--online-sections", dest="online_sections", default="",
                         help="section ids allowed to use the approved online path")
    project.add_argument("--approval-dir", dest="approval_dir", default="",
                         help="folder holding already-approved payload records")
    project.add_argument("--max-sections", dest="max_sections", type=int)
    project.add_argument("--dry-run", dest="dry_run", action="store_true")
    project.set_defaults(func=cmd_project)

    online = sub.add_parser("online", help="review or approve one exact online payload")
    online.add_argument("--approval", required=True, help="the approval file written by a project run")
    online.add_argument("--digest", default="", help="approve this digest (must match the file)")
    online.add_argument("--approved-by", dest="approved_by", default="engineer")
    online.add_argument("--body", action="store_true", help="print the exact payload body too")
    online.set_defaults(func=cmd_online)

    probe = sub.add_parser("probe", help="check the model-facing schema and, optionally, the local model")
    probe.add_argument("--model", default="", help="local model tag, e.g. qwen2.5-coder:7b")
    probe.add_argument("--timeout", type=int, default=0)
    probe.set_defaults(func=cmd_probe)

    database = sub.add_parser("db", help="company database: status, test, one read-only query")
    database.add_argument("action", choices=["status", "test", "query"], nargs="?", default="status")
    database.add_argument("--sql", help="a SELECT or WITH statement")
    database.add_argument("--limit", type=int, default=0)
    database.set_defaults(func=cmd_db)

    v8i = sub.add_parser("v8i", help="MicroStation V8i readiness: what is configured and what is unverified")
    v8i.add_argument("--probe", action="store_true", help="the full picture, not just the config check")
    v8i.set_defaults(func=cmd_v8i)

    backends = sub.add_parser("backends", help="list drawing backends")
    backends.set_defaults(func=cmd_backends)

    schema_cmd = sub.add_parser("schema", help="print the drawing spec JSON Schema")
    schema_cmd.set_defaults(func=cmd_schema)

    demo = sub.add_parser("demo", help="list or run a bundled synthetic project")
    demo.add_argument("--list", action="store_true")
    demo.add_argument("--project", default="", help="a folder name under demo/projects")
    demo.add_argument("--backend", default="svg")
    demo.add_argument("--planner", default="rule_based")
    demo.add_argument("--model", default="")
    demo.add_argument("--dry-run", dest="dry_run", action="store_true")
    demo.set_defaults(func=cmd_demo)

    provider = sub.add_parser("provider", help="show the provider catalog and the send path")
    provider.add_argument("--catalog", action="store_true", help="print the fixed catalog")
    provider.set_defaults(func=cmd_provider)

    history = sub.add_parser("history", help="inspect or refresh the company history location")
    history.add_argument("--status", action="store_true")
    history.add_argument("--refresh", action="store_true")
    history.add_argument("--search", default="")
    history.add_argument("--limit", type=int, default=5)
    history.set_defaults(func=cmd_history)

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
