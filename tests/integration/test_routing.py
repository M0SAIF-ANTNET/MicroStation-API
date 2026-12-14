"""A request with no coordinates must never be drawn by the no-model path.

The reported failure: a prose request, the Planner dropdown on "No model", and a
sheet of stacked horizontal lines with every label on top of another. Two things
were wrong behind it, and both are tested here.

* The router asked one question, "is there a numbered item?", and never asked
  whether the request states any geometry at all. A prose request went to the
  parser that reads numbers.
* A model's plan was accepted as a success as long as the schema validated, so a
  spec with every element on one line was written to disk and shown.

Also covered: every job, whichever path drew it, has a step list with a route and
a state, and a finished job records when it finished so the card can show how long
it took instead of a counter that keeps climbing.
"""
import json
import tempfile
import unittest
from pathlib import Path

from tests._support import make_manager

PROSE = (Path(__file__).parent.parent / "fixtures" / "freeform-sld-ar.txt").read_text(encoding="utf-8")
NUMBERED = (Path(__file__).parent.parent / "fixtures" / "composting-line-numbered-ar.txt").read_text(encoding="utf-8")


def stacked_lines_spec():
    """What a 7B model returns when it is asked to lay out a sheet by itself."""
    operations = []
    for index, name in enumerate(["66 kV BUS", "11 kV BUS", "CB1", "CB2", "CB3", "T1", "T2",
                                  "F1", "F2", "F3", "CONTROL", "EARTH"]):
        y = 380 - index * 3
        operations.append({"op": "line", "x1": 100, "y1": y, "x2": 700, "y2": y})
        operations.append({"op": "text", "value": name, "x": 140, "y": 380, "height": 4})
    return {"spec_version": 1, "units": "mm", "operations": operations}


def laid_out_spec():
    """A small drawing that is actually a drawing."""
    return {"spec_version": 1, "units": "mm", "operations": [
        # an A1 sheet, because the request asks for one: the gate now checks it
        {"op": "rectangle", "x": 0, "y": 0, "width": 841, "height": 594},
        {"op": "rectangle", "x": 20, "y": 300, "width": 90, "height": 60},
        {"op": "text", "value": "INTAKE", "x": 30, "y": 340, "height": 6},
        {"op": "rectangle", "x": 200, "y": 300, "width": 90, "height": 60},
        {"op": "text", "value": "MIXER", "x": 210, "y": 340, "height": 6},
        {"op": "line", "x1": 110, "y1": 330, "x2": 200, "y2": 330},
        {"op": "rectangle", "x": 20, "y": 60, "width": 270, "height": 60},
        {"op": "text", "value": "NOTES:", "x": 30, "y": 100, "height": 5},
        {"op": "text", "value": "ALL DIMENSIONS IN mm", "x": 30, "y": 80, "height": 4},
    ]}


class Scripted:
    """A planner that answers with a fixed spec and counts how often it was asked."""

    name = "ollama"

    def __init__(self, spec):
        self.spec = spec
        self.calls = 0
        self.model = ""

    def plan(self, request, **kwargs):
        from cadai.planner.base import PlannerResult
        self.calls += 1
        return PlannerResult(raw=json.loads(json.dumps(self.spec)), planner="ollama",
                             model=self.model or "qwen-test:7b", notes=[])


