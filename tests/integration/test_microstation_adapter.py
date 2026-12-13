import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from cadai.backends.base import BackendError, RenderContext
from cadai.backends.microstation_v8i import MicroStationV8iBackend, expected_counts, plan_rows, write_plan
from cadai.geometry import compile_spec
from cadai.specification import Spec
from tests._support import fake_station_runner, write_fake_seed


def sample_spec():
    return Spec.from_dict({"units": "mm", "operations": [
        {"op": "rectangle", "x": 0, "y": 0, "width": 100, "height": 60, "layer": "STRUCTURE"},
        {"op": "circle", "cx": 50, "cy": 30, "radius": 10, "layer": "STRUCTURE"},
        {"op": "polyline", "points": [[0, 0], [10, 10]], "layer": "PIPING"},
        {"op": "text", "x": 5, "y": 70, "value": "غطاء", "height": 5, "layer": "ANNOTATION"},
    ]})


class MicroStationAdapterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.seed = write_fake_seed(self.root / "seed.dgn")
        self.mvba = self.root / "CadBridge.mvba"
        self.mvba.write_bytes(b"fake mvba")
        self.backend = MicroStationV8iBackend(mvba=self.mvba, seed=self.seed, runner=fake_station_runner(), timeout=30)

    def context(self, job_id="job-test-0001"):
        job_dir = self.root / "jobs" / job_id
        job_dir.mkdir(parents=True)
        spec = sample_spec()
        return RenderContext(job_dir=job_dir, job_id=job_id, spec=spec, primitives=compile_spec(spec))

    def test_plan_rows_are_predictable(self):
        spec = sample_spec()
        rows = plan_rows(compile_spec(spec))
        self.assertEqual(rows[0], "LINE,STRUCTURE,0.000000,0.000000,100.000000,0.000000")
        self.assertTrue(rows[4].startswith("CIRCLE,STRUCTURE,50.000000,30.000000,10.000000"))
        self.assertEqual(rows[5], "POLY,PIPING,2,0.000000,0.000000,10.000000,10.000000")
        self.assertTrue(rows[6].endswith(",غطاء"))
        self.assertEqual(expected_counts(compile_spec(spec)), {"lines": 4, "linestrings": 1, "circles": 1, "texts": 1})

    def test_plan_file_is_utf16_with_header(self):
        context = self.context()
        path = write_plan(context.job_dir, context.job_id, context.primitives)
        raw = path.read_bytes()
        self.assertTrue(raw.startswith(b"\xff\xfe"))
        text = path.read_text(encoding="utf-16")
        self.assertTrue(text.startswith(f"CADAI1,{context.job_id},{len(context.primitives)}"))
        self.assertIn("غطاء", text)

    def test_full_render_produces_result_dgn(self):
        context = self.context()
        artifact = self.backend.render(context)
        self.assertEqual(artifact.kind, "dgn")
        self.assertTrue(artifact.path.is_file())
        self.assertEqual(artifact.path.name, "result.dgn")
        self.assertIn("readback", artifact.details)
        self.assertGreater(artifact.path.stat().st_size, self.seed.stat().st_size)

    def test_missing_status_receipt_fails_closed(self):
        context = self.context()
        with mock.patch.dict(os.environ, {"FAKE_USTATION_FAIL": "no-status"}):
            with self.assertRaises(BackendError):
                self.backend.render(context)
        self.assertFalse((context.job_dir / "result.dgn").exists())

    def test_unsaved_file_fails_closed(self):
        context = self.context()
        with mock.patch.dict(os.environ, {"FAKE_USTATION_FAIL": "no-save"}):
            with self.assertRaisesRegex(BackendError, "unchanged"):
                self.backend.render(context)

    def test_wrong_element_count_fails_closed(self):
        context = self.context()
        with mock.patch.dict(os.environ, {"FAKE_USTATION_FAIL": "bad-count"}):
            with self.assertRaises(BackendError):
                self.backend.render(context)

    def test_geometry_readback_mismatch_fails_closed(self):
        context = self.context()
        with mock.patch.dict(os.environ, {"FAKE_USTATION_FAIL": "bad-bbox"}):
            with self.assertRaisesRegex(BackendError, "readback geometry differs"):
                self.backend.render(context)

    def test_launch_arguments(self):
        context = self.context()
        auto = self.backend.launch_args(context.job_dir, context.job_id)
        verify = self.backend.launch_args(context.job_dir, context.job_id, verify=True)
        self.assertEqual(auto[0], str(context.job_dir / "work.dgn"))
        self.assertTrue(auto[1].startswith("-S"))
        self.assertEqual(verify[0], "-R")
        startup = (context.job_dir / "startup-verify.txt").read_text()
        self.assertIn(f".DrawJob {context.job_id} VERIFY", startup)
        self.assertIn("EXIT", startup)
        self.assertIn("EXIT", (context.job_dir / "startup.txt").read_text())

    def test_non_ascii_paths_are_refused(self):
        bad_mvba = self.root / "مشروع" / "CadBridge.mvba"
        bad_mvba.parent.mkdir()
        bad_mvba.write_bytes(b"x")
        backend = MicroStationV8iBackend(mvba=bad_mvba, seed=self.seed, runner=fake_station_runner())
        with self.assertRaises(BackendError):
            backend.render(self.context())

    def test_rotated_text_is_refused_before_launching(self):
        context = self.context()
        context.primitives.append({"kind": "text", "x": 0, "y": 0, "value": "A", "height": 5,
                                   "rotation": 30, "layer": "ANNOTATION"})
        with self.assertRaisesRegex(BackendError, "unrotated text"):
            self.backend.render(context)
        self.assertFalse((context.job_dir / "plan.dat").exists())

    def test_missing_seed_is_reported(self):
        backend = MicroStationV8iBackend(mvba=self.mvba, seed=self.root / "missing.dgn", runner=fake_station_runner())
        with self.assertRaisesRegex(BackendError, "blank 2D V8 DGN"):
            backend.render(self.context())


if __name__ == "__main__":
    unittest.main()
