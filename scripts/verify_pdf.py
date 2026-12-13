"""Print the drawing to a real PDF and prove the page is not blank.

Page geometry alone is not evidence: a page of the right size can be empty. This
script prints a job's print page with the browser's own PDF printer, renders page
one back to pixels, counts dark pixels, and saves both the PDF and the rendered
page so a human can look at them.

    python3 scripts/verify_pdf.py            # exits 1 if the page is blank
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import threading
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from cadai.api.server import create_server  # noqa: E402
from cadai.config import load_config  # noqa: E402

OUT = Path("/downloads/shots")
# A spec rather than a prompt: the check is about printing, and a spec is the
# same drawing every time. It carries lines, a circle and a text label.
SPEC = {"spec_version": 1, "units": "mm", "operations": [
    {"op": "rectangle", "x": 0, "y": 0, "width": 180, "height": 120},
    {"op": "circle", "cx": 90, "cy": 60, "radius": 25},
    {"op": "line", "x1": 0, "y1": 0, "x2": 180, "y2": 120},
    {"op": "text", "x": 8, "y": 108, "value": "PLATE 06", "height": 8},
]}
MIN_DARK_PIXELS = 500


def dark_pixels(png: Path) -> int:
    """Dark pixels inside the page, ignoring the border the page itself draws."""
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(png), "-vf", "crop=iw-40:ih-40:20:20",
                          "-f", "rawvideo", "-pix_fmt", "gray", "-"],
                         capture_output=True, check=True).stdout
    return sum(1 for byte in raw if byte < 200)


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp())
    config = load_config(None, overrides={
        "paths": {"jobs": str(root / "jobs"), "logs": str(root / "logs"), "storage": "memory://",
                  "web": str(REPO / "apps" / "web-platform"), "seed": ""}})
    server = create_server(config, port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    request = urllib.request.Request(base + "/api/jobs",
                                     data=json.dumps({"spec": SPEC, "units": "mm"}).encode(),
                                     headers={"Content-Type": "application/json", "X-Cadai-Csrf": "1"},
                                     method="POST")
    job = json.loads(urllib.request.urlopen(request, timeout=30).read())
    pdf = OUT / "export-print.pdf"
    subprocess.run(["google-chrome", "--headless=new", "--disable-gpu", "--no-sandbox", "--no-pdf-header-footer",
                    f"--print-to-pdf={pdf}", f"{base}/api/jobs/{job['job_id']}/export/print?auto=0"],
                   check=False, capture_output=True, timeout=120)
    server.shutdown()
    server.server_close()

    info = subprocess.run(["pdfinfo", str(pdf)], capture_output=True, text=True).stdout
    pages = [line for line in info.splitlines() if line.startswith(("Pages:", "Page size:"))]
    page_png = OUT / "export-print-page1.png"
    subprocess.run(["pdftoppm", "-png", "-r", "120", "-f", "1", "-l", "1", str(pdf), str(page_png.with_suffix(""))],
                   check=True)
    rendered = page_png if page_png.is_file() else sorted(OUT.glob("export-print-page1-*.png"))[0]
    dark = dark_pixels(rendered)
    print(f"job {job['job_id']}")
    for line in pages:
        print(line)
    print(f"dark pixels on page 1: {dark} (minimum {MIN_DARK_PIXELS})")
    print(f"pdf: {pdf}\nrendered page: {rendered}")
    if dark < MIN_DARK_PIXELS:
        print("FAIL: the printed page is blank")
        return 1
    print("PASS: the printed page has the drawing on it")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
