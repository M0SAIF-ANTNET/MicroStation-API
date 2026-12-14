"""Probe what each routing decision actually does, end to end.

Submits one prompt through POST /api/jobs with a chosen planner and prints the
job's state, the planner that drew it, the model that was asked, the notes, the
item coverage and the sub-task routes the job card shows. The local model is a
stub: it counts requests and returns whatever spec file it is given, so a run
can be told apart from a drawing.

    python3 scripts/probe_routing.py freeform.txt rule_based
    python3 scripts/probe_routing.py freeform.txt ollama --spec garbage.json
"""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cadai.api.server import create_server  # noqa: E402
from cadai.config import load_config  # noqa: E402

HITS = {"model": 0, "body": None}


def make_stub(spec_path: Path | None):
    class Stub(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            HITS["model"] += 1
            raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            HITS["body"] = raw[:400].decode("utf-8", "replace")
            if spec_path is None or not spec_path.is_file():
                body = b'{"error":"no model in this test"}'
                self.send_response(503)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            spec = spec_path.read_text(encoding="utf-8")
            body = json.dumps({"model": "qwen-test:7b",
                               "message": {"role": "assistant", "content": spec},
                               "done": True}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass
    return Stub


def post(url, payload):
    request = urllib.request.Request(url, data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            return json.loads(response.read())
    except urllib.error.HTTPError as exc:
        return json.loads(exc.read())


def get(url):
    with urllib.request.urlopen(url, timeout=60) as response:
        return json.loads(response.read())


def main(argv):
    prompt_path = Path(argv[1])
    planner = argv[2] if len(argv) > 2 else "rule_based"
    spec_path = None
    if "--spec" in argv:
        spec_path = Path(argv[argv.index("--spec") + 1])
    prompt = prompt_path.read_text(encoding="utf-8").strip()
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        model = ThreadingHTTPServer(("127.0.0.1", 0), make_stub(spec_path))
        config = load_config(None, overrides={
            "paths": {"jobs": str(root / "jobs"), "logs": str(root / "logs"), "storage": "memory://",
                      "web": str(ROOT / "apps" / "web-platform"), "seed": ""},
            "network": {"local_model": {"host": "127.0.0.1", "port": model.server_port}},
            "planner": {"timeout": 0}})
        server = create_server(config, port=0)
        for listener in (server, model):
            threading.Thread(target=listener.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_port}"
        start = time.monotonic()
        status = post(base + "/api/jobs", {"prompt": prompt, "units": "mm", "backend": "svg",
                                          "planner": planner, "model": "qwen-test:7b"})
        job_id = status["job_id"]
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            status = get(f"{base}/api/jobs/{job_id}")
            if status.get("state") in ("succeeded", "partial", "failed", "cancelled"):
                break
            time.sleep(0.02)
        elapsed = time.monotonic() - start
        summary = status.get("spec_summary") or {}
        coverage = status.get("coverage") or {}
        print(f"prompt={prompt_path.name} planner={planner} -> state={status.get('state')} in {elapsed:.3f}s")
        print(f"  drew with: {summary.get('planner')!r} model={summary.get('model')!r} "
              f"ops={summary.get('op_count')} kinds={summary.get('operations')}")
        print(f"  model requests: {HITS['model']}")
        print(f"  notes: {summary.get('notes')}")
        print(f"  coverage: {json.dumps({k: coverage.get(k) for k in ('applicable','mode','counts')}, ensure_ascii=False)}")
        print(f"  error: {str(status.get('error'))[:300]}")
        print(f"  stages: {[row.get('stage') + ': ' + str(row.get('detail'))[:60] for row in (status.get('stages') or [])]}")
        subtasks = status.get("subtasks") or []
        routes = {}
        for row in subtasks:
            routes.setdefault((row.get("route"), row.get("state")), 0)
            routes[(row.get("route"), row.get("state"))] += 1
        print(f"  subtasks: {len(subtasks)} {routes}")
        if status.get("artifact"):
            print(f"  artifact: {status['artifact'].get('name')} {status['artifact'].get('bytes')} bytes")
        return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
