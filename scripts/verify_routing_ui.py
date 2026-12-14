"""Browser check: routing, step rows on every path, and a counter that stops.

Three things this proves in the real page, not in the CSS:

1. A prose request with the Planner dropdown on "No model" is sent to the local
   model by the app itself, and the card says why.
2. A job that went through the model shows its steps with the route that ran
   them, the same way a no-model job shows its requirement rows.
3. A finished job's elapsed time stops: the text two ticks apart is identical.

    python3 scripts/verify_routing_ui.py /downloads/shots
"""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scripts.cdp import Browser  # noqa: E402
from cadai.api.server import create_server  # noqa: E402
from cadai.config import load_config  # noqa: E402

PROSE = (ROOT / "tests" / "fixtures" / "freeform-sld-ar.txt").read_text(encoding="utf-8").strip()
NUMBERED = (ROOT / "tests" / "fixtures" / "composting-line-numbered-ar.txt").read_text(encoding="utf-8").strip()
HITS = {"model": 0}

DRAWING = {"spec_version": 1, "units": "mm", "operations": [
    {"op": "rectangle", "x": 0, "y": 0, "width": 841, "height": 594},
    {"op": "rectangle", "x": 40, "y": 300, "width": 120, "height": 70},
    {"op": "text", "value": "66 kV BUS", "x": 50, "y": 345, "height": 7},
    {"op": "text", "value": "CB1", "x": 50, "y": 320, "height": 5},
    {"op": "rectangle", "x": 300, "y": 300, "width": 120, "height": 70},
    {"op": "text", "value": "11 kV BUS", "x": 310, "y": 345, "height": 7},
    {"op": "text", "value": "T1", "x": 310, "y": 320, "height": 5},
    {"op": "line", "x1": 160, "y1": 335, "x2": 300, "y2": 335},
    {"op": "rectangle", "x": 300, "y": 120, "width": 120, "height": 60},
    {"op": "text", "value": "CONTROL PANEL", "x": 310, "y": 160, "height": 5},
    {"op": "line", "x1": 360, "y1": 300, "x2": 360, "y2": 180},
]}


PILE = {"spec_version": 1, "units": "mm", "operations": [
    row for index in range(10) for row in (
        {"op": "line", "x1": 100, "y1": 380 - index * 3, "x2": 700, "y2": 380 - index * 3},
        {"op": "text", "value": "LABEL " + str(index), "x": 140, "y": 380, "height": 5})]}


STRIP = {"spec_version": 1, "units": "mm", "operations": [
    row for index in range(10) for row in (
        {"op": "line", "x1": 0, "y1": 40 + index * 3, "x2": 810, "y2": 40 + index * 3},
        {"op": "text", "value": "ROW " + str(index), "x": 10 + index * 60, "y": 70, "height": 5})]}


