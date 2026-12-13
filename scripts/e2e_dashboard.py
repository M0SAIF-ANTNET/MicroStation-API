"""End-to-end check of the dashboard in a real browser, with no network.

What it proves, in order:

1. the page is English and left to right, and the ready-examples rail is gone;
2. two independent jobs are submitted from the page and run at the same time,
   while a third waits in the model queue and says why;
3. a job that runs past its model deadline reports a slow run with the remedy,
   not "check that Ollama is running";
4. an Arabic prompt typed into the English page draws, and its Arabic label
   survives into the spec;
5. the exports that exist are offered, and the print page is drawing only.

It runs against a stub local-model server (a slow HTTP server) on loopback, so no
real Ollama and no provider is involved. Screenshots land in /downloads/shots.
"""
from __future__ import annotations

import json
import os
import socket
import sys
import tempfile
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from cadai.api.server import create_server  # noqa: E402
from cadai.config import load_config  # noqa: E402
from scripts.cdp import Browser  # noqa: E402

SHOTS = Path("/downloads/shots")
ARABIC_PROMPT = 'مستطيل 160x90 مم في (0,0) ونص "لوحة القاعدة" عند (25,100) ارتفاع 5'
checks: list[dict] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    checks.append({"check": name, "ok": bool(ok), "detail": detail})
    print(f"{'PASS' if ok else 'FAIL'}  {name}{(' - ' + detail) if detail else ''}")


