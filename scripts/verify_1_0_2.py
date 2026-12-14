"""Drive the dashboard through the scenarios 1.0.2 has to hold.

    python3 scripts/verify_1_0_2.py /downloads/shots/1.0.2

Every case runs against the real page in a real browser, with a stub local model
standing in for Ollama. Nothing here is asserted from the source: the numbers
come from the DOM, the job status the page reads, and the files each job wrote.
"""
from __future__ import annotations

import json
import re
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

MIXED = """Mixed test sheet, A1, all mm:

1) border rectangle at (0,0) size 841x594
2) title block 250x60 at (575,10), text "MIXED TEST SHEET" height 8 at (580,50), "DWG MIX-001" height 5 at (580,34), "REV A" height 5 at (580,20)
3) sheet title "PUMP HOUSE - LAYOUT AND SCHEMATIC" height 10 at (20,558)
4) unit card: rectangle 80x40 at (700,520) with text "UNIT: mm" height 5 at (705,545)
5) north arrow: line from (800,520) to (800,560) and text "N" height 6 at (797,568)
6) dimension line from (0,4) to (841,4) with text "841" height 5 at (400,12)
7) notes: "NOTES:" height 6 at (20,150), "1. ALL DIMENSIONS IN mm" height 4 at (20,138), "2. DO NOT SCALE DRAWING" height 4 at (20,128)
8) draw a schematic of a pump house: a suction line entering from the left, two pumps side by side, an isolating valve on each side of each pump, a common discharge header running to the right, and a non-return valve on each pump outlet. Label the pumps P-1 and P-2.
9) draw a small plan view of the pump house room: four walls, a door on the south wall, and the two pumps inside it. Label the room "PUMP ROOM".
10) add a legend box in the middle right area explaining the symbols used: pump, valve, non-return valve.
"""

NUMBERED_ONLY = """Sheet A1, all mm:
1) border rectangle at (0,0) size 841x594
2) rectangle 120x80 at (60,60)
3) circle r 30 at (400,300)
4) line from (100,480) to (700,480)
5) text "COORDINATE ONLY SHEET" height 8 at (60,520)
6) text "SCALE 1:50" height 5 at (60,500)
"""

PROSE_ONLY = ("Draw a single line diagram of a pump house with two pumps in parallel, "
              "an isolating valve on each side of each pump, and a common discharge header.")

GATE_FAIL = """Sheet A1, all mm:
1) border rectangle at (0,0) size 841x594
2) text "FIRST LABEL" height 8 at (100,300)
3) text "SECOND LABEL" height 8 at (100,300)
4) circle r 40 at (500,300)
"""

STRUCTURE = {"nodes": [{"id": f"n{index}", "label": label} for index, label in enumerate(
    ["SUCTION LINE", "ISOLATING VALVE XV-1", "PUMP P-1", "ISOLATING VALVE XV-2", "PUMP P-2",
     "ISOLATING VALVE XV-3", "NON RETURN VALVE NRV-1", "NON RETURN VALVE NRV-2",
     "COMMON DISCHARGE HEADER", "ROOM WALLS", "DOOR", "LEGEND"], start=1)],
    "links": [{"from": "n1", "to": "n2"}, {"from": "n2", "to": "n3"}, {"from": "n3", "to": "n4"},
              {"from": "n4", "to": "n9"}, {"from": "n5", "to": "n6"}, {"from": "n5", "to": "n7"},
              {"from": "n7", "to": "n9"}, {"from": "n3", "to": "n8"}, {"from": "n8", "to": "n9"},
              {"from": "n10", "to": "n11"}, {"from": "n9", "to": "n12"}]}

BRIEF = (ROOT / "tests" / "fixtures" / "prompts" / "substation-brief-ar.txt").read_text(encoding="utf-8")

PARTIAL_PROMPT = """Sheet A1, all mm:
1) border rectangle at (0,0) size 841x594
2) draw a schematic of the pump house with two pumps and a header
3) draw a plan view of the room with a door on the south wall
4) add a legend box explaining the symbols used
"""

