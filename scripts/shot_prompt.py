"""Screenshot a rendered sheet at a fixed mm-to-pixel scale, plus crops.

The sheet is inlined the way the page inlines it, sized to 3200 px wide
(3.805 px per mm), then captured whole and in the regions worth reading.

    python3 scripts/shot_prompt.py /downloads/final/composting-line-pfd.svg /downloads/final/composting-line-pfd
"""
from __future__ import annotations

import base64
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from scripts.cdp import Browser  # noqa: E402

WIDTH_PX = 3200.0
SHEET_MM = (841.0, 594.0)


def main(argv: list[str]) -> int:
    svg_path = Path(argv[1])
    stem = Path(argv[2])
    svg = svg_path.read_text(encoding="utf-8")
    scale = WIDTH_PX / SHEET_MM[0]
    height_px = SHEET_MM[1] * scale
    html = ("<!doctype html><html><head><meta charset='utf-8'><style>html,body{margin:0;padding:0;"
            "background:#fff}svg{display:block}</style></head><body>" + svg +
            "<script>const s=document.querySelector('svg');s.style.width='" + f"{WIDTH_PX:.0f}" +
            "px';s.style.height='" + f"{height_px:.0f}" + "px';</script></body></html>")
    page = stem.with_suffix(".html")
    page.write_text(html, encoding="utf-8")

    browser = Browser(width=1700, height=1200)
    try:
        browser.goto("file://" + str(page))
        browser.wait_for("document.querySelector('svg') && document.querySelector('svg').getBoundingClientRect().width > 3000",
                         timeout=20)

        matrix = browser.evaluate(
            "(()=>{const m=document.querySelector('svg g').getScreenCTM();"
            "return {a:m.a,b:m.b,c:m.c,d:m.d,e:m.e,f:m.f};})()")
        px_per_mm = matrix["a"]

        def shot(name: str, x_mm: float, y_mm_top: float, w_mm: float, h_mm: float, out_scale: float) -> None:
            # drawing coordinates have y up; the page negates y, so a sheet point
            # (x, y) lands at (a*x - c*y + e, b*x - d*y + f) in CSS pixels.
            def page(x: float, y: float) -> tuple[float, float]:
                return (matrix["a"] * x + matrix["c"] * (-y) + matrix["e"],
                        matrix["b"] * x + matrix["d"] * (-y) + matrix["f"])
            left, top = page(x_mm, y_mm_top)
            right, bottom = page(x_mm + w_mm, y_mm_top - h_mm)
            clip = {"x": left, "y": top, "width": right - left, "height": bottom - top, "scale": out_scale}
            result = browser.call("Page.captureScreenshot", format="png", clip=clip, captureBeyondViewport=True)
            path = stem.parent / f"{stem.name}-{name}.png"
            path.write_bytes(base64.b64decode(result["data"]))
            print(path, f"{int((right-left)*out_scale)}x{int((bottom-top)*out_scale)}")

        print(f"{px_per_mm:.3f} px per mm")
        shot("sheet", 0, 594, 841, 594, 0.5)
        shot("process", 0, 500, 540, 340, 0.6)
        shot("block", 0, 380, 260, 100, 1.5)
        shot("corner", 490, 140, 351, 140, 1.0)
        shot("notes", 0, 200, 300, 110, 1.3)
    finally:
        browser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
