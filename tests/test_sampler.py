"""Offline tests for the wave 2 sample draw, the labelling page and label import.

    python -m unittest tests.test_sampler
"""
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from dataclasses import replace
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / "pipeline"))
import label_sample  # noqa: E402  reason=path set up above so the test runs from any directory
import waves  # noqa: E402  reason=same as above

SCHEMA = (ROOT / "pipeline" / "schema.sql").read_text(encoding="utf-8")
STRATA = ("contradicts", "partly_aligned_silence", "partly_aligned_other", "aligned", "unverifiable")


def rows(verdict: str, count: int, reason: str = "r", valid: bool = True, prefix: str = "job") -> list:
    return [label_sample.ClaimRow(f"{prefix}-{verdict}-{number:03d}", 1, verdict, reason, valid) for number in range(count)]


class DrawSample(unittest.TestCase):
    def test_reproduces_wave_one_sample(self):
        connection = waves.connect(1, write=False)
        frame = [label_sample.ClaimRow(job_id, claim_index, verdict, reason, True) for job_id, claim_index, verdict, reason in connection.execute(
            "SELECT v.job_id, v.claim_index, v.verdict, v.reason FROM verdicts v JOIN claims c USING (job_id, claim_index)"
            " JOIN jobs j USING (job_id) WHERE j.wave = 1 AND c.kind = 'fact' ORDER BY v.job_id, v.claim_index")]
        key = json.loads((waves.wave(1).labels_directory / "key.json").read_text(encoding="utf-8"))["items"]
        drawn = label_sample.draw_sample(frame, label_sample.TARGETS, 20261124)
        self.assertEqual([(pick.job_id, pick.claim_index, pick.stratum) for pick in drawn],
                         [(entry["job_id"], entry["claim_index"], entry["stratum"]) for entry in key])

    def test_census_strata_taken_whole(self):
        drawn = label_sample.draw_sample(rows("contradicts", 25), label_sample.TARGETS, 1)
        self.assertEqual(len(drawn), 25)
        self.assertTrue(all(pick.census for pick in drawn))

    def test_small_stratum_taken_whole(self):
        drawn = label_sample.draw_sample(rows("aligned", 5) + rows("unverifiable", 30), label_sample.TARGETS, 1)
        aligned = [pick for pick in drawn if pick.stratum == "aligned"]
        self.assertEqual(len(aligned), 5)
        self.assertTrue(all(pick.census for pick in aligned))
        self.assertEqual(sum(pick.stratum == "unverifiable" for pick in drawn), 16)

    def test_flagged_rows_are_dropped(self):
        drawn = label_sample.draw_sample(rows("contradicts", 3) + rows("contradicts", 2, valid=False, prefix="flagged"), label_sample.TARGETS, 1)
        self.assertEqual(len(drawn), 3)
        self.assertFalse(any(pick.job_id.startswith("flagged") for pick in drawn))

    def test_same_seed_same_sample(self):
        frame = rows("aligned", 40) + rows("unverifiable", 40)
        self.assertEqual(label_sample.draw_sample(frame, label_sample.TARGETS, 7), label_sample.draw_sample(frame, label_sample.TARGETS, 7))

    def test_page_payload_escapes_script_end(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            template = Path(directory) / "template.html"
            template.write_text('<script type="application/json" id="payload">/*PAYLOAD*/</script>', encoding="utf-8")
            output = Path(directory) / "page.html"
            label_sample.write_page(template, {"text": "an answer with </script> inside"}, output)
            page = output.read_text(encoding="utf-8")
        self.assertEqual(page.count("</script>"), 1)
        self.assertIn("<\\/script>", page)


class DrawOnDatabase(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        temporary = Path(self.directory.name)
        protocol = temporary / "protocol.md"
        protocol.write_text("rules", encoding="utf-8")
        self.wave = replace(waves.wave(2), database=temporary / "wave2.sqlite", labels_directory=temporary / "labels",
                            labelling_protocol=protocol, freeze_manifest=None)
        self.patch = mock.patch.dict(waves.WAVES, {2: self.wave})
        self.patch.start()
        self.connection = waves.connect(2, write=True)
        self.connection.execute("INSERT INTO runs VALUES ('w2', '2026-12-01T10:00:00+04:00', 2, '1.0', 'sha', 'prompt', '{}')")

    def tearDown(self):
        self.connection.close()
        self.patch.stop()
        self.directory.cleanup()

    def add_claim(self, job_id: str, valid: int, verdict: str | None):
        self.connection.execute("INSERT OR IGNORE INTO jobs (job_id, run_id, arm, question_id, question_type, language, endpoint, model,"
                                " route, search, wave, run_index, round, prompt, status) VALUES (?, 'w2', 'claims', 'B1', 'brand_named',"
                                " 'en', 'openai', 'gpt-6-luna', 'azure', 1, 2, 1, 1, 'who owns huda beauty now?', 'done')", (job_id,))
        self.connection.execute("INSERT OR IGNORE INTO attempts (attempt_id, job_id, attempt_number, sent_at, outcome, request_json)"
                                " VALUES (NULL, ?, 1, 'now', 'ok', '{}')", (job_id,))
        self.connection.execute("INSERT OR IGNORE INTO answers VALUES (?, 1, 'now', 'Huda Kattan owns it. </script>', '[]', '[]', 0, 1, 1, 0,"
                                " 'completed', 'm', 0.0, 0)", (job_id,))
        self.connection.execute("INSERT INTO extractions VALUES (?, 'm', 'now', ?, '[]', 'neutral', 'not_applicable', '{}', 1, 1, 0.0)", (job_id, valid))
        self.connection.execute("INSERT INTO claims VALUES (?, 1, 'Huda Kattan owns it.', 'Huda Kattan owns Huda Beauty.', 'ownership', 'fact')", (job_id,))
        if verdict:
            self.connection.execute("INSERT INTO verdicts VALUES (?, 1, ?, '[]', '', 'r')", (job_id, verdict))
        self.connection.commit()

    def draw(self, *extra: str) -> str:
        output = io.StringIO()
        with redirect_stdout(output), mock.patch.object(sys, "argv", ["label_sample.py", "--wave", "2", *extra]):
            label_sample.main()
        return output.getvalue()

    def test_page_shows_gaps_inside_the_item_card(self):
        self.add_claim("valid-answer", 1, "contradicts")
        self.draw()
        page = (self.wave.labels_directory / "label_page.html").read_text(encoding="utf-8")
        self.assertLess(page.index('id="gaps-card"'), page.index("<legend>Verdict against the sheet</legend>"))
        self.assertIn("element('gaps-card')", page)

    def test_flagged_extractions_are_excluded(self):
        self.add_claim("valid-answer", 1, "contradicts")
        self.add_claim("flagged-answer", 0, "contradicts")
        self.draw()
        items = json.loads((self.wave.labels_directory / "items.json").read_text(encoding="utf-8"))["items"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["answer"], "Huda Kattan owns it. </script>")
        self.assertTrue((self.wave.labels_directory / "label_page.html").is_file())

    def test_missing_verdict_stops_draw(self):
        self.add_claim("judged", 1, "aligned")
        self.add_claim("not-judged", 1, None)
        with self.assertRaises(SystemExit) as stopped:
            self.draw()
        self.assertIn("no verdict", str(stopped.exception.code))
        self.assertFalse((self.wave.labels_directory / "key.json").exists())

    def test_flagged_judge_call_without_a_named_claim_stops_draw(self):
        self.add_claim("judged", 1, "aligned")
        self.connection.execute("INSERT INTO verdict_calls VALUES ('judged', 'm', 'sha', 'now', 0,"
                                " '[\"verdicts cover claims [1, 2], expected [1]\"]', '{}', 1, 1, 0.0)")
        self.connection.commit()
        with self.assertRaises(SystemExit) as stopped:
            self.draw()
        self.assertIn("flagged judge", str(stopped.exception.code))

    def test_only_the_claim_a_flagged_judge_call_names_is_left_out(self):
        self.add_claim("judged", 1, "aligned")
        self.connection.execute("INSERT INTO claims VALUES ('judged', 3, 'It costs AED 99.', 'It costs AED 99.', 'price', 'fact')")
        self.connection.execute("INSERT INTO verdicts VALUES ('judged', 3, 'contradicts', '[]', '', 'r')")
        self.connection.execute("INSERT INTO verdict_calls VALUES ('judged', 'm', 'sha', 'now', 0,"
                                " '[\"claim 3: evidence quote not in cited facts: x\"]', '{}', 1, 1, 0.0)")
        self.connection.commit()
        self.draw()
        key = json.loads((self.wave.labels_directory / "key.json").read_text(encoding="utf-8"))
        self.assertEqual([(entry["job_id"], entry["claim_index"]) for entry in key["items"]], [("judged", 1)])
        self.assertEqual(key["frame"], 1)
        self.assertEqual(key["left_out_by_judge_flag"], [["judged", 3]])

    def test_unextracted_answer_stops_draw(self):
        self.add_claim("judged", 1, "aligned")
        self.connection.execute("DELETE FROM claims WHERE job_id = 'judged'")
        self.connection.execute("DELETE FROM extractions WHERE job_id = 'judged'")
        self.add_claim("other", 1, "aligned")
        with self.assertRaises(SystemExit) as stopped:
            self.draw()
        self.assertIn("not extracted", str(stopped.exception.code))

    def test_unfinished_job_stops_draw(self):
        self.add_claim("judged", 1, "aligned")
        self.connection.execute("UPDATE jobs SET status = 'unknown' WHERE job_id = 'judged'")
        self.connection.commit()
        with self.assertRaises(SystemExit) as stopped:
            self.draw()
        self.assertIn("not finished", str(stopped.exception.code))

    def test_census_over_sixty_stops_and_asks(self):
        for number in range(61):
            self.add_claim(f"answer-{number:02d}", 1, "contradicts")
        with self.assertRaises(SystemExit) as stopped:
            self.draw()
        self.assertIn("ask the user", str(stopped.exception.code))

    def test_census_over_sixty_draws_when_the_user_approved_that_many_items(self):
        for number in range(61):
            self.add_claim(f"answer-{number:02d}", 1, "contradicts")
        with self.assertRaises(SystemExit):
            self.draw("--items-approved", "60")
        self.assertIn("61 items", self.draw("--items-approved", "61"))
        key = json.loads((self.wave.labels_directory / "key.json").read_text(encoding="utf-8"))
        self.assertEqual(key["items_approved_by_user"], 61)

    def test_sampler_output_has_no_strata(self):
        self.add_claim("first", 1, "contradicts")
        self.add_claim("second", 1, "aligned")
        printed = self.draw()
        for name in STRATA:
            self.assertNotIn(name, printed)
        self.assertIn("2 items", printed)

    def test_import_rejects_wrong_protocol_hash(self):
        self.add_claim("first", 1, "contradicts")
        self.draw()
        labels = Path(self.directory.name) / "labels.json"
        labels.write_text(json.dumps([{"item_id": "L01", "verdict": "aligned", "extraction": "yes", "protocol_sha256": "other"}]), encoding="utf-8")
        with mock.patch.object(sys, "argv", ["label_sample.py", "--wave", "2", "--import", str(labels)]):
            with self.assertRaises(SystemExit) as stopped:
                label_sample.main()
        self.assertIn("protocol", str(stopped.exception.code))


if __name__ == "__main__":
    unittest.main()
