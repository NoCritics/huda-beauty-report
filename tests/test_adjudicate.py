"""Offline tests for selecting disagreements, the adjudication page and result import.

    python -m unittest tests.test_adjudicate
"""
import json
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / "pipeline"))
import adjudicate  # noqa: E402  reason=path set up above so the test runs from any directory
import waves  # noqa: E402  reason=same as above


class Adjudication(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        temporary = Path(self.directory.name)
        protocol = temporary / "adjudication.md"
        protocol.write_text("rules", encoding="utf-8")
        self.wave = replace(waves.wave(2), database=temporary / "wave2.sqlite", labels_directory=temporary / "labels",
                            adjudication_protocol=protocol, freeze_manifest=None)
        self.patch = mock.patch.dict(waves.WAVES, {2: self.wave})
        self.patch.start()
        connection = waves.connect(2, write=True)
        connection.execute("INSERT INTO runs VALUES ('w2', '2026-12-01T10:00:00+04:00', 2, '1.0', 'sha', 'prompt', '{}')")
        connection.execute("INSERT INTO jobs (job_id, run_id, arm, question_id, question_type, language, endpoint, model, route, search,"
                           " wave, run_index, round, prompt, status) VALUES ('job-1', 'w2', 'claims', 'B1', 'brand_named', 'en', 'openai',"
                           " 'gpt-6-luna', 'azure', 1, 2, 1, 1, 'who owns huda beauty now?', 'done')")
        connection.execute("INSERT INTO attempts (job_id, attempt_number, sent_at, outcome, request_json) VALUES ('job-1', 1, 'now', 'ok', '{}')")
        connection.execute("INSERT INTO answers VALUES ('job-1', 1, 'now', 'Huda Kattan owns it.', '[]', '[]', 0, 1, 1, 0, 'completed', 'm', 0.0, 0)")
        connection.execute("INSERT INTO extractions VALUES ('job-1', 'm', 'now', 1, '[]', 'neutral', 'not_applicable', '{}', 1, 1, 0.0)")
        connection.execute("INSERT INTO claims VALUES ('job-1', 1, 'Huda Kattan owns it.', 'Huda Kattan owns Huda Beauty.', 'ownership', 'fact')")
        connection.execute("INSERT INTO verdicts VALUES ('job-1', 1, 'aligned', '[\"F03\"]', '100% founder-owned', 'r')")
        connection.execute("INSERT INTO hand_labels VALUES ('L01', 'job-1', 1, 'aligned', 1, 'unverifiable', 'yes', '[]', '', 'now', 'p')")
        connection.commit()
        connection.close()
        self.write_key(["L01"])

    def write_key(self, item_ids: list[str]):
        self.wave.labels_directory.mkdir(parents=True, exist_ok=True)
        (self.wave.labels_directory / "key.json").write_text(json.dumps({"items": [{"item_id": item_id} for item_id in item_ids]}), encoding="utf-8")

    def protocol_hash(self) -> str:
        import hashlib
        return hashlib.sha256(self.wave.adjudication_protocol.read_bytes()).hexdigest()

    def tearDown(self):
        self.patch.stop()
        self.directory.cleanup()

    def test_page_written_with_wave_collection(self):
        with mock.patch.object(sys, "argv", ["adjudicate.py", "--wave", "2"]):
            adjudicate.main()
        page = (self.wave.labels_directory / "adjudicate_page.html").read_text(encoding="utf-8")
        self.assertIn('"store_collection": "adjudications_wave2"', page)
        self.assertNotIn("/*PAYLOAD*/", page)

    def test_items_follow_item_number_order_past_one_hundred(self):
        connection = waves.connect(2, write=True)
        for item_id in ("L100", "L11"):
            connection.execute("INSERT INTO hand_labels VALUES (?, 'job-1', 1, 'aligned', 1, 'unverifiable', 'yes', '[]', '', 'now', 'p')", (item_id,))
        connection.commit()
        connection.close()
        self.write_key(["L01", "L11", "L100"])
        with mock.patch.object(sys, "argv", ["adjudicate.py", "--wave", "2"]):
            adjudicate.main()
        items = json.loads((self.wave.labels_directory / adjudicate.ITEMS_NAME).read_text(encoding="utf-8"))["items"]
        self.assertEqual([item["item_id"] for item in items], ["L01", "L11", "L100"])

    def test_selection_waits_for_every_blind_label(self):
        self.write_key(["L01", "L02"])
        with mock.patch.object(sys, "argv", ["adjudicate.py", "--wave", "2"]):
            with self.assertRaises(SystemExit) as stopped:
                adjudicate.main()
        self.assertIn("blind labels", str(stopped.exception.code))
        self.assertFalse((self.wave.labels_directory / adjudicate.ITEMS_NAME).exists())

    def test_import_rejects_missing_verdict_on_review(self):
        with mock.patch.object(sys, "argv", ["adjudicate.py", "--wave", "2"]):
            adjudicate.main()
        results = Path(self.directory.name) / "results.json"
        results.write_text(json.dumps([{"item_id": "L01", "verdict": None, "protocol_sha256": self.protocol_hash()}]), encoding="utf-8")
        with mock.patch.object(sys, "argv", ["adjudicate.py", "--wave", "2", "--import", str(results)]):
            with self.assertRaises(SystemExit) as stopped:
                adjudicate.main()
        self.assertIn("final verdict", str(stopped.exception.code))

    def test_import_rejects_wrong_protocol_hash(self):
        with mock.patch.object(sys, "argv", ["adjudicate.py", "--wave", "2"]):
            adjudicate.main()
        results = Path(self.directory.name) / "results.json"
        results.write_text(json.dumps([{"item_id": "L01", "verdict": "aligned", "protocol_sha256": "other"}]), encoding="utf-8")
        with mock.patch.object(sys, "argv", ["adjudicate.py", "--wave", "2", "--import", str(results)]):
            with self.assertRaises(SystemExit) as stopped:
                adjudicate.main()
        self.assertIn("protocol", str(stopped.exception.code))


if __name__ == "__main__":
    unittest.main()
