"""Browser regression: exact drawing, unsupported item, and stalled model cancellation."""
import json
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from scripts.cdp import Browser
from scripts.e2e_dashboard import get
from cadai.api.server import create_server
from cadai.config import load_config

seen = threading.Event()
release = threading.Event()


class StalledModel(BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers['Content-Length']))
        seen.set()
        release.wait(30)


def run(out):
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        model = ThreadingHTTPServer(('127.0.0.1', 0), StalledModel)
        config = load_config(None, overrides={
            'paths': {'jobs': str(root / 'jobs'), 'logs': str(root / 'logs'), 'storage': 'memory://',
                      'web': str(ROOT / 'apps' / 'web-platform'), 'seed': ''},
            'network': {'local_model': {'host': '127.0.0.1', 'port': model.server_port}},
            'planner': {'timeout': 0}})
        server = create_server(config, port=0)
        for listener in (server, model):
            threading.Thread(target=listener.serve_forever, daemon=True).start()
        base = f'http://127.0.0.1:{server.server_port}'
        browser = Browser(width=1680, height=960)
        try:
            browser.goto(base + '/')
            browser.wait_for("document.getElementById('ref-limits').textContent.length > 0", timeout=20)
            def submit(prompt):
                browser.evaluate("document.getElementById('new-task').click(); document.getElementById('planner').value='ollama';"
                                 "document.getElementById('model').value='qwen-test:7b'; document.getElementById('backend').value='svg';"
                                 "document.getElementById('prompt').value=" + json.dumps(prompt) + ";document.getElementById('submit').click()")

            prompt = (ROOT / 'tests' / 'fixtures' / 'substation-numbered-ar.txt').read_text().strip()
            start = time.monotonic()
            submit(prompt)
            browser.wait_for("document.querySelector('#canvas-inner svg') && document.getElementById('st-coverage').textContent.includes('29/29')", timeout=5, interval=0.02)
            elapsed = time.monotonic() - start
            jobs = get(base, '/api/jobs')['jobs']
            job = get(base, '/api/jobs/' + jobs[0]['job_id'])
            assert job['state'] == 'succeeded' and job['spec_summary']['op_count'] == 68 and not seen.is_set()
            assert get(base, '/api/jobs/' + job['job_id'] + '/export/formats')['page']['width_mm'] == 841
            browser.screenshot(str(out / '17-substation.png'))
            print(f'Exact input: {elapsed:.3f}s click to visible SVG, 29/29, 68 operations, zero model requests')

            start = time.monotonic()
            submit('1) مستطيل 20x30 في (0,0) وقوس عند (2,4)')
            browser.wait_for("document.getElementById('status').textContent.includes('No model was called')", timeout=5, interval=0.02)
            assert '#1' in browser.evaluate("document.getElementById('status').textContent") and not seen.is_set()
            browser.screenshot(str(out / '18-parse-error.png'))
            print(f'Unsupported item named in {time.monotonic()-start:.3f}s; zero model requests')

            submit('Please draw a single rectangle 100 by 60 millimetres.')
            assert seen.wait(3), 'expected only this unnumbered prompt to reach the local stub'
            browser.wait_for("!document.getElementById('cancel-job').hidden && document.getElementById('st-stage').textContent.includes('in stage')", timeout=5)
            browser.screenshot(str(out / '19-wait-and-cancel.png'))
            start = time.monotonic()
            browser.evaluate("document.getElementById('cancel-job').click()")
            browser.wait_for("document.getElementById('st-state').textContent.includes('cancelled')", timeout=5, interval=0.02)
            elapsed = time.monotonic() - start
            job_id = browser.evaluate("document.getElementById('st-job').textContent")
            job = get(base, '/api/jobs/' + job_id)
            assert not release.is_set() and job['artifact'] is None and job['state'] == 'cancelled'
            assert get(base, '/api/health')['pool']['running'] == 0
            browser.wait_for("document.getElementById('status').textContent.includes('cancelled')", timeout=3)
            browser.screenshot(str(out / '20-cancelled.png'))
            print(f'Cancel: {elapsed:.3f}s click to cancelled; slot free before stub replied, no artifact')
        finally:
            release.set()
            browser.close()
            for listener in (server, model):
                listener.shutdown()
                listener.server_close()


if __name__ == '__main__':
    run(Path(sys.argv[1] if len(sys.argv) > 1 else 'numbered-drawing-evidence'))
