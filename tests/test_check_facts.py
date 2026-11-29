"""Offline tests for the fact sheet checker: each fact is verified against its own capture.

    python -m unittest tests.test_check_facts
"""
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / "pipeline"))
import check_facts  # noqa: E402  reason=path set up above so the test runs from any directory
import waves  # noqa: E402  reason=same as above

URL = "https://example.com/page"


class OwnCapture(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.directory.name)
        for name, text in (("old.json", "the price is AED 185.00"), ("new.json", "the price is AED 199.00")):
            (self.root / name).write_text(json.dumps({"results": [{"url": URL, "text": text}]}), encoding="utf-8")

    def tearDown(self):
        self.directory.cleanup()

    def test_quote_checked_against_own_capture(self):
        fact = {"id": "F12", "source_url": URL, "quote": "AED 199.00"}
        self.assertIsNone(check_facts.check_fact({**fact, "captures": [self.capture("new.json")]}, self.root, None, self.root))
        self.assertIsNotNone(check_facts.check_fact({**fact, "captures": [self.capture("old.json")]}, self.root, None, self.root))

    def capture(self, name: str, digest: str | None = None) -> dict:
        return {"path": name, "sha256": digest or hashlib.sha256((self.root / name).read_bytes()).hexdigest()}

    def test_text_capture_hash_mismatch_fails(self):
        fact = {"id": "F12", "source_url": URL, "quote": "AED 199.00", "captures": [self.capture("new.json", self.capture("old.json")["sha256"])]}
        self.assertIsNotNone(check_facts.check_fact(fact, self.root, None, self.root))

    def test_capture_outside_the_wave_folder_fails(self):
        wave_folder = self.root / "wave2"
        wave_folder.mkdir()
        fact = {"id": "F12", "source_url": URL, "quote": "AED 199.00", "captures": [self.capture("new.json")]}
        self.assertIsNotNone(check_facts.check_fact(fact, self.root, None, wave_folder))

    def test_fact_without_capture_fails_when_captures_are_required(self):
        self.assertIsNotNone(check_facts.check_fact({"id": "F12", "source_url": URL, "quote": "AED 199.00"}, self.root, None, self.root))

    def test_screenshot_hash_mismatch_fails(self):
        image = self.root / "shot.png"
        image.write_bytes(b"pixels")
        fact = {"id": "F17", "source_type": "screenshot"}
        self.assertIsNone(check_facts.check_fact({**fact, "captures": [self.capture("shot.png")]}, self.root, None, self.root))
        self.assertIsNotNone(check_facts.check_fact({**fact, "captures": [self.capture("shot.png", hashlib.sha256(b"other").hexdigest())]}, self.root, None, self.root))

    def test_every_screenshot_of_a_fact_is_hashed(self):
        for name, pixels in (("first.png", b"one"), ("second.png", b"two")):
            (self.root / name).write_bytes(pixels)
        fact = {"id": "F17", "source_type": "screenshot"}
        both = [self.capture("first.png"), self.capture("second.png")]
        self.assertIsNone(check_facts.check_fact({**fact, "captures": both}, self.root, None, self.root))
        tampered = [self.capture("first.png"), self.capture("second.png", hashlib.sha256(b"other").hexdigest())]
        self.assertIsNotNone(check_facts.check_fact({**fact, "captures": tampered}, self.root, None, self.root))

    def test_empty_capture_list_fails(self):
        self.assertIsNotNone(check_facts.check_fact({"id": "F17", "source_type": "screenshot", "captures": []}, self.root, None, self.root))

    @unittest.skipUnless((waves.wave(1).sources_directory / "screenshots").is_dir(), "the screenshots are not published")
    def test_wave_one_check_unchanged(self):
        with mock.patch.object(sys, "argv", ["check_facts.py", "--wave", "1"]), mock.patch("builtins.print") as printed:
            with self.assertRaises(SystemExit) as stopped:
                check_facts.main()
        self.assertEqual(stopped.exception.code, 0)
        self.assertIn("19 of 19 quotes verified", [call.args[0] for call in printed.call_args_list])


if __name__ == "__main__":
    unittest.main()
