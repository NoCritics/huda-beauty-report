"""Offline tests for the freeze manifest: every wave 2 stage stops before sending or writing if a frozen file changed.

    python -m unittest tests.test_freeze
"""
import asyncio
import json
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))
import adjudicate  # noqa: E402  reason=path set up above so the test runs from any directory
import canonicalise  # noqa: E402  reason=same as above
import check_facts  # noqa: E402  reason=same as above
import dashboard_export  # noqa: E402  reason=same as above
import collect  # noqa: E402  reason=same as above
import extract  # noqa: E402  reason=same as above
import freeze  # noqa: E402  reason=same as above
import label_sample  # noqa: E402  reason=same as above
import run_analysis  # noqa: E402  reason=same as above
import verify  # noqa: E402  reason=same as above
import waves  # noqa: E402  reason=same as above


def no_send(*args, **kwargs):
    raise AssertionError("a client was built after a failed freeze check")


class Freeze(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        temporary = Path(self.directory.name)
        self.wave = replace(waves.wave(2), database=temporary / "wave2.sqlite", freeze_manifest=temporary / "freeze.json",
                            labels_directory=temporary / "labels", export_directory=temporary / "export")
        self.patch = mock.patch.dict(waves.WAVES, {2: self.wave})
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.directory.cleanup()

    def test_manifest_round_trip(self):
        manifest = freeze.write_manifest(2)
        self.assertEqual(sorted(manifest["files"]), sorted(freeze.FROZEN_FILES))
        self.assertEqual(freeze.changed_files(2), [])

    def test_manifest_missing_a_name_blocks(self):
        freeze.write_manifest(2)
        manifest = json.loads(self.wave.freeze_manifest.read_text(encoding="utf-8"))
        del manifest["files"]["facts-v2.yaml"]
        self.wave.freeze_manifest.write_text(json.dumps(manifest), encoding="utf-8")
        self.assertTrue(any("facts-v2.yaml" in entry for entry in freeze.changed_files(2)))

    def test_missing_manifest_blocks(self):
        self.assertEqual(freeze.changed_files(2), ["<manifest missing>"])

    def test_stage_refuses_changed_manifest(self):
        freeze.write_manifest(2)
        manifest = json.loads(self.wave.freeze_manifest.read_text(encoding="utf-8"))
        manifest["files"]["facts-v2.yaml"] = "0" * 64
        self.wave.freeze_manifest.write_text(json.dumps(manifest), encoding="utf-8")
        stages = {
            "collect": (lambda: asyncio.run(collect.main()), ["collect.py", "--wave", "2", "--budget", "1"]),
            "extract": (extract.main, ["extract.py", "--wave", "2", "--budget", "1"]),
            "canonicalise": (canonicalise.main, ["canonicalise.py", "--wave", "2"]),
            "verify": (verify.main, ["verify.py", "--wave", "2", "--budget", "1"]),
            "label_sample": (label_sample.main, ["label_sample.py", "--wave", "2"]),
            "adjudicate": (adjudicate.main, ["adjudicate.py", "--wave", "2"]),
            "run_analysis": (run_analysis.main, ["run_analysis.py", "--wave", "2"]),
            "check_facts": (check_facts.main, ["check_facts.py", "--wave", "2"]),
            "dashboard_export": (dashboard_export.main, ["dashboard_export.py", "--wave", "2"]),
        }
        for name, (run, argv) in stages.items():
            with self.subTest(name), mock.patch.object(sys, "argv", argv), \
                    mock.patch.object(collect.httpx, "AsyncClient", no_send), \
                    mock.patch.object(extract.anthropic, "Anthropic", no_send), \
                    mock.patch.object(verify.anthropic, "Anthropic", no_send):
                with self.assertRaises(SystemExit) as stopped:
                    run()
                self.assertIn("facts-v2.yaml", str(stopped.exception.code))
        self.assertFalse(self.wave.database.exists())
        self.assertFalse(self.wave.labels_directory.exists())
        self.assertFalse(self.wave.export_directory.exists())


if __name__ == "__main__":
    unittest.main()
