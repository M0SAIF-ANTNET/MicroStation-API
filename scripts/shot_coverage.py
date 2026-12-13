"""Screenshot the job card that says an item was not drawn.

The point of the audit is what the engineer sees: a run that leaves a requested
item off the sheet must not say "succeeded". This starts the dashboard against a
local server, runs the twelve-item pump station request with the plan the model
returned (two items dropped, one drawn wrong), and captures the card and the
status bar after the repair round.
"""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from cadai.api.server import create_server  # noqa: E402
from cadai.config import load_config  # noqa: E402
from cadai.specification import Spec  # noqa: E402
from scripts.cdp import Browser  # noqa: E402

SHOTS = Path("/downloads/shots")
FIXTURE = REPO / "tests" / "fixtures" / "pump_station_model_spec.json"
PROMPT = (REPO / "scripts" / "pump_prompt.txt").read_text(encoding="utf-8")


def main() -> int:
    SHOTS.mkdir(parents=True, exist_ok=True)
    spec = json.loads(FIXTURE.read_text(encoding="utf-8"))
    root = Path(tempfile.mkdtemp())
    config = load_config(None, overrides={
        "paths": {"jobs": str(root / "jobs"), "logs": str(root / "logs"), "storage": "memory://",
                  "web": str(REPO / "apps" / "web-platform"), "seed": ""}})
    server = create_server(config, port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    # No spec and no model: the twelve items are drawn by the requirement
    # executor, which is what the engineer runs.
    body = {"prompt": PROMPT, "units": "mm", "sheet": {"width": 600, "height": 400},
            "backend": "svg", "title": "pump station p-06"}
    request = urllib.request.Request(base + "/api/jobs", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json", "X-Cadai-Csrf": "1"},
                                     method="POST")
    try:
        job = json.loads(urllib.request.urlopen(request, timeout=90).read())
    except urllib.error.HTTPError as exc:  # a partial run answers 200; a failure still returns the job
        job = json.loads(exc.read())
    print(f"job {job['job_id']} state {job['state']} coverage {json.dumps(job.get('coverage', {}).get('counts'))}")
    browser = Browser(width=1500, height=900)
    try:
        browser.goto(base + "/")
        browser.wait_for("document.querySelector('[data-job]') !== null", timeout=30)
        browser.wait_for("document.querySelector('#start-jobs [data-job]') !== null", timeout=30)
        for attempt in range(3):
            browser.evaluate(f"document.querySelector('#start-jobs [data-job=\"{job['job_id']}\"]').click()")
            try:
                browser.wait_for("document.getElementById('st-coverage').textContent.length > 0", timeout=8)
                break
            except Exception:
                if attempt == 2:
                    raise
        browser.wait_for("document.querySelector('#jobs [data-job]') !== null", timeout=30)
        browser.evaluate("const b=[...document.querySelectorAll('button')].find(x=>x.textContent.trim()==='Workspace'); if(b) b.click();")
        browser.wait_for("document.getElementById('pane-draw') && !document.getElementById('pane-draw').hidden", timeout=20)
        print("status bar:", browser.evaluate("document.getElementById('st-coverage').textContent"))
        print("card:", browser.evaluate(
            f"document.querySelector('[data-job=\"{job['job_id']}\"] .s').innerText.replace(/\\n/g, ' | ')"))
        browser.screenshot(str(SHOTS / "11-partial-items.png"))
    finally:
        browser.close()
        server.shutdown()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
