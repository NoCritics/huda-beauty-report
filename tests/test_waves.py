"""Offline tests for the waves table and the wave 1 lock.

    python -m unittest tests.test_waves
"""
import asyncio
import hashlib
import os
import sqlite3
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / "pipeline"))
import adjudicate  # noqa: E402  reason=path set up above so the test runs from any directory
import canonicalise  # noqa: E402  reason=same as above
import collect  # noqa: E402  reason=same as above
import extract  # noqa: E402  reason=same as above
import label_sample  # noqa: E402  reason=same as above
import verify  # noqa: E402  reason=same as above
import waves  # noqa: E402  reason=same as above


def wave_one_fingerprint() -> dict[str, str]:
    paths = [ROOT / "data" / "runs.sqlite", *sorted((ROOT / "data" / "labels").rglob("*"))]
    return {str(path): hashlib.sha256(path.read_bytes()).hexdigest() for path in paths if path.is_file()}


def key_must_not_be_read(name: str) -> str:
    raise AssertionError(f"read_key({name!r}) called for wave 1")


class WavesTable(unittest.TestCase):
    def test_unknown_wave_raises(self):
        with self.assertRaises(KeyError):
            waves.wave(3)

    def test_wave_one_read_connection_cannot_write(self):
        connection = waves.connect(1, write=False)
        with self.assertRaises(sqlite3.OperationalError):
            connection.execute("INSERT INTO runs VALUES ('x','x',1,'x','x','x','{}')")

    @unittest.skipUnless((waves.wave(1).sources_directory / "screenshots").is_dir(),
                         "the files are locked read-only only in the original working copy, not in a git clone")
    def test_wave_one_evidence_is_read_only_on_disk(self):
        evidence = [waves.wave(1).database, waves.wave(1).facts, *waves.wave(1).sources_directory.rglob("*"), *waves.wave(1).labels_directory.rglob("*")]
        writable = [str(path) for path in evidence if path.is_file() and os.access(path, os.W_OK)]
        self.assertEqual(writable, [])

    def test_every_writer_refuses_wave_one(self):
        before = wave_one_fingerprint()
        runs = {
            "collect": (lambda: asyncio.run(collect.main()), ["collect.py", "--wave", "1", "--budget", "1"]),
            "extract": (extract.main, ["extract.py", "--wave", "1", "--budget", "1"]),
            "verify": (verify.main, ["verify.py", "--wave", "1", "--budget", "1"]),
            "canonicalise": (canonicalise.main, ["canonicalise.py", "--wave", "1"]),
            "label_sample draw": (label_sample.main, ["label_sample.py", "--wave", "1"]),
            "label_sample import": (label_sample.main, ["label_sample.py", "--wave", "1", "--import", "labels.json"]),
            "adjudicate select": (adjudicate.main, ["adjudicate.py", "--wave", "1"]),
            "adjudicate import": (adjudicate.main, ["adjudicate.py", "--wave", "1", "--import", "results.json"]),
        }
        for name, (run, argv) in runs.items():
            with self.subTest(name), mock.patch.object(sys, "argv", argv), \
                    mock.patch.object(collect, "read_key", key_must_not_be_read), \
                    mock.patch.object(extract, "read_key", key_must_not_be_read), \
                    mock.patch.object(verify, "read_key", key_must_not_be_read):
                with self.assertRaises(SystemExit) as stopped:
                    run()
                self.assertIn("read-only", str(stopped.exception.code))
        self.assertEqual(wave_one_fingerprint(), before)


if __name__ == "__main__":
    unittest.main()
