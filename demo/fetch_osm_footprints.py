#!/usr/bin/env python3
"""Fetch public OpenStreetMap building footprints and convert them to a cadai spec.

This script is the *only* networked step in the project, and it is deliberately separate from the
offline runtime: run it on a connected machine, carry the JSON spec to the offline station.

    python demo/fetch_osm_footprints.py --bbox 30.00,31.20,30.01,31.21 --out osm.json

Data: © OpenStreetMap contributors, ODbL 1.0 - https://www.openstreetmap.org/copyright
Attribution is written next to the output file.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen

OVERPASS = "https://overpass-api.de/api/interpreter"
QUERY = """
[out:json][timeout:60];
way["building"]({south},{west},{north},{east});
out geom;
"""


def fetch(south: float, west: float, north: float, east: float) -> dict:
    body = QUERY.format(south=south, west=west, north=north, east=east).encode()
    request = Request(OVERPASS, data=body, headers={"User-Agent": "cadai-demo/0.2 (offline CAD pipeline demo)"})
    with urlopen(request, timeout=90) as response:
        return json.loads(response.read())


def to_spec(payload: dict, *, max_buildings: int = 40, metres_per_degree: float = 111_320.0) -> dict:
    elements = [item for item in payload.get("elements", []) if item.get("type") == "way" and item.get("geometry")]
    operations = []
    for way in elements[:max_buildings]:
        points = way["geometry"]
        if len(points) < 3:
            continue
        # Local metres around the first point; good enough for a demo, not for survey work.
        lat0, lon0 = points[0]["lat"], points[0]["lon"]
        xs = [(point["lon"] - lon0) * metres_per_degree * 0.86 for point in points]
        ys = [(point["lat"] - lat0) * metres_per_degree for point in points]
        operations.append({"op": "polyline", "points": [[round(x, 3), round(y, 3)] for x, y in zip(xs, ys)],
                           "closed": True, "layer": "BOUNDARY"})
    return {"units": "m", "operations": operations,
            "meta": {"source": "OpenStreetMap", "licence": "ODbL 1.0",
                     "attribution": "© OpenStreetMap contributors"}}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bbox", required=True, help="south,west,north,east in degrees")
    parser.add_argument("--out", default="demo/public_examples/osm.json")
    parser.add_argument("--max-buildings", type=int, default=40)
    args = parser.parse_args(argv)
    try:
        south, west, north, east = (float(part) for part in args.bbox.split(","))
    except ValueError:
        print("--bbox needs four numbers: south,west,north,east", file=sys.stderr)
        return 2
    payload = fetch(south, west, north, east)
    spec = to_spec(payload, max_buildings=args.max_buildings)
    if not spec["operations"]:
        print("no building footprints in that box", file=sys.stderr)
        return 1
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(spec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    attribution = out.with_suffix(".attribution.txt")
    attribution.write_text(
        "Data © OpenStreetMap contributors, licensed under ODbL 1.0\n"
        "https://www.openstreetmap.org/copyright\n"
        f"Fetched {datetime.now(timezone.utc).isoformat(timespec='seconds')} bbox {args.bbox}\n",
        encoding="utf-8",
    )
    print(f"wrote {out} with {len(spec['operations'])} outlines and {attribution.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
