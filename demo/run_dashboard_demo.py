"""End-to-end dashboard demo with a stub provider: no network, no key, no real send.

Starts the local API on a throwaway config (public demo mode, one allow-listed
host), runs the public-demo project, then walks the exact flow the page uses:

    run the project -> prepare one section's payload -> approve its digest
    -> send once (the stub records the bytes and answers with a valid spec)
    -> apply the reply and rebuild the sheet

Every outbound call goes to ``StubTransport``; nothing leaves the machine and no
key is read or needed. Run with ``--serve`` to keep the page up for clicking.

    python3 demo/run_dashboard_demo.py            # the scripted walk
    python3 demo/run_dashboard_demo.py --serve    # keep http://127.0.0.1:8765/ open
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
import threading
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cadai import netguard  # noqa: E402
from cadai.api.server import create_server  # noqa: E402
from cadai.config import load_config  # noqa: E402

SPEC = {"units": "mm", "operations": [
    {"op": "rectangle", "x": 0, "y": 0, "width": 200, "height": 120, "layer": "STRUCTURE"},
    {"op": "circle", "cx": 100, "cy": 60, "radius": 40, "layer": "STRUCTURE"},
    {"op": "text", "x": 10, "y": 132, "value": "FLANGE (stub reply)", "height": 5, "layer": "ANNOTATION"},
]}


class StubTransport:
    """Records what would have been sent and answers like a provider would."""

    def __init__(self) -> None:
        self.calls: list[dict] = []

    def __call__(self, url: str, body: bytes, headers) -> bytes:
        self.calls.append({"url": url, "body": body.decode("utf-8"), "headers": sorted(headers)})
        reply = {"choices": [{"message": {"content": json.dumps(SPEC)}}]}
        return json.dumps(reply).encode("utf-8")


def post(base: str, path: str, payload: dict) -> dict:
    request = Request(base + path, data=json.dumps(payload).encode(),
                      headers={"Content-Type": "application/json", "X-Cadai-Csrf": "1"}, method="POST")
    try:
        with urlopen(request, timeout=60) as response:
            return json.loads(response.read())
    except HTTPError as exc:
        raise SystemExit(f"{path} -> HTTP {exc.code}: {exc.read().decode('utf-8', 'replace')}") from exc


def get(base: str, path: str) -> dict:
    with urlopen(base + path, timeout=60) as response:
        return json.loads(response.read())


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--serve", action="store_true", help="keep serving instead of exiting")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()

    tmp = Path(tempfile.mkdtemp(prefix="cadai-demo-"))
    config = load_config(None, overrides={
        "paths": {"jobs": str(tmp / "jobs"), "logs": str(tmp / "logs"), "storage": "memory://",
                  "library": str(tmp / "library"), "archive_state": str(tmp / "archive.json"),
                  "rules": str(ROOT / "backend/engineering-knowledge/rules/default_rules.json"),
                  "symbols": [str(ROOT / "drawing-engine/symbols/library/basic.json")],
                  "web": str(ROOT / "apps/web-platform")},
        "online": {"mode": "public_demo",
                   "provider": {"kind": "openai", "base_url": "https://api.openai.com", "model": "demo-model"},
                   "allowed_hosts": ["api.openai.com"]},
        "network": {"allow_outbound": True, "allowed_hosts": ["api.openai.com"]},
        "retrieval": {"company": {"path": ""}},
    })
    netguard.install_guard(allow_outbound=True, allowed_hosts=["api.openai.com"])
    stub = StubTransport()
    server = create_server(config, port=args.port, online_transport=stub)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    # A clearly fake key so the demo exercises the same state a real user would
    # have. It is never sent anywhere: every call goes to StubTransport.
    server.RequestHandlerClass.online.session.configure(provider="openai", model="demo-model",
                                                        key="demo-not-a-real-key-000000")
    base = f"http://127.0.0.1:{server.server_address[1]}"
    print(f"dashboard: {base}/")
    try:
        job = post(base, "/api/demo/run", {"project": "05-public-demo-review", "backend": "svg",
                                          "planner": "rule_based", "dry_run": False})
        print(f"project {job['job_id']}: {job['state']}")
        target = next(section for section in job["sections"] if (section.get("routing") or {}).get("action") == "offer_online")
        print(f"section {target['id']}: local failed, action={target['routing']['action']}")
        prepared = post(base, "/api/online/prepare", {"job_id": job["job_id"], "section_id": target["id"]})
        print(f"prepared {prepared['bytes']} bytes, digest {prepared['digest'][:16]}…, to {prepared['host']}")
        approved = post(base, "/api/online/approve", {"job_id": job["job_id"], "section_id": target["id"],
                                                      "request_id": prepared["request_id"], "digest": prepared["digest"]})
        print(f"approved: {approved['status']}")
        sent = post(base, "/api/online/send", {"job_id": job["job_id"], "section_id": target["id"],
                                               "request_id": prepared["request_id"], "digest": prepared["digest"]})
        print(f"sent: {sent['status']}, reply ops={sent['operations']}, stub calls={len(stub.calls)}")
        try:
            post(base, "/api/online/send", {"job_id": job["job_id"], "section_id": target["id"],
                                            "request_id": prepared["request_id"], "digest": prepared["digest"]})
            print("second send: NOT REFUSED (this would be a bug)")
            return 1
        except SystemExit as exc:
            print("second send refused as designed:", str(exc)[:120])
        applied = post(base, "/api/online/apply", {"job_id": job["job_id"], "section_id": target["id"]})
        print(f"applied: new job {applied['job_id']} state={applied['state']} "
              f"sections={[s['status'] for s in applied['sections']]}")
        state = get(base, "/api/provider")
        print(f"provider state: mode={state['mode']} send_path={state['send_path']['available']} "
              f"key_configured={state['provider']['key_configured']}")
        print("stub payload preview:", stub.calls[0]["body"][:120] if stub.calls else "none")
    finally:
        if args.serve:
            print("serving; Ctrl+C to stop")
            try:
                threading.Event().wait()
            except KeyboardInterrupt:
                pass
        server.shutdown()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