class StubModel(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802
        HITS["model"] += 1
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        # The same model, asked a request it cannot lay out: a pile of lines.
        spec = STRIP if b"STRIP" in raw else (PILE if b"PILE" in raw else DRAWING)
        body = json.dumps({"model": "qwen-test:7b",
                           "message": {"role": "assistant", "content": json.dumps(spec)},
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
        browser = Browser(width=1680, height=980)
        try:
            browser.goto(base + "/")
            browser.wait_for("document.getElementById('ref-limits').textContent.length > 0", timeout=20)

            def submit(prompt, planner):
                browser.evaluate(
                    "document.getElementById('new-task').click();"
                    f"document.getElementById('planner').value='{planner}';"
                    "document.getElementById('model').value='qwen2.5-coder:7b';"
                    "document.getElementById('backend').value='svg';"
                    "document.getElementById('units').value='mm';"
                    "document.getElementById('prompt').value=" + json.dumps(prompt) + ";"
                    "document.getElementById('submit').click()")

            # 1 + 2: prose, dropdown on No model, the app routes it to the model
            submit(PROSE, "rule_based")
            browser.wait_for("document.querySelector('#canvas-inner svg') && "
                             "document.getElementById('st-state').textContent.includes('succeeded')", timeout=25)
            card = browser.evaluate("document.getElementById('jobs').innerText")
            stage_line = browser.evaluate("document.getElementById('st-stage').textContent")
            subtasks = browser.evaluate("document.querySelectorAll('#jobs .subtask').length")
            badges = browser.evaluate("[...document.querySelectorAll('#jobs .subtask .badge')].map(n=>n.textContent)")
            browser.screenshot(str(out / "21-model-job-steps.png"))
            open_id = browser.evaluate("document.getElementById('st-job').textContent")
            browser.evaluate(f"document.querySelector('[data-job=\"{open_id}\"] details.subtasks').open = true")
            time.sleep(0.4)
            browser.screenshot(str(out / "21b-model-job-steps-open.png"))
            print("prose on No model -> state:", browser.evaluate("document.getElementById('st-state').textContent"))
            print("  status line:", stage_line)
            print("  model requests:", HITS["model"])
            print("  sub-task rows:", subtasks, "badges:", sorted(set(badges)))
            assert "no coordinates" in stage_line, stage_line
            assert "local model" in stage_line, stage_line
            assert subtasks >= 3, subtasks
            assert badges[0] == "No model", badges   # the first try was the no-model parser
            assert "Local model" in badges, badges    # then the app moved it to the model
            assert "no coordinates" in card, card[:400]

            # 3: the elapsed time on a finished job does not keep climbing
            first = browser.evaluate("document.querySelector('#jobs .item .s').innerText")
            time.sleep(3.2)
            second = browser.evaluate("document.querySelector('#jobs .item .s').innerText")
            print("  elapsed now:", first.splitlines()[0], "| after 3s:", second.splitlines()[0])
            assert first.splitlines()[0] == second.splitlines()[0], (first, second)

            # 4: the numbered path is untouched: 24/24, every row routed No model
            submit(NUMBERED, "rule_based")
            browser.wait_for("document.getElementById('st-coverage').textContent.includes('24/24')", timeout=25)
            job_id = browser.evaluate("document.getElementById('st-job').textContent")
            scope = f'[data-job="{job_id}"]'
            browser.wait_for(f"document.querySelectorAll('{scope} .subtask').length >= 75", timeout=15)
            rows = browser.evaluate(f"document.querySelectorAll('{scope} .subtask').length")
            numbered_badges = browser.evaluate(
                f"[...document.querySelectorAll('{scope} .subtask .badge')].map(n=>n.textContent)")
            browser.screenshot(str(out / "22-numbered-still-no-model.png"))
            print("numbered -> coverage:", browser.evaluate("document.getElementById('st-coverage').textContent"),
                  "rows:", rows, "badges:", sorted(set(numbered_badges)))
            assert rows == 75, rows
            assert set(numbered_badges) == {"No model"}, numbered_badges

            # 5: a model plan that is a pile of lines is refused, not shown
            before = HITS["model"]
            submit(PROSE + "\n\nPILE", "rule_based")
            browser.wait_for("document.getElementById('st-state').textContent.includes('failed')", timeout=25)
            error = browser.evaluate("document.querySelector('#jobs [data-job=\"' + "
                                     "document.getElementById('st-job').textContent + '\"] .why.bad-text').textContent")
            browser.screenshot(str(out / "23-pile-refused.png"))
            print("pile -> state:", browser.evaluate("document.getElementById('st-state').textContent"),
                  "| model attempts:", HITS["model"] - before)
            print("  reason:", error[:160])
            assert "not a usable drawing" in error, error
            assert HITS["model"] - before == 2, HITS["model"] - before
            # 6: an A1 request answered with a 810 x 110 strip is refused
            before = HITS["model"]
            submit(PROSE + "\n\nSTRIP", "rule_based")
            browser.wait_for("document.getElementById('st-state').textContent.includes('failed')", timeout=25)
            strip_error = browser.evaluate("document.querySelector('#jobs [data-job=\"' + "
                                           "document.getElementById('st-job').textContent + '\"] .why.bad-text').textContent")
            browser.screenshot(str(out / "25-strip-refused.png"))
            print("strip -> state:", browser.evaluate("document.getElementById('st-state').textContent"),
                  "| attempts:", HITS["model"] - before)
            print("  reason:", strip_error[:170])
            full = browser.evaluate(
                "fetch('/api/jobs/' + document.getElementById('st-job').textContent)"
                ".then(r => r.json()).then(j => j.error)", await_promise=True)
            print("  full reason:", str(full)[:200])
            assert "841 x 594" in str(full) and "810" in str(full), full
            assert HITS["model"] - before == 2, HITS["model"] - before
            print("ok")
            return 0
        finally:
            browser.close()


if __name__ == "__main__":
    raise SystemExit(run(Path(sys.argv[1] if len(sys.argv) > 1 else "/downloads/shots")))
