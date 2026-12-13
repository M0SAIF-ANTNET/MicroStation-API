"""MicroStation V8i (SELECTseries) backend.

How a job runs on Windows:

1. ``work.dgn`` is copied from the configured blank 2D seed. The seed is never
   opened for writing, so a failed run cannot damage it.
2. ``plan.dat`` (UTF-16, one row per primitive) and ``startup.txt`` are written
   into the job folder.
3. ``ustation.exe work.dgn -S<startup>`` runs the imported VBA module
   ``CadBridgeMain.DrawJob <token> AUTO``, which parses every row before drawing
   anything, draws, saves, and writes ``status.txt``.
4. A second pass opens the file read-only (``-R``) and re-reads the geometry,
   writing ``verified.txt``.
5. Only when both receipts match the plan is ``work.dgn`` copied to
   ``result.dgn`` (exclusive create, never overwriting).

Steps 3-5 need a licensed V8i install. Everything up to step 2 is covered by
offline tests, and the receipts protocol is exercised by a fake station in
``tests/integration/fake_ustation.py``.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

from ..geometry import bbox
from .base import Artifact, BackendError, RenderContext

NAME = "microstation_v8i"
DGN_HEADER = bytes.fromhex("D0CF11E0A1B11AE1")  # V8 compound-file signature; a sanity check, not proof
PLAN_HEADER = "CADAI1"
STATUS_OK = "OK"


def _fmt(value: float) -> str:
    return f"{float(value):.6f}"


def plan_rows(primitives: list[dict]) -> list[str]:
    rows = []
    for prim in primitives:
        kind = prim["kind"]
        layer = str(prim.get("layer", "0"))
        if kind == "line":
            rows.append(f"LINE,{layer},{_fmt(prim['x1'])},{_fmt(prim['y1'])},{_fmt(prim['x2'])},{_fmt(prim['y2'])}")
        elif kind == "circle":
            rows.append(f"CIRCLE,{layer},{_fmt(prim['cx'])},{_fmt(prim['cy'])},{_fmt(prim['radius'])}")
        elif kind == "polyline":
            points = ",".join(f"{_fmt(x)},{_fmt(y)}" for x, y in prim["points"])
            rows.append(f"POLY,{layer},{len(prim['points'])},{points}")
        elif kind == "text":
            rotation = prim.get("rotation", 0) or 0
            rows.append(f"TEXT,{layer},{_fmt(prim['x'])},{_fmt(prim['y'])},{_fmt(prim['height'])},{_fmt(rotation)},{prim['value']}")
        elif kind == "arc":
            # The VBA bridge in this package has no arc command, and nothing
            # here has ever been run against a licensed V8i. Refusing is the
            # honest answer: writing a circle, or a fan of short lines that the
            # read-back cannot verify, would report success for a drawing that
            # is not the one that was asked for.
            raise BackendError(
                "the V8i backend cannot draw arcs in this build; use the svg or dxf backend, "
                "or replace the arc with a polyline of explicit points"
            )
        else:  # pragma: no cover - guarded by geometry
            raise BackendError(f"the V8i backend cannot draw {kind!r}")
    return rows


def expected_counts(primitives: list[dict]) -> dict[str, int]:
    counts = {"lines": 0, "linestrings": 0, "circles": 0, "texts": 0}
    for prim in primitives:
        counts[{"line": "lines", "polyline": "linestrings", "circle": "circles", "text": "texts"}[prim["kind"]]] += 1
    return counts


def write_plan(job_dir: Path, token: str, primitives: list[dict]) -> Path:
    rows = [f"{PLAN_HEADER},{token},{len(primitives)}", *plan_rows(primitives)]
    target = job_dir / "plan.dat"
    # UTF-16 with BOM: VBA reads it with OpenTextFile(..., TristateTrue), which
    # keeps Arabic and other non-Latin annotation text intact.
    target.write_text("\r\n".join(rows) + "\r\n", encoding="utf-16")
    return target


def fingerprint(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def check_dgn(path: Path) -> None:
    with path.open("rb") as stream:
        if stream.read(8) != DGN_HEADER:
            raise BackendError(f"{path} is not a V8 DGN container (compound-file header missing)")


class MicroStationV8iBackend:
    name = NAME
    # No "arc": the macro has no arc row and the protocol has no arc read-back,
    # so the pipeline must refuse an arc plan for this backend rather than let
    # the curve disappear on the way to the DGN.
    capabilities = frozenset({"line", "circle", "polyline", "text"})
    requires = {"os": "windows", "app": "MicroStation V8i (SELECTseries)", "files": ["ustation.exe", "CadBridge.mvba", "blank 2D seed .dgn"]}

    def __init__(self, *, exe: str | Path = "", mvba: str | Path = "", seed: str | Path = "", timeout: int = 180,
                 runner: list[str] | None = None, verify_tolerance: float = 1e-3) -> None:
        self.exe = Path(exe) if exe else None
        self.mvba = Path(mvba) if mvba else None
        self.seed = Path(seed) if seed else None
        self.timeout = int(timeout)
        self.runner = list(runner) if runner else None
        self.verify_tolerance = float(verify_tolerance)

    # -- preparation ---------------------------------------------------
    def _check_paths(self) -> tuple[Path, Path, Path]:
        if self.runner is None:
            if os.name != "nt":
                raise BackendError(
                    "MicroStation V8i only runs on Windows. Use the svg or dxf backend on this machine, "
                    "or run the pipeline on the Windows workstation that has V8i."
                )
            if not self.exe or not self.exe.is_file() or self.exe.name.lower() != "ustation.exe":
                raise BackendError("set backend.microstation_v8i.exe to your V8i ustation.exe")
        if not self.mvba or not self.mvba.is_file() or self.mvba.name.lower() != "cadbridge.mvba":
            raise BackendError("set backend.microstation_v8i.mvba to your CadBridge.mvba (built once inside V8i)")
        if not self.seed or not self.seed.is_file():
            raise BackendError("set backend.microstation_v8i.seed to a blank 2D V8 DGN")
        if self.seed.suffix.lower() != ".dgn":
            raise BackendError("the seed must be a .dgn file")
        check_dgn(self.seed)
        for path in (self.exe, self.mvba, self.seed):
            if path is None:
                continue
            if not str(path).isascii() or any(char in str(path) for char in '\r\n";'):
                raise BackendError("use plain ASCII paths without quotes or semicolons (for example C:\\cad-ai)")
        return self.exe, self.mvba, self.seed

    def startup_script(self, job_dir: Path, token: str, mode: str) -> Path:
        if mode not in ("AUTO", "VERIFY"):
            raise BackendError("unknown startup mode")
        target = job_dir / ("startup-verify.txt" if mode == "VERIFY" else "startup.txt")
        # EXIT closes V8i after the macro so the Python side can stop waiting.
        # It needs "Automatically Save Design Changes" enabled, and the macro
        # saves explicitly as well.
        target.write_bytes(
            (f'VBA LOAD "{self.mvba}"\r\n'
             f"VBA RUN [CadBridge]CadBridgeMain.DrawJob {token} {mode}\r\n"
             "EXIT\r\n").encode("ascii")
        )
        return target

    def launch_args(self, job_dir: Path, token: str, *, verify: bool = False) -> list[str]:
        mode = "VERIFY" if verify else "AUTO"
        script = self.startup_script(job_dir, token, mode)
        args = [str(job_dir / "work.dgn"), f"-S{script}"]
        if verify:
            args.insert(0, "-R")
        return args

    def _command(self, args: list[str]) -> list[str]:
        if self.runner is not None:
            return [*self.runner, *args]
        return [str(self.exe), *args]

    def _run(self, args: list[str], stage: str, context: RenderContext) -> None:
        command = self._command(args)
        context.event("render", f"starting V8i ({stage})", command=Path(command[0]).name, mode=stage)
        try:
            completed = subprocess.run(command, shell=False, timeout=self.timeout, capture_output=True, text=True)
        except subprocess.TimeoutExpired as exc:
            raise BackendError(
                f"V8i did not exit during {stage} within {self.timeout}s. Close any dialog in its window and retry. "
                "No result.dgn was issued."
            ) from exc
        if completed.returncode != 0:
            detail = (completed.stderr or completed.stdout or "").strip()[:300]
            raise BackendError(f"V8i exited with status {completed.returncode} during {stage}: {detail}")

    # -- receipts ------------------------------------------------------
    def _read_receipt(self, job_dir: Path, name: str, expected_prefix: str) -> str:
        path = job_dir / name
        if not path.exists():
            raise BackendError(
                f"VBA did not write {name}. Open the job folder, check that CadBridge.mvba is loaded and that "
                "Execute Startup Script is enabled in V8i. No result.dgn was issued."
            )
        text = path.read_text(encoding="ascii", errors="replace").strip()
        if not text.startswith(expected_prefix):
            raise BackendError(f"{name} is unexpected: {text[:240]}")
        return text

    def _check_status(self, job_dir: Path, token: str, primitives: list[dict]) -> None:
        text = self._read_receipt(job_dir, "status.txt", f"{STATUS_OK},{token},")
        try:
            reported = int(text.split(",")[2])
        except (IndexError, ValueError) as exc:
            raise BackendError(f"status.txt is malformed: {text[:120]}") from exc
        if reported != len(primitives):
            raise BackendError(f"V8i drew {reported} elements but the plan has {len(primitives)}")

    def _check_verified(self, job_dir: Path, token: str, primitives: list[dict]) -> dict:
        text = self._read_receipt(job_dir, "verified.txt", f"{STATUS_OK},{token},")
        parts = text.split(",")
        if len(parts) != 10:
            raise BackendError(f"verified.txt is malformed: {text[:160]}")
        try:
            reported = {
                "lines": int(parts[2]), "linestrings": int(parts[3]),
                "circles": int(parts[4]), "texts": int(parts[5]),
                "bbox": [float(parts[6]), float(parts[7]), float(parts[8]), float(parts[9])],
            }
        except ValueError as exc:
            raise BackendError(f"verified.txt has non-numeric fields: {text[:160]}") from exc
        expected = expected_counts(primitives)
        for key, value in expected.items():
            if reported[key] != value:
                raise BackendError(f"readback found {reported[key]} {key} but the plan has {value}")
        expected_box = bbox(primitives)
        if expected_box is not None:
            tolerance = max(self.verify_tolerance, self.verify_tolerance * max(
                abs(expected_box[2] - expected_box[0]), abs(expected_box[3] - expected_box[1]), 1.0))
            for got, want in zip(reported["bbox"], expected_box):
                if abs(got - want) > tolerance:
                    raise BackendError(
                        f"readback geometry differs from the plan (bbox {reported['bbox']} vs {[round(v, 6) for v in expected_box]})"
                    )
        return reported

    # -- main ----------------------------------------------------------
    def check_supported(self, primitives: list[dict]) -> None:
        """Refuse anything this backend cannot draw faithfully, before launching V8i."""
        rotated = [prim for prim in primitives if prim["kind"] == "text" and abs(prim.get("rotation") or 0) > 1e-9]
        if rotated:
            raise BackendError(
                "the V8i backend draws unrotated text only; remove the text rotation or use the dxf backend"
            )

    def render(self, context: RenderContext) -> Artifact:
        self.check_supported(context.primitives)
        _, _, seed = self._check_paths()
        job_dir = context.job_dir
        token = context.job_id
        work = job_dir / "work.dgn"
        shutil.copyfile(seed, work)
        write_plan(job_dir, token, context.primitives)
        before = fingerprint(work)
        self._run(self.launch_args(job_dir, token), "drawing", context)
        self._check_status(job_dir, token, context.primitives)
        if fingerprint(work) == before:
            raise BackendError(
                "work.dgn is unchanged after drawing. Check that V8i saves design changes automatically "
                "(Workspace > Preferences > Operation). No result.dgn was issued."
            )
        self._run(self.launch_args(job_dir, token, verify=True), "verification", context)
        verified = self._check_verified(job_dir, token, context.primitives)
        result = job_dir / "result.dgn"
        with work.open("rb") as source, result.open("xb") as target:
            try:
                shutil.copyfileobj(source, target)
                target.flush()
                os.fsync(target.fileno())
            except OSError:
                target.close()
                result.unlink(missing_ok=True)
                raise
        context.event("render", "result.dgn issued", bytes=result.stat().st_size, readback=verified)
        return Artifact(path=result, kind="dgn", mime="application/octet-stream", details={"readback": verified})
