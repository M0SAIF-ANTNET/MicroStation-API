"""Browser check: Auto routes each item and two models share the work.

    python3 scripts/verify_auto_ui.py /downloads/final
"""
from __future__ import annotations

import json
import re
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scripts.cdp import Browser  # noqa: E402
from cadai.api.server import create_server  # noqa: E402
from cadai.config import load_config  # noqa: E402

PROMPT = """Mixed test sheet, A1, all mm:
1) border rectangle at (0,0) size 841x594
2) title block 250x60 at (575,10), text "MIXED SHEET" height 8 at (580,50)
3) a schematic of the feed line with the mixer and the tank arrangement
4) notes text "NOTES:" height 6 at (20,150)
5) a second schematic of the blower room and its ducting
6) a third schematic of the leachate collection area
"""
SEEN: list[str] = []


class Stub(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode("utf-8", "replace")
        try:
            payload = json.loads(raw)
            tag = str(payload.get("model") or "")
            text = " ".join(str(message.get("content") or "") for message in payload.get("messages") or [])
        except ValueError:
            tag, text = "", raw
        SEEN.append(tag)
        found = re.search(r"x=(-?\d+) y=(-?\d+) to x=(-?\d+) y=(-?\d+)", text)
        x0, y0, x1, y1 = (float(value) for value in found.groups()) if found else (20, 90, 400, 400)
        width, height = min(80.0, (x1 - x0) - 8), min(50.0, (y1 - y0) - 8)
        spec = {"spec_version": 1, "units": "mm", "operations": [
            {"op": "rectangle", "x": x0 + 4, "y": y0 + 4, "width": width, "height": height},
            {"op": "text", "value": tag.split(":")[0][:12], "x": x0 + 8, "y": y0 + height / 2, "height": 6},
            {"op": "line", "x1": x0 + 4, "y1": y0 + height + 10, "x2": x0 + 4 + width, "y2": y0 + height + 10}]}
        body = json.dumps({"model": tag, "message": {"role": "assistant", "content": json.dumps(spec)},
                           "done": True}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def run(out: Path) -> int:
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        model = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
        config = load_config(None, overrides={
            "paths": {"jobs": str(root / "jobs"), "logs": str(root / "logs"), "storage": "memory://",
                      "web": str(ROOT / "apps" / "web-platform"), "seed": ""},
            "network": {"local_model": {"host": "127.0.0.1", "port": model.server_port}},
            "planner": {"timeout": 0}})
        server = create_server(config, port=0)
        for listener in (server, model):
            threading.Thread(target=listener.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_port}"
        browser = Browser(width=1680, height=980)
        try:
            browser.goto(base + "/")
            browser.wait_for("document.getElementById('ref-limits').textContent.length > 0", timeout=20)
            browser.evaluate(
                "document.getElementById('new-task').click();"
                "document.getElementById('planner').value='auto';"
                "document.getElementById('model').value='qwen2.5-coder:7b, llama3.1:8b';"
                "document.getElementById('backend').value='svg';"
                "document.getElementById('units').value='mm';"
                "document.getElementById('prompt').value=" + json.dumps(PROMPT) + ";"
                "document.getElementById('submit').click()")
            browser.wait_for("document.querySelector('#canvas-inner svg') && "
                             "document.getElementById('st-state').textContent.includes('succeeded')", timeout=30)
            job_id = browser.evaluate("document.getElementById('st-job').textContent")
            scope = f'[data-job="{job_id}"]'
            browser.wait_for(f"document.querySelectorAll('{scope} .subtask').length >= 6", timeout=15)
            browser.evaluate(f"document.querySelector('{scope} details.subtasks').open = true")
            import time as _time
            _time.sleep(0.4)
            rows = browser.evaluate(f"[...document.querySelectorAll('{scope} .subtask')].map(n=>n.innerText)")
            browser.screenshot(str(out / "24-auto-two-models.png"))
            print("state:", browser.evaluate("document.getElementById('st-state').textContent"))
            print("sheet:", browser.evaluate("document.getElementById('st-sheet').textContent"))
            print("models asked:", SEEN)
            for row in rows:
                print("  ", " ".join(row.split())[:150])
            assert len(rows) == 6, rows
            flat = [row.lower() for row in rows]
            assert any("no model" in row for row in flat), rows
            assert sum("local model" in row for row in flat) == 3, rows
            assert "qwen2.5-coder:7b" in " ".join(rows) and "llama3.1:8b" in " ".join(rows), rows
            assert len(SEEN) == 3, SEEN
            print("ok")
            return 0
        finally:
            browser.close()


if __name__ == "__main__":
    raise SystemExit(run(Path(sys.argv[1] if len(sys.argv) > 1 else "/downloads/final")))
