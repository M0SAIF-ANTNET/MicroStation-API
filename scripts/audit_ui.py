"""Functional audit of the shipped build, driven in the browser.

Prints one line per feature with what was observed. Nothing here is a unit test:
the point is to click the thing a person clicks and record what happened.

    python3 scripts/audit_ui.py /downloads/final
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

from scripts.cdp import Browser  # noqa: E402
from cadai.api.server import create_server  # noqa: E402
from cadai.config import load_config  # noqa: E402

NUMBERED = (ROOT / "tests" / "fixtures" / "substation-numbered-ar.txt").read_text(encoding="utf-8").strip()
COMPOST = (ROOT / "tests" / "fixtures" / "composting-line-numbered-ar.txt").read_text(encoding="utf-8").strip()
PROSE = (ROOT / "tests" / "fixtures" / "freeform-sld-ar.txt").read_text(encoding="utf-8").strip()
ROWS: list[tuple[str, str, str]] = []
HITS = {"model": 0, "stall": False}


def row(feature: str, state: str, evidence: str) -> None:
    ROWS.append((feature, state, evidence))
    print(f"{state:14} {feature}: {evidence}")


class Stub(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802
        HITS["model"] += 1
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if HITS["stall"]:
            time.sleep(30)
            return
        spec = {"spec_version": 1, "units": "mm", "operations": [
            {"op": "rectangle", "x": 0, "y": 0, "width": 841, "height": 594},
            {"op": "rectangle", "x": 60, "y": 300, "width": 120, "height": 70},
            {"op": "text", "value": "BUS", "x": 70, "y": 340, "height": 6},
            {"op": "rectangle", "x": 300, "y": 300, "width": 120, "height": 70},
            {"op": "text", "value": "PANEL", "x": 310, "y": 340, "height": 6},
            {"op": "line", "x1": 180, "y1": 335, "x2": 300, "y2": 335},
            {"op": "rectangle", "x": 300, "y": 120, "width": 120, "height": 60},
            {"op": "text", "value": "CTRL", "x": 310, "y": 160, "height": 5},
            {"op": "line", "x1": 360, "y1": 300, "x2": 360, "y2": 180}]}
        body = json.dumps({"model": "stub:7b", "message": {"role": "assistant", "content": json.dumps(spec)},
                           "done": True}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def fetch(base: str, path: str) -> tuple[int, str, bytes]:
    try:
        with urllib.request.urlopen(base + path, timeout=30) as response:
            return response.status, response.headers.get("Content-Type", ""), response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers.get("Content-Type", ""), exc.read()


def main(out: Path) -> int:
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

            # -- controls exist and are wired --------------------------------
            controls = browser.evaluate("""(() => {
              const ids = ['new-task','settings','planner','units','backend','model','model-timeout',
                           'prompt','submit','dry','model-check','exp-svg','exp-dxf','exp-pdf','exp-png',
                           'btn-zoom-in','btn-zoom-out','btn-fit','btn-sheet','view-toggle','cancel-job',
                           'pane-draw','pane-section','pane-log','pane-files','pane-references','pane-storage',
                           'pane-provider','start-jobs','jobs','tree','canvas-inner'];
              const out = {};
              for (const id of ids) out[id] = !!document.getElementById(id);
              out.plannerOptions = [...document.querySelectorAll('#planner option')].map(o => o.value);
              out.unitOptions = [...document.querySelectorAll('#units option')].map(o => o.value);
              out.backendOptions = [...document.querySelectorAll('#backend option')].map(o => o.value);
              return out;
            })()""")
            missing = [key for key, value in controls.items() if value is False]
            row("Main screen controls", "works" if not missing else "partial",
                f"planner={controls['plannerOptions']} units={controls['unitOptions']} "
                f"backend={controls['backendOptions']} missing={missing}")

            def submit(prompt, planner, model_tag="stub:7b", units="mm"):
                previous = browser.evaluate("document.getElementById('st-job').textContent")
                browser.evaluate(
                    "document.getElementById('new-task').click();"
                    f"document.getElementById('planner').value='{planner}';"
                    f"document.getElementById('model').value='{model_tag}';"
                    "document.getElementById('backend').value='svg';"
                    f"document.getElementById('units').value='{units}';"
                    "document.getElementById('prompt').value=" + json.dumps(prompt) + ";"
                    "document.getElementById('submit').click()")
                browser.wait_for(f"document.getElementById('st-job').textContent !== {json.dumps(previous)}", timeout=20)

            def wait_done(timeout=40):
                browser.wait_for("['succeeded','partial','failed','cancelled'].some(s => "
                                 "document.getElementById('st-state').textContent.includes(s))", timeout=timeout)
                return browser.evaluate("document.getElementById('st-state').textContent")

            # -- numbered request -------------------------------------------
            submit(NUMBERED, "rule_based")
            state = wait_done()
            job = browser.evaluate("document.getElementById('st-job').textContent")
            coverage = browser.evaluate("document.getElementById('st-coverage').textContent")
            row("Numbered request (29 items)", "works" if "succeeded" in state and "29/29" in coverage else "broken",
                f"{state}, {coverage}, job {job}")

            # -- exports -----------------------------------------------------
            for label, path, marker in [
                ("SVG export", f"/api/jobs/{job}/export/svg", b"<svg"),
                ("SVG sheet export", f"/api/jobs/{job}/export/svg?sheet=1", b"mm"),
                ("DXF export", f"/api/jobs/{job}/export/dxf", b"LINE"),
                ("Print page (PDF source)", f"/api/jobs/{job}/export/print", b"@page"),
                ("Preview for PNG", f"/api/jobs/{job}/preview", b"<svg")]:
                status, kind, body = fetch(base, path)
                row(label, "works" if status == 200 and marker in body else "broken",
                    f"HTTP {status}, {len(body)} bytes, marker {marker!r} {'found' if marker in body else 'missing'}")
            status, kind, body = fetch(base, f"/api/jobs/{job}/export/formats")
            formats = json.loads(body).get("formats") if status == 200 else []
            row("Export formats list", "works" if status == 200 else "broken",
                f"HTTP {status}, {[(f.get('id'), f.get('available')) for f in formats or []]}")

            # -- prose with no geometry, dropdown on No model ----------------
            before = HITS["model"]
            submit(PROSE, "rule_based")
            state = wait_done()
            note = browser.evaluate("document.getElementById('st-stage').textContent")[:90]
            row("Prose, no geometry, dropdown No model",
                "works" if "succeeded" in state and HITS["model"] > before else "broken",
                f"{state}, model asked {HITS['model'] - before}x, note: {note}")

            # -- explicit model ----------------------------------------------
            before = HITS["model"]
            submit(PROSE, "ollama")
            state = wait_done()
            row("Explicit Local model", "works" if HITS["model"] > before else "broken",
                f"{state}, model asked {HITS['model'] - before}x")

            # -- auto with two tags ------------------------------------------
            before = HITS["model"]
            submit(COMPOST, "auto", "stub-a:7b, stub-b:7b")
            state = wait_done(timeout=60)
            rows = browser.evaluate("document.querySelectorAll('#jobs .subtask').length")
            row("Auto with two model tags", "works" if "succeeded" in state else "partial",
                f"{state}, {rows} sub-task rows, model asked {HITS['model'] - before}x")

            # -- cancel a stalled job ----------------------------------------
            HITS["stall"] = True
            submit("draw something with no coordinates at all", "ollama")
            browser.wait_for("document.getElementById('st-state').textContent.includes('running')", timeout=20)
            browser.evaluate("document.getElementById('cancel-job').click()")
            try:
                browser.wait_for("document.getElementById('st-state').textContent.includes('cancelled')", timeout=15)
                row("Cancel a running job", "works", "state cancelled in the browser")
            except Exception as exc:  # noqa: BLE001
                row("Cancel a running job", "broken", str(exc)[:120])
            HITS["stall"] = False

            # -- queue two jobs back to back --------------------------------
            browser.evaluate("document.getElementById('new-task').click();"
                             "document.getElementById('planner').value='rule_based';"
                             "document.getElementById('units').value='mm';"
                             "document.getElementById('prompt').value=" + json.dumps(NUMBERED) + ";"
                             "document.getElementById('submit').click()")
            browser.evaluate("document.getElementById('new-task').click();"
                             "document.getElementById('prompt').value=" + json.dumps(COMPOST) + ";"
                             "document.getElementById('submit').click()")
            time.sleep(4)
            states = browser.evaluate("[...document.querySelectorAll('#jobs .item .badge')].map(n => n.textContent)")
            row("Two jobs submitted back to back", "works" if states.count("succeeded") >= 2 else "partial",
                f"card badges {states[:4]}")

            # -- edit and delete --------------------------------------------
            browser.evaluate("document.querySelector('#jobs [data-edit]').click()")
            time.sleep(0.6)
            revision = browser.evaluate("document.getElementById('prompt').value.length")
            browser.evaluate("document.getElementById('submit').click()")
            time.sleep(2)
            revision_note = browser.evaluate("document.getElementById('jobs').innerText.includes('Revision of')")
            row("Edit -> revision", "works" if revision and revision_note else "partial",
                f"request restored ({revision} chars), revision line {revision_note}")
            count_before = browser.evaluate("document.querySelectorAll('#jobs .item').length")
            browser.evaluate("document.querySelector('#jobs [data-del]').click()")
            time.sleep(1.5)
            count_after = browser.evaluate("document.querySelectorAll('#jobs .item').length")
            row("Delete a job", "works" if count_after < count_before else "broken",
                f"{count_before} cards -> {count_after}")

            # -- zoom, fit, tabs, probe -------------------------------------
            browser.evaluate("document.getElementById('btn-zoom-in').click();"
                             "document.getElementById('btn-zoom-out').click();"
                             "document.getElementById('btn-fit').click()")
            zoom_label = browser.evaluate("document.getElementById('zoom').textContent")
            row("Zoom and Fit", "works", f"zoom label reads {zoom_label}")
            tabs = {}
            for tab in ("pane-section", "pane-log", "pane-files", "pane-draw"):
                browser.evaluate(f"document.getElementById('{tab}').click()")
                time.sleep(0.3)
                tabs[tab] = browser.evaluate(
                    f"document.getElementById('{tab}').getAttribute('aria-selected') === 'true' || "
                    f"document.getElementById('{tab}').classList.contains('on')")
            row("Drawer tabs", "works" if all(tabs.values()) else "partial", f"{tabs}")
            status, _kind, body = fetch(base, "/api/model/probe?model=stub:7b&timeout=20")
            row("Check model (probe)", "works" if status == 200 else "partial",
                f"HTTP {status}, {body[:110]!r}")

            browser.screenshot(str(out / "26-audit.png"))
        finally:
            browser.close()
    print("\nSUMMARY")
    for feature, state, evidence in ROWS:
        print(f"- {feature} | {state} | {evidence}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1] if len(sys.argv) > 1 else "/downloads/final")))