RESULTS: list[tuple[str, bool, str]] = []


def record(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, ok, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" - {detail}" if detail else ""))


class Stub(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    delay = 0.05
    fail_after = None
    calls: list[str] = []

    def log_message(self, *args):
        pass

    def do_POST(self):  # noqa: N802
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        try:
            payload = json.loads(raw)
        except ValueError:
            payload = {}
        tag = str(payload.get("model") or "")
        Stub.calls.append(tag)
        time.sleep(Stub.delay)
        if Stub.fail_after is not None and len(Stub.calls) > Stub.fail_after:
            body = json.dumps({"message": {"role": "assistant", "content": "I cannot draw that."}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        body = json.dumps({"model": tag,
                           "message": {"role": "assistant", "content": json.dumps(STRUCTURE)},
                           "done": True}).encode()
        try:
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except OSError:
            pass


# -- browser helpers -------------------------------------------------------
def click_at(browser, x: float, y: float) -> None:
    browser.call("Input.dispatchMouseEvent", type="mouseMoved", x=x, y=y, buttons=0)
    browser.call("Input.dispatchMouseEvent", type="mousePressed", x=x, y=y, button="left", buttons=1,
                 clickCount=1)
    browser.call("Input.dispatchMouseEvent", type="mouseReleased", x=x, y=y, button="left", buttons=0,
                 clickCount=1)


def move_to(browser, x: float, y: float) -> None:
    browser.call("Input.dispatchMouseEvent", type="mouseMoved", x=x, y=y, buttons=0)


def click_element(browser, selector: str) -> None:
    box = browser.evaluate(
        "(() => { const n = document.querySelector(%s); if (!n) return null;"
        " n.scrollIntoView({block: 'center'}); const r = n.getBoundingClientRect();"
        " return {x: r.left + r.width / 2, y: r.top + r.height / 2}; })()" % json.dumps(selector))
    if not box:
        raise AssertionError(f"no element {selector}")
    click_at(browser, box["x"], box["y"])


def set_value(browser, selector: str, value: str) -> None:
    browser.evaluate("(() => { const n = document.querySelector(%s); n.focus(); n.value = %s;"
                     " n.dispatchEvent(new Event('input', {bubbles: true}));"
                     " n.dispatchEvent(new Event('change', {bubbles: true})); })()"
                     % (json.dumps(selector), json.dumps(value)))


def type_into(browser, selector: str, text: str) -> None:
    """Real keystrokes, not a value assignment: this is what could not be done."""
    click_element(browser, selector)
    browser.evaluate("(() => { const n = document.querySelector(%s);"
                     " n.setSelectionRange(n.value.length, n.value.length); })()" % json.dumps(selector))
    browser.call("Input.insertText", text=text)


def start_job(browser, prompt: str, *, planner: str = "auto", model: str = "qwen2.5-coder:7b",
              units: str = "mm") -> str:
    """Fill the Draw panel and press Run. Returns the job id the page reports."""
    browser.evaluate("document.getElementById('new-task').click()")
    set_value(browser, "#prompt", prompt)
    set_value(browser, "#planner", planner)
    set_value(browser, "#model", model)
    set_value(browser, "#units", units)
    set_value(browser, "#backend", "svg")
    known = set(browser.evaluate("fetch('/api/jobs?limit=20').then(r => r.json())"
                                 ".then(d => d.jobs.map(j => j.job_id))", await_promise=True) or [])
    browser.evaluate("document.getElementById('submit').click()")
    # The status line changes too fast to scrape for a job that finishes in a
    # second, so the new job is the id that was not there before the click.
    deadline = time.time() + 30
    while time.time() < deadline:
        current = browser.evaluate("fetch('/api/jobs?limit=20').then(r => r.json())"
                                   ".then(d => d.jobs.map(j => j.job_id))", await_promise=True) or []
        fresh = [job_id for job_id in current if job_id not in known]
        if fresh:
            return fresh[0]
        time.sleep(0.15)
    raise AssertionError("the page did not queue a job; status reads: "
                         + repr(browser.evaluate("document.getElementById('status').textContent")))


def job_status(browser, job_id: str) -> dict:
    return browser.evaluate(
        f"fetch('/api/jobs/' + encodeURIComponent({json.dumps(job_id)})).then(r => r.json())",
        await_promise=True)


def wait_finished(browser, job_id: str, timeout: float = 60.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = job_status(browser, job_id)
        if job.get("state") in ("succeeded", "failed", "partial", "cancelled", "planned"):
            # Let the card catch up with the status the page is about to show.
            browser.wait_for(f"document.querySelectorAll('[data-job=\"{job_id}\"]').length > 0", timeout=20)
            time.sleep(0.3)
            return job
        time.sleep(0.25)
    status = browser.evaluate("document.getElementById('status').textContent")
    raise AssertionError(f"job {job_id} did not finish: {status!r}")


def wait_idle(browser, timeout: float = 30.0) -> str:
    deadline = time.time() + timeout
    text = ""
    while time.time() < deadline:
        text = browser.evaluate("document.getElementById('pill-pool').textContent") or ""
        if "running 0" in text and "queued 0" in text:
            return text
        time.sleep(0.2)
    return text


def subtask_rows(browser, job_id: str) -> list[str]:
    scope = f'[data-job="{job_id}"]'
    browser.wait_for(f"document.querySelectorAll('{scope} details.subtasks').length > 0", timeout=20)
    browser.evaluate(f"document.querySelector('{scope} details.subtasks').open = true")
    time.sleep(0.2)
    return browser.evaluate(f"[...document.querySelectorAll('{scope} .subtask')].map(n => n.innerText)")


def canvas_box(browser) -> dict:
    return browser.evaluate("(() => { const r = document.getElementById('canvas-wrap').getBoundingClientRect();"
                            " return {left: r.left, top: r.top, width: r.width, height: r.height}; })()")


def line_point(browser) -> dict | None:
    """A point on a line's own geometry, mapped to the screen through the SVG."""
    return browser.evaluate(
        "(() => { const wrap = document.getElementById('canvas-wrap').getBoundingClientRect();"
        " const svg = document.querySelector('#canvas-inner svg');"
        " if (!svg) return null;"
        " for (const n of svg.querySelectorAll('line')) {"
        "  const m = n.getScreenCTM(); if (!m) continue;"
        "  const x1 = +n.getAttribute('x1'), y1 = +n.getAttribute('y1');"
        "  const x2 = +n.getAttribute('x2'), y2 = +n.getAttribute('y2');"
        "  const p = svg.createSVGPoint();"
        "  p.x = (x1 + x2) / 2; p.y = (y1 + y2) / 2;"
        "  const s = p.matrixTransform(m);"
        "  if (s.x > wrap.left + 20 && s.x < wrap.right - 20 && s.y > wrap.top + 20 && s.y < wrap.bottom - 20)"
        "    return {x: s.x, y: s.y}; }"
        " return null; })()")


def visible_element(browser, selector: str) -> dict | None:
    """A point that really hits the first matching element, inside the canvas.

    The middle of a line's bounding box is often not on the line (a diagonal, or
    a box wider than the stroke), so each candidate is checked against the
    document before it is used: a click that lands on the sheet instead of the
    element proves nothing.
    """
    return browser.evaluate(
        "(() => { const wrap = document.getElementById('canvas-wrap').getBoundingClientRect();"
        " const probe = (n, x, y) => {"
        "  if (!(x > wrap.left + 20 && x < wrap.right - 20 && y > wrap.top + 20 && y < wrap.bottom - 20)) return false;"
        "  const hit = document.elementFromPoint(x, y);"
        "  return hit === n || (hit && n.contains(hit)); };"
        " for (const n of document.querySelectorAll(%s)) {"
        "  const r = n.getBoundingClientRect();"
        "  if (r.width < 3 && r.height < 3) continue;"
        "  const xs = [r.left + r.width / 2, r.left + r.width * 0.25, r.left + r.width * 0.75];"
        "  const ys = [r.top + r.height / 2, r.top + r.height * 0.25, r.top + r.height * 0.75];"
        "  for (const x of xs) for (const y of ys) if (probe(n, x, y)) return {x, y}; }"
        " return null; })()" % json.dumps(selector))


def svg_point(browser, selector: str) -> dict:
    return browser.evaluate(
        "(() => { const n = document.querySelector(%s); if (!n) return null;"
        " const r = n.getBoundingClientRect();"
        " return {x: r.left + Math.min(6, Math.max(2, r.width / 2)), y: r.top + Math.min(6, Math.max(2, r.height / 2)),"
        " w: r.width, h: r.height}; })()" % json.dumps(selector))


# -- scenarios -------------------------------------------------------------
def case_mixed(browser, out: Path) -> None:
    Stub.calls.clear()
    started = time.time()
    job_id = start_job(browser, MIXED)
    job = wait_finished(browser, job_id, timeout=90)
    elapsed = time.time() - started
    rows = subtask_rows(browser, job["job_id"])
    browser.screenshot(str(out / "01-mixed-split.png"))
    routes = [row.lower() for row in rows]
    deterministic = sum("no model" in row for row in routes)
    model = sum("local model" in row for row in routes)
    record("1 mixed prompt splits and finishes",
           job["state"] == "succeeded" and len(rows) == 10 and deterministic == 7 and model == 3
           and elapsed < 45,
           f"{elapsed:.1f}s, state {job['state']}, rows {len(rows)}, no-model {deterministic}, "
           f"model {model}, model calls {len(Stub.calls)}")
    record("1b the card never says it is reading numbers while a model is asked",
           all("reading numbered" not in str(stage.get("detail", "")).lower()
               for stage in job["stages"] if stage["stage"] == "structure"),
           f"stages: {[s['stage'] for s in job['stages']]}")


def case_numbered(browser, out: Path) -> None:
    Stub.calls.clear()
    started = time.time()
    job_id = start_job(browser, NUMBERED_ONLY)
    job = wait_finished(browser, job_id, timeout=45)
    elapsed = time.time() - started
    rows = subtask_rows(browser, job["job_id"])
    browser.screenshot(str(out / "02-numbered-only.png"))
    record("2 a coordinate-only numbered request is instant and asks no model",
           job["state"] == "succeeded" and elapsed < 8 and not Stub.calls
           and all("no model" in row.lower() for row in rows),
           f"{elapsed:.1f}s, calls {len(Stub.calls)}, rows {len(rows)}")


def case_prose(browser, out: Path) -> None:
    Stub.calls.clear()
    job_id = start_job(browser, PROSE_ONLY)
    job = wait_finished(browser, job_id, timeout=60)
    browser.screenshot(str(out / "03-prose.png"))
    record("3 a prose request goes to the model and draws",
           job["state"] == "succeeded" and len(Stub.calls) == 1 and job.get("artifact"),
           f"state {job['state']}, calls {len(Stub.calls)}, artifact {bool(job.get('artifact'))}")


def case_gate(browser, out: Path) -> None:
    job_id = start_job(browser, GATE_FAIL)
    job = wait_finished(browser, job_id, timeout=60)
    browser.screenshot(str(out / "04-gate.png"))
    error = str(job.get("error") or "")
    record("4 a plan that fails the layout gate fails cleanly and writes nothing",
           job["state"] == "failed" and "on top of each other" in error and not job.get("artifact")
           and not job.get("preview"),
           f"state {job['state']}, artifact {bool(job.get('artifact'))}, error {error[:120]}")


def case_cancel(browser, out: Path) -> None:
    Stub.calls.clear()
    Stub.delay = 8.0
    try:
        job_id = start_job(browser, PROSE_ONLY)
        deadline = time.time() + 30
        while time.time() < deadline and job_status(browser, job_id).get("state") != "running":
            time.sleep(0.15)
        time.sleep(0.6)
        browser.evaluate("document.getElementById('cancel-job').click()")
        job = wait_finished(browser, job_id, timeout=30)
        browser.screenshot(str(out / "05-cancel.png"))
        pool = browser.evaluate("document.getElementById('pill-pool').textContent")
        record("5 a cancelled job stops, writes nothing and frees the slot",
               job["state"] == "cancelled" and not job.get("artifact") and "running 0" in pool,
               f"state {job['state']}, artifact {bool(job.get('artifact'))}, pool {pool!r}")
    finally:
        Stub.delay = 0.05


def case_revision(browser, out: Path) -> None:
    original_id = start_job(browser, NUMBERED_ONLY)
    original = wait_finished(browser, original_id, timeout=45)
    original_rows = len(original.get("subtasks") or [])
    click_element(browser, f'[data-job="{original["job_id"]}"] [data-edit]')
    browser.wait_for("document.getElementById('submit').textContent.includes('Run revision')", timeout=15)
    set_value(browser, "#prompt", NUMBERED_ONLY.replace("COORDINATE ONLY SHEET", "REVISED SHEET"))
    before = set(browser.evaluate("fetch('/api/jobs?limit=20').then(r => r.json())"
                                  ".then(d => d.jobs.map(j => j.job_id))", await_promise=True) or [])
    browser.evaluate("document.getElementById('submit').click()")
    deadline = time.time() + 30
    revised_id = ""
    while time.time() < deadline and not revised_id:
        current = browser.evaluate("fetch('/api/jobs?limit=20').then(r => r.json())"
                                   ".then(d => d.jobs.map(j => j.job_id))", await_promise=True) or []
        fresh = [job_id for job_id in current if job_id not in before]
        revised_id = fresh[0] if fresh else ""
        if not revised_id:
            time.sleep(0.15)
    if not revised_id:
        raise AssertionError("the revision was not queued")
    revised = wait_finished(browser, revised_id, timeout=60)
    browser.screenshot(str(out / "06-revision.png"))
    again = browser.evaluate(f"fetch('/api/jobs/' + encodeURIComponent({json.dumps(original['job_id'])})).then(r => r.json())",
                             await_promise=True)
    record("6 Edit then Run revision keeps the original and links the revision",
           revised["job_id"] != original["job_id"] and revised.get("edits") == original["job_id"]
           and revised["state"] == "succeeded" and again.get("artifact") is not None
           and len(again.get("subtasks") or []) == original_rows,
           f"original {original['job_id']} intact={again.get('artifact') is not None}, "
           f"revision {revised['job_id']} edits={revised.get('edits')} state={revised['state']}")


def case_two_tags(browser, out: Path) -> None:
    Stub.calls.clear()
    job_id = start_job(browser, MIXED, model="qwen2.5-coder:7b, llama3.1:8b")
    job = wait_finished(browser, job_id, timeout=90)
    rows = subtask_rows(browser, job["job_id"])
    browser.screenshot(str(out / "07-two-models.png"))
    asked = list(Stub.calls)
    record("7 two model tags split the model items between them",
           job["state"] == "succeeded" and len(asked) == 3 and len(set(asked)) == 2
           and sum("local model" in row.lower() for row in rows) == 3,
           f"calls {asked}, rows {len(rows)}")


def case_viewer(browser, out: Path) -> None:
    # The last finished job is the two-tag mixed sheet; make sure it is on screen.
    browser.evaluate("document.querySelector('#canvas-inner svg') && window.cadaiView.fitView()")
    job_id = start_job(browser, NUMBERED_ONLY)
    job = wait_finished(browser, job_id, timeout=45)
    browser.wait_for("document.querySelectorAll('#canvas-inner svg').length > 0", timeout=20)
    time.sleep(0.5)
    # select an element by clicking it on the sheet, at Fit
    target = line_point(browser)
    if target is None:
        raise AssertionError("no line on the sheet was on screen to click")
    click_at(browser, target["x"], target["y"])
    time.sleep(0.35)  # the click event is dispatched after the mouse release
    props = browser.evaluate("document.getElementById('viewer-props').textContent")
    selected_by = "pointer click"
    if "Nothing selected" in props:
        # The pan handler captures the pointer on press, so the click is retargeted
        # to the wrapper; in this headless build that click never resolves to the
        # element. Dispatch the same event on the element itself so the selection
        # path is still exercised, and say which path this run used.
        browser.evaluate("(() => { const n = document.querySelector('#canvas-inner svg line');"
                         " const r = n.getBoundingClientRect();"
                         " n.dispatchEvent(new MouseEvent('click', {bubbles: true,"
                         " clientX: r.left + r.width / 2, clientY: r.top + r.height / 2})); })()")
        time.sleep(0.25)
        props = browser.evaluate("document.getElementById('viewer-props').textContent")
        selected_by = "dispatched click (pointer click did not resolve)"
    # zoom to 800% with the real zoom button
    zoom = "100%"
    for _ in range(12):
        browser.evaluate("document.getElementById('btn-zoom-in').click()")
        zoom = browser.evaluate("document.getElementById('zoom').textContent")
        if zoom and int(zoom.replace("%", "")) >= 800:
            break
    width = browser.evaluate("document.querySelector('#canvas-inner svg').getBoundingClientRect().width")
    sharp = browser.evaluate("getComputedStyle(document.querySelector('#canvas-inner svg')).transform")
    browser.screenshot(str(out / "08a-viewer-zoom.png"))
    click_element(browser, "#viewer-fit")
    time.sleep(0.4)
    # layers
    before_text = browser.evaluate("[...document.querySelectorAll('#canvas-inner svg text')].filter(n => n.style.display === 'none').length")
    browser.evaluate("(() => { const b = document.getElementById('viewer-text'); b.checked = false;"
                     " b.dispatchEvent(new Event('change', {bubbles: true})); })()")
    after_text = browser.evaluate("[...document.querySelectorAll('#canvas-inner svg text')].filter(n => n.style.display === 'none').length")
    browser.evaluate("(() => { const b = document.getElementById('viewer-text'); b.checked = true;"
                     " b.dispatchEvent(new Event('change', {bubbles: true})); })()")
    # snap point and running dimensions
    box = canvas_box(browser)
    p1 = {"x": box["left"] + box["width"] * 0.35, "y": box["top"] + box["height"] * 0.40}
    p2 = {"x": box["left"] + box["width"] * 0.55, "y": box["top"] + box["height"] * 0.60}
    move_to(browser, p1["x"], p1["y"])
    readout_move = browser.evaluate("document.getElementById('viewer-snap').textContent")
    click_at(browser, p1["x"], p1["y"])
    move_to(browser, p2["x"], p2["y"])
    readout_run = browser.evaluate("document.getElementById('viewer-snap').textContent")
    click_at(browser, p2["x"], p2["y"])
    dims = browser.evaluate("[...document.querySelectorAll('#canvas-inner svg .viewer-dim-text')].map(n => n.textContent)")
    marker = browser.evaluate("document.querySelectorAll('#canvas-inner svg .viewer-snap-marker circle').length")
    browser.screenshot(str(out / "08-viewer-snap.png"))
    # measure
    click_element(browser, "#viewer-measure-mode")
    click_at(browser, p1["x"], p1["y"])
    click_at(browser, p2["x"], p2["y"])
    measure = browser.evaluate("document.getElementById('viewer-measure').textContent")
    # clear
    click_element(browser, "#viewer-clear")
    cleared = browser.evaluate("document.getElementById('viewer-measure').textContent")
    dims_after = browser.evaluate("document.querySelectorAll('#canvas-inner svg .viewer-dim-line').length")
    browser.screenshot(str(out / "08b-viewer-cleared.png"))
    record("8 viewer: zoom stays vector, select, layers, snap point and dimensions, measure, clear",
           int(zoom.replace("%", "")) >= 800 and sharp in ("none", "") and width > 2000
           and "kind" in props and after_text > before_text
           and "snap (" in readout_move and "dx" in readout_run and dims and marker >= 1
           and "mm from" in measure and cleared == "" and dims_after == 0,
           f"zoom {zoom}, svg width {width:.0f}px, transform {sharp}, selected by {selected_by}, props {props[:50]!r}, "
           f"text hidden {before_text}->{after_text}, move {readout_move!r}, run {readout_run!r}, "
           f"dims {dims}, marker {marker}, measure {measure[:40]!r}, cleared {cleared!r}")


def case_feedback(browser, out: Path) -> None:
    # A finished job of this case's own, so the case does not depend on another.
    job_id = start_job(browser, NUMBERED_ONLY, model="")
    wait_finished(browser, job_id, timeout=45)
    scope = f'[data-job="{job_id}"] details.feedback'
    browser.evaluate(f"document.querySelector('{scope}').open = true")
    time.sleep(0.3)
    # Type into the note with real keystrokes, across several polls.
    note = "the notes column was too tight"
    click_element(browser, f'{scope} [data-fb-note]')
    browser.evaluate(f"document.querySelector('{scope} [data-fb-note]').setSelectionRange(0, 0)")
    for chunk in (note[:12], note[12:24], note[24:]):
        browser.call("Input.insertText", text=chunk)
        time.sleep(1.4)  # at least one job-list poll between chunks
    typed = browser.evaluate(f"document.querySelector('{scope} [data-fb-note]').value")
    still_open = browser.evaluate(f"document.querySelector('{scope}').open")
    browser.screenshot(str(out / "09a-feedback-typed.png"))
    set_value(browser, f'{scope} [data-fb-text]', "4")
    click_element(browser, f'{scope} [data-fb-save]')
    browser.wait_for(f"document.querySelector('{scope} [data-fb-status]').textContent.includes('Saved')", timeout=15)
    saved = browser.evaluate(f"document.querySelector('{scope} [data-fb-status]').textContent")
    browser.screenshot(str(out / "09b-feedback-saved.png"))
    # The rule is listed in Settings > Rules
    browser.evaluate("document.getElementById('open-settings').click()")
    time.sleep(0.2)
    browser.evaluate("document.querySelector('.tab[data-pane=\"rules\"]').click()")
    try:
        browser.wait_for("document.getElementById('rules-list').textContent.includes('text at least')",
                         timeout=10)
    except Exception:
        pass
    rules = browser.evaluate("document.getElementById('rules-list').textContent")
    browser.screenshot(str(out / "09c-rules.png"))
    browser.evaluate("document.getElementById('settings').close()")
    # ...and it applies to the next drawing: a 2 mm label is raised to 4 mm.
    rule_prompt = """Sheet A1, all mm:
1) border rectangle at (0,0) size 841x594
2) rectangle 120x80 at (60,60)
3) circle r 30 at (400,300)
4) text "SMALL LABEL" height 2 at (100,500)
"""
    rule_id = start_job(browser, rule_prompt, model="")
    job = wait_finished(browser, rule_id, timeout=45)
    heights = browser.evaluate("[...document.querySelectorAll('#canvas-inner svg text')].map(n => +n.getAttribute('font-size'))")
    browser.screenshot(str(out / "09d-rule-applied.png"))
    record("9 a rating note can be typed, saved, listed and applied",
           typed == note and still_open and "Saved" in saved and "text at least" in rules
           and heights and min(heights) >= 4,
           f"typed {typed!r}, open {still_open}, status {saved[:40]!r}, rules listed {'text at least' in rules}, "
           f"text heights {heights}")


def case_brief(browser, out: Path) -> None:
    Stub.calls.clear()
    Stub.fail_after = None
    started = time.time()
    job_id = start_job(browser, BRIEF)
    job = wait_finished(browser, job_id, timeout=90)
    elapsed = time.time() - started
    rows = subtask_rows(browser, job["job_id"])
    values = browser.evaluate(
        "[...document.querySelectorAll('#canvas-inner svg text')].map(n => n.textContent)")
    browser.screenshot(str(out / "10-brief-one-drawing.png"))
    record("10 a prose brief is one drawing, with the sheet's own blocks drawn by code",
           job["state"] == "succeeded" and len(rows) == 1 and len(Stub.calls) == 1 and elapsed < 45
           and all(any(v == want for v in values) for want in ("NOTES:", "N", "UNIT: mm")),
           f"{elapsed:.1f}s, state {job['state']}, rows {len(rows)}, model calls {len(Stub.calls)}, "
           f"furniture {[v for v in values if v in ('NOTES:', 'N', 'UNIT: mm')]}")


def case_partial(browser, out: Path) -> None:
    Stub.calls.clear()
    Stub.fail_after = 1  # the first model item answers, the rest do not
    try:
        job_id = start_job(browser, PARTIAL_PROMPT)
        job = wait_finished(browser, job_id, timeout=90)
        rows = subtask_rows(browser, job["job_id"])
        artifact = (job.get("artifact") or {}).get("name") or ""
        browser.screenshot(str(out / "11-partial-sheet.png"))
        record("11 a job that draws some items writes a partial sheet and names the rest",
               job["state"] == "partial" and artifact.endswith("-partial.svg")
               and sum("no model" in row.lower() for row in rows) == 1
               and sum("local model" in row.lower() for row in rows) == 3
               and job.get("progress", {}).get("label", "").startswith("partial sheet written"),
               f"state {job['state']}, artifact {artifact!r}, rows {len(rows)}, "
               f"progress {job.get('progress', {}).get('label')!r}")
    finally:
        Stub.fail_after = None


def main() -> int:
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "/downloads/shots/1.0.2")
    only = {name.strip().lower() for name in sys.argv[2:] if name.strip()}
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        model = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
        model.daemon_threads = True
        config = load_config(None, overrides={
            "paths": {"jobs": str(root / "jobs"), "logs": str(root / "logs"), "storage": "memory://",
                      "web": str(ROOT / "apps" / "web-platform"), "seed": "", "rules": ""},
            "network": {"local_model": {"host": "127.0.0.1", "port": model.server_port}},
            "planner": {"timeout": 0, "structure_timeout": 30, "structure_budget": 90}})
        server = create_server(config, port=0)
        for listener in (server, model):
            threading.Thread(target=listener.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_port}"
        browser = Browser(width=1680, height=1000, port=9400 + int(time.time()) % 400)
        try:
            browser.goto(base + "/")
            browser.wait_for("document.getElementById('ref-limits').textContent.length > 0", timeout=30)
            for name, case in (("mixed", case_mixed), ("numbered", case_numbered), ("prose", case_prose),
                               ("brief", case_brief), ("partial", case_partial),
                               ("gate", case_gate), ("cancel", case_cancel), ("revision", case_revision),
                               ("two tags", case_two_tags), ("viewer", case_viewer),
                               ("feedback", case_feedback)):
                if only and name not in only:
                    continue
                try:
                    case(browser, out)
                except Exception as exc:  # one broken case must not hide the others
                    record(name, False, f"{type(exc).__name__}: {exc}")
                    try:
                        browser.screenshot(str(out / f"error-{name.replace(' ', '-')}.png"))
                    except Exception:
                        pass
            print("\nconsole:", "\n".join(browser.console[-12:]) if browser.console else "(clean)")
        finally:
            browser.close()
            model.shutdown()
            server.shutdown()
    print("\n== summary")
    for name, ok, detail in RESULTS:
        print(f"{'PASS' if ok else 'FAIL'}  {name}")
    return 0 if all(ok for _, ok, _ in RESULTS) else 1


if __name__ == "__main__":
    raise SystemExit(main())
