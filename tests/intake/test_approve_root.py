"""Approving a folder is one command, and it never guesses about the folder."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def run_cli(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", "cadai.cli", *args], cwd=ROOT,
                          capture_output=True, text=True, timeout=120)


class ApproveRootTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.folder = self.root / "project"
        self.folder.mkdir()
        (self.folder / "requirements.md").write_text("# Cover detail\n- 800 x 500\n", encoding="utf-8")
        self.config = self.root / "cadai.config.json"

    def test_it_writes_the_root_and_keeps_the_rest_of_the_config(self):
        self.config.write_text(json.dumps({"api": {"port": 8799}, "intake": {"limits": {"max_files": 5}}}),
                               encoding="utf-8")
        result = run_cli("approve-root", "--path", str(self.folder), "--label", "demo",
                         "--content", "synthetic", "--config", str(self.config))
        self.assertEqual(result.returncode, 0, result.stderr)
        document = json.loads(self.config.read_text(encoding="utf-8"))
        self.assertEqual(document["api"], {"port": 8799})
        self.assertEqual(document["intake"]["limits"], {"max_files": 5})
        self.assertEqual(document["intake"]["roots"], [{"label": "demo", "path": str(self.folder),
                                                        "content": "synthetic"}])
        self.assertTrue((self.config.parent / (self.config.name + ".bak")).is_file())

    def test_it_is_idempotent(self):
        for _ in range(2):
            result = run_cli("approve-root", "--path", str(self.folder), "--config", str(self.config))
            self.assertEqual(result.returncode, 0, result.stderr)
        document = json.loads(self.config.read_text(encoding="utf-8"))
        self.assertEqual(len(document["intake"]["roots"]), 1)

    def test_it_refuses_a_folder_that_is_not_there(self):
        result = run_cli("approve-root", "--path", str(self.root / "missing"), "--config", str(self.config))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("does not exist", result.stderr)
        self.assertFalse(self.config.exists())

    def test_it_refuses_a_filesystem_root(self):
        result = run_cli("approve-root", "--path", "/", "--config", str(self.config))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("refusing", result.stderr)

    def test_a_relative_path_is_refused(self):
        result = run_cli("approve-root", "--path", "demo/synthetic-project", "--config", str(self.config))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("absolute", result.stderr)


if __name__ == "__main__":
    unittest.main()
