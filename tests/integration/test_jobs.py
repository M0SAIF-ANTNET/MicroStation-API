import json
import tempfile
import unittest
from pathlib import Path

from cadai.jobs import JobRequest
from cadai.specification import Spec
from tests._support import make_manager, read_events, temp_config


class JobTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.config = temp_config(self.root)
        self.manager = make_manager(self.root, config=self.config)

    def test_svg_job_succeeds_and_writes_everything(self):
        status = self.manager.submit(JobRequest(prompt="rectangle 100x60 at (0,0)", units="mm", backend="svg"))
        self.assertEqual(status["state"], "succeeded", status.get("error"))
        job_dir = Path(self.config.get("paths.jobs")) / status["job_id"]
        for name in ("request.json", "spec.json", "preview.svg", "status.json", "events.jsonl", "job.log"):
            self.assertTrue((job_dir / name).is_file(), name)
        artifact = self.manager.artifact(status["job_id"])
        self.assertIsNotNone(artifact)
        self.assertTrue(artifact.read_bytes().startswith(b"<?xml"))
        self.assertEqual(status["spec_summary"]["operations"], {"rectangle": 1})

    def test_dxf_job_with_arabic_text(self):
        status = self.manager.submit(JobRequest(prompt='مستطيل 100x60 في (0,0) ونص "PLAN" عند (5,70)', units="mm", backend="dxf"))
        self.assertEqual(status["state"], "succeeded", status.get("error"))
        artifact = self.manager.artifact(status["job_id"])
        self.assertEqual(artifact.suffix, ".dxf")
        self.assertIn("ENTITIES", artifact.read_text(encoding="utf-8"))

    def test_dry_run_plans_without_drawing(self):
        status = self.manager.submit(JobRequest(prompt="rectangle 10x10", units="mm", backend="svg", dry_run=True))
        self.assertEqual(status["state"], "planned")
        self.assertIsNone(status["artifact"])
        self.assertTrue(self.manager.preview(status["job_id"]).is_file())

    def test_unknown_backend_fails_closed(self):
        status = self.manager.submit(JobRequest(prompt="rectangle 10x10", units="mm", backend="autocad"))
        self.assertEqual(status["state"], "failed")
        self.assertIn("unknown backend", status["error"])
        self.assertIsNone(self.manager.artifact(status["job_id"]))

    def test_unknown_planner_fails_closed(self):
        status = self.manager.submit(JobRequest(prompt="rectangle 10x10", units="mm", backend="svg", planner="magic"))
        self.assertEqual(status["state"], "failed")
        self.assertIn("unknown planner", status["error"])

    def test_supplied_spec_is_validated(self):
        good = {"units": "mm", "operations": [{"op": "circle", "cx": 0, "cy": 0, "radius": 5}]}
        status = self.manager.submit(JobRequest(spec=good, backend="svg"))
        self.assertEqual(status["state"], "succeeded", status.get("error"))
        bad = {"operations": [{"op": "line", "x1": 0, "y1": 0, "x2": 0, "y2": 0}]}
        status = self.manager.submit(JobRequest(spec=bad, backend="svg"))
        self.assertEqual(status["state"], "failed")

    def test_prompt_text_is_not_logged_by_default(self):
        self.manager.submit(JobRequest(prompt="secret project 42 rectangle 10x10", units="mm", backend="svg"))
        events = read_events(self.config)
        blob = json.dumps(events)
        self.assertNotIn("secret project 42", blob)
        self.assertIn("prompt_sha256", blob)

    def test_successful_job_is_indexed_for_retrieval(self):
        self.manager.submit(JobRequest(prompt="rectangle 600x600 at (0,0)", units="mm", backend="svg",
                                       title="manhole cover detail 600 square"))
        self.assertGreaterEqual(self.manager.store_stats()["projects"], 1)
        self.assertTrue(self.manager.search("manhole cover"))

    def test_status_survives_a_restart(self):
        status = self.manager.submit(JobRequest(prompt="rectangle 10x10", units="mm", backend="svg"))
        fresh = make_manager(self.root, config=self.config)
        self.assertEqual(fresh.get(status["job_id"])["state"], "succeeded")
        self.assertEqual(len(fresh.list(5)), 1)

    def test_spec_round_trip_matches_file(self):
        status = self.manager.submit(JobRequest(prompt="rectangle 100x60 at (0,0)", units="mm", backend="svg"))
        job_dir = Path(self.config.get("paths.jobs")) / status["job_id"]
        saved = Spec.from_json((job_dir / "spec.json").read_text(encoding="utf-8"))
        self.assertEqual(saved.units, "mm")
        self.assertEqual(saved.op_count, 1)


if __name__ == "__main__":
    unittest.main()
