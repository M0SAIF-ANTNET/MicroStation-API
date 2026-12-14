"""Draw one enumerated prompt through the real job pipeline, with no model.

This is the same path the page uses: POST /api/jobs, the manager runs the job,
the requirement executor draws it. The local model is pointed at a stub that
answers 503 and counts requests, so a silent fallback shows up as a non-zero
count instead of hiding in a timeout.

    python3 scripts/render_test_prompt.py tests/fixtures/composting-line-numbered-ar.txt /downloads/final/composting-line
"""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cadai.api.server import create_server  # noqa: E402
from cadai.config import load_config  # noqa: E402

HITS = {"model": 0}


class StubModel(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802
        HITS["model"] += 1
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        body = b'{"error":"no model in this test"}'
        self.send_response(503)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):  # noqa: D102
        pass


def post(url: str, payload: dict) -> dict:
    data = json.dumps(payload).encode()
    request = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=120) as response:
        return json.loads(response.read())


def get(url: str) -> dict:
    with urllib.request.urlopen(url, timeout=60) as response:
        return json.loads(response.read())


def main(argv: list[str]) -> int:
    fixture = Path(argv[1]) if len(argv) > 1 else ROOT / "tests" / "fixtures" / "composting-line-numbered-ar.txt"
    stem = Path(argv[2]) if len(argv) > 2 else Path("/downloads/final/composting-line")
    prompt = fixture.read_text(encoding="utf-8").strip()
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        model = ThreadingHTTPServer(("127.0.0.1", 0), StubModel)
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
                                          "planner": "ollama", "model": "qwen-test:7b"})
        job_id = status["job_id"]
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            status = get(f"{base}/api/jobs/{job_id}")
            if status.get("state") in ("succeeded", "partial", "failed", "cancelled"):
                break
            time.sleep(0.02)
        elapsed = time.monotonic() - start
        print(f"state={status.get('state')} in {elapsed:.3f}s, model requests={HITS['model']}")
        print("spec_summary:", json.dumps(status.get("spec_summary"), ensure_ascii=False))
        coverage = status.get("coverage") or {}
        print("coverage:", json.dumps({k: coverage.get(k) for k in ("applicable", "mode", "counts", "requirements")},
                                      ensure_ascii=False))
        for row in coverage.get("items") or []:
            print("  item", row["index"], row["status"], row["problems"][:2])
        formats = get(f"{base}/api/jobs/{job_id}/export/formats")
        print("page:", json.dumps(formats.get("page"), ensure_ascii=False), "formats:",
              [row.get("format") or row.get("name") for row in (formats.get("formats") or [])])
        artifact = status.get("artifact")
        print("artifact:", artifact)
        if artifact:
            source = root / "jobs" / job_id / str(artifact.get("name") or "preview.svg")
            target = stem.with_suffix(".svg")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
            print("svg:", target, target.stat().st_size, "bytes")
        print("stages:", json.dumps(status.get("stages") or status.get("stage_history") or [], ensure_ascii=False)[:600])
        return 0 if status.get("state") == "succeeded" and HITS["model"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