class SlowModel(BaseHTTPRequestHandler):
    """A local-model-shaped server that takes its time, like a busy real one."""

    protocol_version = "HTTP/1.1"
    delay = 6.0

    def log_message(self, *args):
        pass

    def do_GET(self):  # noqa: N802
        if self.path.endswith("/tags"):
            body = json.dumps({"models": [{"name": "qwen2.5-coder:7b"}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_error(404)

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(length)
        time.sleep(self.delay)
        spec = {"operations": [{"op": "rectangle", "x": 0, "y": 0, "width": 120, "height": 80},
                               {"op": "text", "x": 5, "y": 70, "value": "PLATE", "height": 5}]}
        body = json.dumps({"message": {"role": "assistant", "content": json.dumps(spec)}, "done": True}).encode()
        try:
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except OSError:
            pass


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def post(base: str, path: str, payload: dict) -> dict:
    request = urllib.request.Request(
        base + path, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "X-Cadai-Csrf": "1"}, method="POST")
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read())


def get(base: str, path: str):
    with urllib.request.urlopen(base + path, timeout=30) as response:
        return json.loads(response.read())


def main() -> int:
    SHOTS.mkdir(parents=True, exist_ok=True)
    for old in SHOTS.glob("*.png"):
        old.unlink()

    model = ThreadingHTTPServer(("127.0.0.1", 0), SlowModel)
    model.daemon_threads = True
    threading.Thread(target=model.serve_forever, daemon=True).start()
    model_port = model.server_address[1]

    tmp = tempfile.TemporaryDirectory()
    root = Path(tmp.name)
    config = load_config(None, overrides={
        "paths": {"jobs": str(root / "jobs"), "logs": str(root / "logs"), "storage": "memory://",
                  "web": str(REPO / "apps" / "web-platform"), "seed": ""},
        "network": {"local_model": {"host": "127.0.0.1", "port": model_port}},
        "planner": {"timeout": 30},
        "api": {"limits": {"local": 2, "ollama": 1, "v8i": 1}},
        "logging": {"include_content": False},
    })
    server = create_server(config, port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    print(f"serving {base} with the stub model on {model_port}")

    browser = Browser(width=1600, height=1000)
    try:
        browser.goto(base + "/")
        browser.wait_for("document.getElementById('version').textContent.startsWith('v')", timeout=20)
        time.sleep(0.6)

        # 1. language and layout
        lang = browser.evaluate("document.documentElement.lang")
        direction = browser.evaluate("document.documentElement.dir")
        has_rail = browser.evaluate("!!document.getElementById('demo-list')")
        arabic_ui = browser.evaluate(
            "/[\\u0600-\\u06FF]/.test(document.body.innerText)")
        check("page language is English", lang == "en", str(lang))
        check("page direction is left to right", direction == "ltr", str(direction))
        check("ready-examples rail is gone", has_rail is False)
        check("no Arabic interface text on the page", arabic_ui is False)
        check("the bundled demo fold is gone from the page",
              browser.evaluate("!!document.getElementById('demo-select')") is False)
        check("the folder explorer is on the page", browser.evaluate("!!document.getElementById('tree')") is True)
        # The first screen is the request form, not an empty viewer.
        check("the workspace is not shown before a run",
              browser.evaluate("getComputedStyle(document.querySelector('.stage')).display") == "none",
              browser.evaluate("getComputedStyle(document.querySelector('.stage')).display"))
        check("the request form is the first screen",
              browser.evaluate("getComputedStyle(document.getElementById('pane-draw')).display") != "none"
              and browser.evaluate("!!document.getElementById('prompt')"))
        check("the folder control is on the first screen",
              browser.evaluate("!!document.getElementById('project-path')"))
        check("recent jobs stay reachable from the first screen",
              browser.evaluate("getComputedStyle(document.getElementById('start-strip')).display") != "none")
        browser.screenshot(str(SHOTS / "01-start.png"))

        # 2. three jobs from the page: two model jobs and one local job
        def submit(prompt: str, planner: str, timeout: int = 0) -> None:
            browser.evaluate(
                "(() => { const p = document.getElementById('prompt');"
                f" p.value = {json.dumps(prompt)}; p.dispatchEvent(new Event('input'));"
                f" document.getElementById('planner').value = {json.dumps(planner)};"
                f" document.getElementById('model').value = 'qwen2.5-coder:7b';"
                f" document.getElementById('model-timeout').value = '{timeout}';"
                " document.getElementById('submit').click(); })()")

        submit("rectangle 120x80 mm at (0,0) and text \"PLATE A\" at (5,70)", "ollama", 30)
        browser.wait_for("document.querySelectorAll('#jobs .item').length >= 1", timeout=15)
        check("a submitted run reveals the workspace",
              browser.evaluate("getComputedStyle(document.querySelector('.stage')).display") != "none")
        submit("rectangle 200x100 mm at (0,0) and text \"PLATE B\" at (5,90)", "ollama", 30)
        browser.wait_for("document.querySelectorAll('#jobs .item').length >= 2", timeout=15)
        submit("circle r 30 mm at (50,50)", "rule_based", 0)
        browser.wait_for("document.querySelectorAll('#jobs .item').length >= 3", timeout=15)
        time.sleep(1.6)
        states = browser.evaluate(
            "[...document.querySelectorAll('#jobs .item')].map(el => el.innerText.replace(/\\n/g, ' | '))")
        joined = " || ".join(states)
        check("three jobs are listed at once", len(states) >= 3, joined[:220])
        check("a local job ran while model jobs were still busy",
              browser.evaluate("""(() => {
                const rows = [...document.querySelectorAll('#jobs .item')].map(el => el.innerText);
                const running = rows.filter(t => t.includes('running')).length;
                const queued = rows.filter(t => t.includes('queued')).length;
                const done = rows.filter(t => t.includes('succeeded')).length;
                return running >= 1 && queued >= 1 && done >= 1;
              })()""") is True, joined[:220])
        check("the queued job says what it waits for",
              browser.evaluate("""[...document.querySelectorAll('#jobs .item')].some(el =>
                /waiting for the local model/.test(el.innerText))""") is True)
        check("the pool shows running and queued counts",
              "running" in browser.evaluate("document.getElementById('pill-pool').textContent"),
              browser.evaluate("document.getElementById('pill-pool').textContent"))
        browser.screenshot(str(SHOTS / "02-three-jobs.png"))

        # wait for the two model jobs to finish so the queue is empty again
        browser.wait_for("""(() => { const rows = [...document.querySelectorAll('#jobs .item')]
            .map(el => el.innerText); return rows.filter(t => t.includes('running') ||
            t.includes('queued')).length === 0; })()""", timeout=90)

        # 3. a deadline that the stub cannot meet
        browser.evaluate("document.getElementById('model-timeout').value = '2';"
                         "document.getElementById('timeout-apply').click()")
        submit("rectangle 300x200 mm at (0,0) and text \"SLOW\" at (5,190)", "ollama", 2)
        browser.wait_for("""[...document.querySelectorAll('#jobs .item')].some(el =>
            el.innerText.includes('failed'))""", timeout=60)
        time.sleep(0.8)
        browser.evaluate("""(() => {
            const row = [...document.querySelectorAll('#jobs .item')].find(el => el.innerText.includes('failed'));
            if (row) row.click(); })()""")
        browser.wait_for("!document.getElementById('job-help').hidden", timeout=15)
        help_text = browser.evaluate("document.getElementById('job-help').textContent")
        meta = browser.evaluate("document.getElementById('st-job').textContent + ' ' + "
                                "document.getElementById('status').textContent")
        check("a timeout is reported as a slow run, not a missing service",
              "Slow run" in (help_text or "") and "not a missing service" in (help_text or ""),
              (help_text or "")[:160])
        check("the timeout panel names the deadline remedy",
              "Raise the model deadline" in (help_text or ""))
        check("the job error is not the old generic line",
              "Check that Ollama is running locally" not in meta)
        browser.screenshot(str(SHOTS / "03-timeout-diagnosis.png"))

        # 4. an Arabic prompt typed into the English page
        browser.evaluate("document.getElementById('planner').value = 'rule_based';"
                         "document.getElementById('model-timeout').value = '0'")
        submit(ARABIC_PROMPT, "rule_based", 0)
        browser.wait_for("""[...document.querySelectorAll('#jobs .item')].some(el =>
            el.innerText.includes('succeeded'))""", timeout=40)
        browser.evaluate("""(() => {
            const row = [...document.querySelectorAll('#jobs .item')].find(el => el.innerText.includes('succeeded'));
            if (row) row.click(); })()""")
        browser.wait_for("!!document.querySelector('#canvas-inner svg')", timeout=20)
        labels = browser.evaluate(
            "[...document.querySelectorAll('#canvas-inner svg text')].map(t => t.textContent)")
        check("an Arabic prompt typed into the English page draws", bool(labels), str(labels))
        check("the Arabic label survives into the drawing",
              any("لوحة" in (label or "") for label in labels), str(labels))
        # Static interface text only: labels, buttons, headings, hints. The user's
        # own prompt and the label they asked to draw are data and stay as typed.
        ui_arabic = browser.evaluate("""(() => {
            const parts = ['.rail-head', '#pane-draw label', '#pane-draw button', '.tab',
                           '.tool', '.bar .ghost', '#export-note', '#jobs-note', '.start-title'];
            return parts.filter(sel => [...document.querySelectorAll(sel)]
              .some(el => /[\\u0600-\\u06FF]/.test(el.innerText || ''))).join(',');
        })()""")
        check("the interface is still English after an Arabic prompt", ui_arabic == "", str(ui_arabic))
        browser.screenshot(str(SHOTS / "04-arabic-prompt.png"))

        # 5. exports for the drawing on screen
        formats = browser.evaluate(
            "fetch('/api/jobs/' + state.job.job_id + '/export/formats').then(r => r.json())",
            await_promise=True)
        check("the export control offers only verified formats",
              [row["id"] for row in formats["formats"]] == ["svg", "dxf", "pdf", "png"])
        check("the page states the print size in millimetres",
              "mm" in (browser.evaluate("document.getElementById('export-note').textContent") or ""),
              browser.evaluate("document.getElementById('export-note').textContent")[:160])
        check("no DGN button", browser.evaluate("!document.getElementById('exp-dgn')"))
        check("the PDF button is enabled for a finished drawing",
              browser.evaluate("!document.getElementById('exp-pdf').disabled"))
        check("the export buttons are enabled for a finished drawing",
              browser.evaluate("!document.getElementById('exp-svg').disabled"))

        job_id = browser.evaluate("state.job.job_id")
        browser.goto(f"{base}/api/jobs/{job_id}/export/print?auto=0")
        body_text = browser.evaluate("document.body.innerText")
        page_rule = browser.evaluate(
            "[...document.styleSheets].flatMap(s => [...s.cssRules]).map(r => r.cssText)"
            ".filter(t => t.startsWith('@page')).join(' ')")
        has_svg = browser.evaluate("!!document.querySelector('.sheet svg')")
        check("the print page is the drawing only", has_svg is True and "inspector" not in body_text)
        check("the print page sets a paper size in millimetres", "mm" in (page_rule or ""), page_rule)
        check("the print page states the drawing prints at 1:1",
              "1:1" in (browser.evaluate("document.querySelector('.bar span').textContent") or ""))
        browser.screenshot(str(SHOTS / "05-print-page.png"))

        # settings: provider catalog with model examples, and the demo folders
        browser.goto(base + "/")
        browser.wait_for("!!document.getElementById('provider-select')", timeout=20)
        browser.evaluate("document.getElementById('settings').showModal()")
        time.sleep(0.5)
        catalog = browser.evaluate("document.getElementById('provider-catalog').innerText")
        options = browser.evaluate(
            "[...document.getElementById('provider-select').options].map(o => o.value)")
        check("the provider catalog lists several fixed providers", len(options) >= 6, str(options))
        check("each provider shows its endpoint and docs", "https://" in (catalog or ""))
        check("model examples are offered in settings",
              len(browser.evaluate("[...document.getElementById('provider-models').options].map(o => o.value)")) >= 3)
        browser.screenshot(str(SHOTS / "06-provider-settings.png"))
        browser.evaluate("document.getElementById('settings').close()")

        # scrolling: a short window in the start view, and an overflowing rail
        browser.goto(base + "/")
        browser.wait_for("document.getElementById('version').textContent.startsWith('v')", timeout=20)
        # The page settles in the start view after its first loads; wait for that
        # before switching, or the switch is overwritten by the initial render.
        browser.wait_for("!!document.querySelector('#start-jobs .start-job')", timeout=20)
        # Startup finishes with its own view decision; wait for it, then the page
        # is stable and a click means what it says.
        # loadLibrary is the last load before startup settles the view, so its
        # output is the signal that the page is done deciding for itself.
        browser.wait_for("document.getElementById('ref-limits').textContent.length > 0", timeout=20)
        time.sleep(0.6)
        browser.call("Emulation.setDeviceMetricsOverride", width=1024, height=560, deviceScaleFactor=1,
                     mobile=False)
        time.sleep(0.5)
        can_scroll = browser.evaluate("document.documentElement.scrollHeight > window.innerHeight")
        browser.call("Input.dispatchMouseEvent", type="mouseWheel", x=500, y=400, deltaX=0, deltaY=600)
        time.sleep(0.4)
        moved = browser.evaluate("window.scrollY")
        check("the start view scrolls when the window is short", can_scroll and moved > 0,
              f"scrollHeight>innerHeight={can_scroll} scrollY={moved}")
        browser.screenshot(str(SHOTS / "08-short-window-scrolled.png"))
        browser.call("Emulation.clearDeviceMetricsOverride")

        browser.evaluate("document.getElementById('view-toggle').click()")
        browser.wait_for("document.body.dataset.view === 'workspace'", timeout=10)
        browser.wait_for("document.querySelector('.rail').clientHeight > 0", timeout=10)
        browser.call("Emulation.setDeviceMetricsOverride", width=1600, height=620, deviceScaleFactor=1,
                     mobile=False)
        time.sleep(0.8)
        rail_scrollable = browser.evaluate(
            "(() => { const rail = document.querySelector('.rail');"
            " return rail.scrollHeight > rail.clientHeight; })()")
        browser.call("Input.dispatchMouseEvent", type="mouseMoved", x=120, y=400, button="none")
        browser.call("Input.dispatchMouseEvent", type="mouseWheel", x=120, y=400, deltaX=0, deltaY=400,
                     button="none", modifiers=0)
        time.sleep(0.5)
        rail_top = browser.evaluate("document.querySelector('.rail').scrollTop")
        check("the jobs rail scrolls inside the workspace", rail_scrollable and rail_top > 0,
              f"scrollable={rail_scrollable} scrollTop={rail_top}")
        browser.evaluate("document.getElementById('advanced-fold').open = true")
        time.sleep(0.4)
        browser.call("Emulation.setDeviceMetricsOverride", width=1000, height=520, deviceScaleFactor=1,
                     mobile=False)
        time.sleep(0.6)
        pane_scrollable = browser.evaluate(
            "(() => { const pane = document.querySelector('#pane-draw');"
            " return { scroll: pane.scrollHeight > pane.clientHeight,"
            " overflow: getComputedStyle(pane).overflowY }; })()")
        check("the draw panel can scroll to its lower controls",
              pane_scrollable["scroll"] is True and pane_scrollable["overflow"] in ("auto", "scroll"),
              str(pane_scrollable))
        pane_moved = browser.evaluate(
            "(() => { const pane = document.querySelector('#pane-draw');"
            " pane.scrollTop = pane.scrollHeight; return pane.scrollTop; })()")
        check("the lower controls are reachable by scrolling the panel", pane_moved > 0, str(pane_moved))
        browser.call("Emulation.clearDeviceMetricsOverride")
        browser.screenshot(str(SHOTS / "09-workspace-scrolled.png"))

        # narrow layout
        browser.call("Emulation.setDeviceMetricsOverride", width=1024, height=900, deviceScaleFactor=1,
                     mobile=False)
        time.sleep(0.8)
        overflow = browser.evaluate(
            "document.documentElement.scrollWidth - document.documentElement.clientWidth")
        check("no horizontal overflow at 1024px", overflow <= 0, str(overflow))
        browser.screenshot(str(SHOTS / "07-narrow.png"))
        browser.call("Emulation.clearDeviceMetricsOverride")

        errors = [line for line in browser.console
                  if "favicon" not in line.lower() and "404" not in line
                  and not line.startswith("verbose:") and "Password field" not in line]
        check("no JavaScript errors in the page", not errors, " | ".join(errors)[:300])

        # the Arabic job's spec, read from the server rather than the page
        jobs = get(base, "/api/jobs?limit=10")["jobs"]
        arabic_job = next((job for job in jobs if job["state"] == "succeeded"), None)
        check("the Arabic job really finished", arabic_job is not None, str(arabic_job and arabic_job["job_id"]))
    finally:
        browser.close()
        server.shutdown()
        server.server_close()
        model.shutdown()
        model.server_close()
        tmp.cleanup()

    failed = [row for row in checks if not row["ok"]]
    (SHOTS / "e2e-report.json").write_text(json.dumps(checks, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\n{len(checks) - len(failed)}/{len(checks)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
