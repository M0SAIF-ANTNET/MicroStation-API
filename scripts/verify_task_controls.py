"""Exercise task controls against the local server in Chrome."""
import json, sys, tempfile, threading, time, urllib.request
from pathlib import Path
sys.path.insert(0, '.')
from cadai.api.server import create_server
from cadai.config import load_config
from scripts.cdp import Browser

evidence = Path(sys.argv[1] if len(sys.argv) > 1 else "task-control-evidence")
evidence.mkdir(parents=True, exist_ok=True)
root = Path(tempfile.mkdtemp())
(root / "pump-room").mkdir()
(root / "pump-room" / "p-06.md").write_text("pump station", encoding="utf-8")
config = load_config(None, overrides={"paths": {"jobs": str(root / "jobs"), "logs": str(root / "logs"),
                                                "storage": "memory://", "web": "apps/web-platform", "seed": ""},
                                      "intake": {"roots": [{"label": "site", "path": str(root)}]}})
server = create_server(config, port=0)
threading.Thread(target=server.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{server.server_address[1]}"
prompt = open("scripts/pump_prompt.txt", encoding="utf-8").read()
body = {"prompt": prompt, "units": "mm", "sheet": {"width": 600, "height": 400}, "backend": "svg",
        "title": "pump station p-06"}
def call(path, body=None):
    request = urllib.request.Request(base + path, data=None if body is None else json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json", "X-Cadai-Csrf": "1"})
    with urllib.request.urlopen(request, timeout=30) as reply:
        return json.load(reply)

job = call("/api/jobs", body)
(root / "pump-room" / "p-06.md").write_text("rectangle 90x55 at (0,0)\n", encoding="utf-8")
intake = call("/api/project/intake", {"path": str(root / "pump-room")})
original = call("/api/project/run", {"intake": intake["intake"], "backend": "svg"})
project_id = original["job_id"]
snapshot = call(f"/api/jobs/{project_id}/request")["intake"]
assert Path(snapshot) == root / "jobs" / project_id / "brief.json"
(root / "pump-room" / "p-06.md").unlink()
revision = call("/api/project/run", {"intake": snapshot, "base_job_id": project_id, "backend": "svg"})
assert revision["edits"] == project_id and revision["state"] == "planned"
assert any(row["job_id"] == project_id and row["subtasks"] for row in call("/api/jobs")["jobs"])
assert job["state"] == "partial"
assert len(job["subtasks"]) == 18
assert [row["route"] for row in job["subtasks"]].count("not run") == 1
print("job", job["job_id"], job["state"], "subtasks", len(job.get("subtasks") or []), job.get("subtask_routes"))
browser = Browser(width=1500, height=900)
try:
    browser.goto(base + "/")
    browser.wait_for("document.querySelector('#start-jobs [data-job]') !== null", timeout=30)
    browser.evaluate(f"document.querySelector('#start-jobs [data-job=\"{job['job_id']}\"]').click()")
    browser.wait_for("document.querySelector('#jobs [data-job]') !== null", timeout=20)
    browser.wait_for("document.getElementById('ref-limits').textContent.length > 0", timeout=20)
    browser.evaluate("const b=[...document.querySelectorAll('button')].find(x=>x.textContent.trim()==='Workspace'); if(b) b.click();")
    browser.wait_for("document.getElementById('pane-draw') && !document.getElementById('pane-draw').hidden", timeout=20)
    browser.evaluate("document.querySelector('#jobs .item.on details.subtasks summary').click()")
    time.sleep(1.6)  # cross a refresh tick; the expanded list must stay open
    assert browser.evaluate("document.querySelector('#jobs .item.on details.subtasks').open")
    assert browser.evaluate("document.querySelectorAll('#jobs .item.on .subtask').length") == 18
    assert browser.evaluate("document.querySelectorAll('#new-task').length") == 1
    browser.screenshot(str(evidence / "14-subtasks.png"))
    browser.evaluate(f"document.querySelector('#jobs [data-edit=\"{job['job_id']}\"]').click()")
    browser.wait_for("document.getElementById('submit').textContent === 'Run revision'", timeout=20)
    assert browser.evaluate("document.getElementById('prompt').value") == prompt
    browser.screenshot(str(evidence / "15-edit-mode.png"))
    browser.evaluate("document.getElementById('prompt').value = 'rectangle 180x100 at (0,0)'; document.getElementById('submit').click()")
    browser.wait_for(f"document.querySelector('#jobs').textContent.includes('Revision of {job['job_id']}')", timeout=20)
    assert (root / "jobs" / job["job_id"] / "status.json").exists()
    browser.evaluate("document.getElementById('new-task').click()")
    assert browser.evaluate("document.body.dataset.view === 'start' && !document.getElementById('prompt').value && !document.getElementById('task-mode').textContent")
    browser.screenshot(str(evidence / "16-new-task.png"))
    print("PASS: split rows persist across refresh; Edit prefills and submits a linked revision; one New task clears edit mode")
finally:
    browser.close(); server.shutdown(); server.server_close()
