# Public example data (fetched separately, never committed)

The demo does not ship third-party CAD files. If you want to try the pipeline on real public
geometry, fetch it on a connected machine, keep it outside this repo, and point the store or a spec
file at it.

## Licence check (verified 13 Dec 2026)

| Source | Licence | Redistribution | Notes |
|---|---|---|---|
| OpenStreetMap data (building footprints, roads) via the Overpass API | ODbL 1.0 - https://www.openstreetmap.org/copyright | allowed **with attribution**, and derived databases must stay ODbL | credit "© OpenStreetMap contributors" and name the licence; do not mix into a proprietary database without checking |
| ezdxf sample DXF files and library (github.com/mozman/ezdxf) | MIT - https://github.com/mozman/ezdxf/blob/master/LICENSE | allowed with the copyright notice | good for testing the DXF backend, not for engineering accuracy |
| LibreCAD / QCAD sample drawings | GPL-family | allowed but copyleft | check before mixing with company work |

Verified by reading the licence pages above, not by assumption. Re-check before publishing anything
derived from them.

## How to use OSM footprints (optional, needs internet)

`demo/fetch_osm_footprints.py` asks the Overpass API for building outlines in a small area and writes
a cadai spec JSON plus an attribution file:

```bash
python demo/fetch_osm_footprints.py --bbox 30.00,31.20,30.01,31.21 --out demo/public_examples/osm.json
```

Run it on a connected machine, **not** on the offline CAD station. The output is a plain JSON spec:
carry that file in, then `python -m cadai.cli run --spec demo/public_examples/osm.json --backend dxf`.
The offline runtime never calls the network; the fetch step is separate on purpose.

Keep fetched files out of git: `demo/public_examples/*.json` is git-ignored except this README.
