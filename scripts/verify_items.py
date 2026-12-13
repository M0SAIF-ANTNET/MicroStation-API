"""Prove, in pixels, that every requested item is on the sheet.

The unit tests say the audit and the repair produce the right operations. This
script draws the repaired spec through the real API, prints the sheet to a PDF,
renders the page back to pixels, finds the 600x400 border to get a millimetre to
pixel mapping, and then checks the sheet where each item has to be:

* a vertical drop line at each pump centre, reaching the header;
* no diagonal left in its place;
* the "600" label on the dimension;
* the NOTES: text still there, the pumps still drawn.

It saves the rendered sheet and two crops so a human can look at the same pixels.

    python3 scripts/verify_items.py            # exits 1 if an item is not on the sheet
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

from cadai import coverage  # noqa: E402
from cadai.api.server import create_server  # noqa: E402
from cadai.config import load_config  # noqa: E402
from cadai.planner import repair  # noqa: E402
from cadai.specification import Spec  # noqa: E402

OUT = Path("/downloads/shots")
FIXTURE = REPO / "tests" / "fixtures" / "pump_station_model_spec.json"
PROMPT = """Draw a pump station on a 600x400 mm sheet, all mm:
1) border rectangle at (0,0) size 600x400
2) title block 200x50 at (390,10), text "PUMP STATION P-06" height 6 at (395,45), text "SHEET 1 OF 1" height 4 at (395,25)
3) two pump circles r 45 at (120,280) and (300,280), each with a concentric circle r 20 at the same centre
4) a suction header line from (60,180) to (420,180)
5) vertical drop lines from each pump centre down to that header
6) a discharge line from (420,180) to (540,180) then up to (540,340)
7) a control panel rectangle 80x120 at (480,40)
8) text "PANEL" height 5 at (490,150)
9) three valve circles r 8 on the suction header at x = 100, 200 and 340
10) a dimension line under the drawing from (0,20) to (600,20) labelled "600"
11) a vertical line from (560,340) to (560,375) with text "N" height 6 at (558,382)
12) text "NOTES:" height 5 at (20,60), then three lines of text height 3 below it at 8 mm spacing
"""
DPI = 200
MM_PER_INCH = 25.4


def _gray(png: Path, crop: str | None = None) -> tuple[bytes, int, int]:
    """The page as 8-bit grayscale bytes, plus its pixel width and height."""
    probe = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                            "stream=width,height", "-of", "csv=p=0:s=x", str(png)],
                           capture_output=True, text=True, check=True).stdout.strip()
    width, height = (int(part) for part in probe.split("x")[:2])
    args = ["ffmpeg", "-v", "error", "-i", str(png)]
    if crop:
        args += ["-vf", crop]
    args += ["-f", "rawvideo", "-pix_fmt", "gray", "-"]
    raw = subprocess.run(args, capture_output=True, check=True).stdout
    return raw, width, height


def _dark(raw: bytes, width: int, height: int, x0: int, y0: int, x1: int, y1: int, threshold: int = 160) -> int:
    total = 0
    for y in range(max(0, y0), min(height, y1)):
        row = raw[y * width:(y + 1) * width]
        for x in range(max(0, x0), min(width, x1)):
            if row[x] < threshold:
                total += 1
    return total


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    model_spec = Spec.from_dict(json.loads(FIXTURE.read_text(encoding="utf-8")))
    before = coverage.audit(PROMPT, model_spec)
    fixed, repairs = repair.complete(PROMPT, model_spec, before)
    after = coverage.audit(PROMPT, fixed)
    print(f"audit before repair: {before['counts']}")
    for row in before["items"]:
        if row["status"] != "verified":
            print(f"  item {row['index']} {row['status']}: {'; '.join(row['problems']) or 'needs input'}")
    print(f"repairs: {json.dumps(repairs, ensure_ascii=False)}")
    print(f"audit after repair:  {after['counts']}")

    root = Path(tempfile.mkdtemp())
    config = load_config(None, overrides={
        "paths": {"jobs": str(root / "jobs"), "logs": str(root / "logs"), "storage": "memory://",
                  "web": str(REPO / "apps" / "web-platform"), "seed": ""}})
    server = create_server(config, port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    body = {"prompt": PROMPT, "spec": fixed.to_dict(), "units": "mm", "title": "pump station p-06"}
    request = urllib.request.Request(base + "/api/jobs", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json", "X-Cadai-Csrf": "1"},
                                     method="POST")
    job = json.loads(urllib.request.urlopen(request, timeout=60).read())
    print(f"job {job['job_id']} state {job['state']} coverage {json.dumps(job.get('coverage', {}).get('counts'))}")
    pdf = OUT / "items-sheet.pdf"
    subprocess.run(["google-chrome", "--headless=new", "--disable-gpu", "--no-sandbox", "--no-pdf-header-footer",
                    f"--print-to-pdf={pdf}", f"{base}/api/jobs/{job['job_id']}/export/print?auto=0"],
                   check=False, capture_output=True, timeout=180)
    server.shutdown()
    server.server_close()

    prefix = OUT / "items-sheet"
    subprocess.run(["pdftoppm", "-png", "-r", str(DPI), "-f", "1", "-l", "1", str(pdf), str(prefix)],
                   check=True)
    page = sorted(OUT.glob("items-sheet-*.png"))[0]
    raw, width, height = _gray(page)

    # The border rectangle is the drawing's own extent: find it and derive the map.
    dark_cols = [x for x in range(width) if _dark(raw, width, height, x, 0, x + 1, height) > 2]
    dark_rows = [y for y in range(height) if _dark(raw, width, height, 0, y, width, y + 1) > 2]
    if not dark_cols or not dark_rows:
        print("FAIL: the rendered page is blank")
        return 1
    left, right = dark_cols[0], dark_cols[-1]
    top, bottom = dark_rows[0], dark_rows[-1]
    scale_x = (right - left) / 600.0
    scale_y = (bottom - top) / 400.0

    def px(x_mm: float) -> int:
        return int(round(left + x_mm * scale_x))

    def py(y_mm: float) -> int:
        return int(round(top + (400.0 - y_mm) * scale_y))

    def ink(x_mm: float, y_mm: float, size_mm: float = 1.5) -> int:
        half = max(2, int(size_mm * scale_x))
        return _dark(raw, width, height, px(x_mm) - half, py(y_mm) - half, px(x_mm) + half, py(y_mm) + half)

    failures: list[str] = []
    print(f"page {width}x{height}px at {DPI} dpi, drawing box x {left}..{right}, y {top}..{bottom}")

    # Item 5: a vertical drop line from each pump centre to the header.
    for cx in (120, 300):
        hits = sum(1 for y in range(190, 275, 5) if ink(cx, y, 1.0))
        print(f"  drop line at x={cx}: {hits} of 17 sample rows have ink")
        if hits < 15:
            failures.append(f"item 5: no vertical drop line at x={cx}")
        # and it reaches the header
        if not ink(cx, 182, 1.0) or not ink(cx, 278, 1.0):
            failures.append(f"item 5: the drop line at x={cx} does not span centre to header")

    # The diagonals that were there instead must be gone.
    for x_mm, y_mm in ((90, 230), (360, 230)):
        if ink(x_mm, y_mm, 1.0) > 2:
            failures.append(f"item 5: a diagonal is still drawn through ({x_mm},{y_mm})")
        else:
            print(f"  no diagonal at ({x_mm},{y_mm})")

    # Item 10: the "600" label on the dimension.
    label = _dark(raw, width, height, px(275), py(60), px(325), py(22))
    print(f"  ink in the dimension label box: {label} px")
    if label < 30:
        failures.append('item 10: the "600" label is not on the sheet')

    # Nothing else was lost.
    for name, x_mm, y_mm in (("NOTES:", 22, 60), ("pump rim", 120, 325), ("panel text", 492, 150),
                             ("title text", 396, 45)):
        found = ink(x_mm, y_mm, 3.0)
        print(f"  {name} at ({x_mm},{y_mm}): {found} px of ink")
        if not found:
            failures.append(f"{name} disappeared")

    crop = f"crop={px(360) - px(60)}:{py(150) - py(300)}:{px(60)}:{py(300)}"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(page), "-vf", f"{crop},scale=iw*1.5:ih*1.5",
                    str(OUT / "items-drop-lines.png")], check=True)
    label_crop = f"crop={px(350) - px(250)}:{py(10) - py(80)}:{px(250)}:{py(80)}"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(page), "-vf", f"{label_crop},scale=iw*2:ih*2",
                    str(OUT / "items-label.png")], check=True)

    # A second opinion, not the gate: read the page and look for the strings
    # the request asked for. A local model is not a reliable judge of a drawing,
    # and neither is OCR, so a miss here is a flag on a sheet the geometry
    # already passed - never a substitute for the assertions above.
    ocr_page = OUT / "items-sheet-ocr"
    subprocess.run(["pdftoppm", "-png", "-r", "300", "-f", "1", "-l", "1", str(pdf), str(ocr_page)],
                   check=True)
    ocr_png = sorted(OUT.glob("items-sheet-ocr-*.png"))[0]
    read = subprocess.run(["tesseract", str(ocr_png), "-", "--psm", "11"],
                          capture_output=True, text=True).stdout
    flat = " ".join(read.split())
    print(f"  OCR read: {flat[:200]}")
    for value in ("NOTES:", "600", "PANEL", "PUMP STATION P-06", "SHEET 1 OF 1"):
        if value.casefold() not in flat.casefold():
            print(f"  OCR did not read \"{value}\" (flag only; the geometry check above is the gate)")

    print(f"sheet: {page}\n  crops: {OUT / 'items-drop-lines.png'}, {OUT / 'items-label.png'}")
    if failures:
        print("FAIL")
        for line in failures:
            print("  " + line)
        return 1
    print("PASS: the three items are on the sheet and the drop lines are vertical")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
