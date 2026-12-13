"""V8i readiness: what is configured, and what stays unverified without the install."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from cadai import v8i
from cadai.config import load_config


def _config(**v8i_settings):
    return load_config(None, overrides={"backend": {"microstation_v8i": v8i_settings}})


class V8iReadyTest(unittest.TestCase):
    def test_unconfigured_says_which_three_values_are_missing(self):
        report = v8i.status(load_config(None))
        self.assertFalse(report["configured"])
        self.assertEqual(sorted(report["missing"]), ["exe", "mvba", "seed"])
        self.assertTrue(report["dgn_supported"])
        self.assertFalse(report["dgn_written_by_this_build"])

    def test_configured_files_are_reported_and_the_run_stays_unverified(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            exe, mvba, seed = root / "ustation.exe", root / "CadBridge.mvba", root / "seed2d.dgn"
            for path in (exe, mvba, seed):
                path.write_bytes(b"x")
            report = v8i.status(_config(exe=str(exe), mvba=str(mvba), seed=str(seed)))
            self.assertTrue(report["configured"])
            self.assertEqual(report["missing"], [])
            self.assertIn("unverified", report["state"])
            self.assertFalse(report["dgn_written_by_this_build"])

    def test_probe_lists_what_works_today_and_what_needs_the_install(self):
        report = v8i.probe(load_config(None))
        self.assertTrue(report["works_today"])
        self.assertTrue(report["needs_v8i"])
        self.assertIn("real DGN bytes", " ".join(report["unverified_here"]))
        self.assertTrue(any("seed" in line for line in report["works_today"]))


if __name__ == "__main__":
    unittest.main()