class RoutingTest(unittest.TestCase):
    def test_prose_request_goes_to_the_model_on_its_own(self):
        with tempfile.TemporaryDirectory() as directory:
            planner = Scripted(laid_out_spec())
            manager = make_manager(Path(directory), planner={"ollama": planner})
            status = manager.submit(dict(prompt=PROSE, units="mm", backend="svg",
                                         planner="rule_based", model="qwen2.5-coder:7b"))
            self.assertEqual(status["state"], "succeeded", status.get("error"))
            self.assertEqual(status["spec_summary"]["planner"], "ollama")
            self.assertEqual(planner.calls, 1)
            self.assertEqual(status["planner"], "ollama")
            self.assertIn("no coordinates", status["route_note"])
            self.assertIn("qwen2.5-coder:7b", status["route_note"])
            self.assertEqual(status["route"]["geometry"], False)

    def test_prose_request_with_no_model_tag_fails_with_what_to_do(self):
        with tempfile.TemporaryDirectory() as directory:
            planner = Scripted(laid_out_spec())
            manager = make_manager(Path(directory), planner={"ollama": planner})
            status = manager.submit(dict(prompt=PROSE, units="mm", backend="svg", planner="rule_based"))
            self.assertEqual(status["state"], "failed")
            self.assertEqual(planner.calls, 0)
            self.assertIn("states no coordinates", status["error"])
            self.assertIn("model tag", status["error"])
            self.assertIsNone(status.get("artifact"))
            self.assertEqual([row["state"] for row in status["subtasks"]], ["failed"])

    def test_numbered_request_still_never_reaches_a_model(self):
        with tempfile.TemporaryDirectory() as directory:
            planner = Scripted(laid_out_spec())
            manager = make_manager(Path(directory), planner={"ollama": planner})
            status = manager.submit(dict(prompt=NUMBERED, units="mm", backend="svg",
                                         planner="rule_based", model="qwen2.5-coder:7b"))
            self.assertEqual(status["state"], "succeeded", status.get("error"))
            self.assertEqual(status["spec_summary"]["planner"], "requirement_executor")
            self.assertEqual(planner.calls, 0)
            self.assertEqual(status["coverage"]["counts"]["verified"], 24)
            self.assertEqual(len(status["subtasks"]), 75)
            self.assertEqual({row["route"] for row in status["subtasks"]}, {"deterministic"})

    def test_model_steps_are_listed_like_any_other_job(self):
        """A prose request with a model tag runs on the structure path.

        Since 1.0.0 the model is asked what the elements are and what connects to
        what; the app computes placement. The steps still read like any job.
        """
        from tests.routing.test_auto import ScriptedModel
        with tempfile.TemporaryDirectory() as directory:
            from cadai.auto import AutoPlanner
            model = ScriptedModel()
            planner = AutoPlanner(model="qwen2.5-coder:7b", planner_for=lambda tag: model)
            manager = make_manager(Path(directory), planner=planner)
            status = manager.submit(dict(prompt=PROSE, units="mm", backend="svg",
                                         planner="ollama", model="qwen2.5-coder:7b"))
            self.assertEqual(status["state"], "succeeded", status.get("error"))
            self.assertTrue(model.asked, "the model was never asked for a structure")
            rows = status["subtasks"]
            self.assertTrue(rows, "a model job must show its steps")
            self.assertEqual({row["route"] for row in rows}, {"local_model"})
            self.assertEqual({row["state"] for row in rows}, {"drawn"})
            self.assertTrue((manager.jobs_root / status["job_id"] / "subtasks.json").is_file())

    def test_a_pile_of_lines_is_not_accepted_as_a_drawing(self):
        """A model that answers with coordinates is not accepted as a structure.

        The prose path now asks for elements and links, so a reply full of
        stacked coordinates is an answer to the wrong question. It fails with the
        model's reason and writes no preview, instead of drawing a pile.
        """
        from tests.routing.test_auto import ScriptedModel
        with tempfile.TemporaryDirectory() as directory:
            from cadai.auto import AutoPlanner
            model = ScriptedModel(fail=True)
            planner = AutoPlanner(model="qwen2.5-coder:7b", planner_for=lambda tag: model)
            manager = make_manager(Path(directory), planner=planner)
            status = manager.submit(dict(prompt=PROSE, units="mm", backend="svg",
                                         planner="ollama", model="qwen2.5-coder:7b"))
            self.assertEqual(status["state"], "failed")
            self.assertIsNone(status.get("artifact"))
            # A brief is one drawing now: the failure names the brief, not an
            # item, and nothing of the drawing is written.
            self.assertIn("could not describe this brief", status["error"])
            self.assertIn("no file was written", status["error"])
            self.assertFalse((manager.jobs_root / status["job_id"] / "preview.svg").exists())

    def test_finished_job_records_when_it_finished(self):
        with tempfile.TemporaryDirectory() as directory:
            manager = make_manager(Path(directory), planner=Scripted(laid_out_spec()))
            status = manager.submit(dict(prompt=PROSE, units="mm", backend="svg",
                                         planner="ollama", model="qwen2.5-coder:7b"))
            self.assertEqual(status["state"], "succeeded", status.get("error"))
            self.assertTrue(status["finished_at"])
            read = manager.get(status["job_id"])
            self.assertEqual(read["queue"]["state"], "finished")
            self.assertEqual(read["queue"]["finished_at"], status["finished_at"])


if __name__ == "__main__":
    unittest.main()
