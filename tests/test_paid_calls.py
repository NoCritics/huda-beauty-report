"""Offline tests for the paid-call reservation: one send per job, held after a crash, retried only when not billed.

    python -m unittest tests.test_paid_calls
"""
import sqlite3
import sys
import tempfile
import threading
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import anthropic
import httpx

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / "pipeline"))
import extract  # noqa: E402  reason=path set up above so the test runs from any directory
import paid_calls  # noqa: E402  reason=same as above
import verify  # noqa: E402  reason=same as above
import waves  # noqa: E402  reason=same as above

SCHEMA = (ROOT / "pipeline" / "schema.sql").read_text(encoding="utf-8")


def status_error(error_class, status: int):
    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    return error_class("refused", response=httpx.Response(status, request=request), body=None)


class Reservation(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.path = Path(self.directory.name) / "test.sqlite"
        connection = sqlite3.connect(self.path)
        connection.executescript(SCHEMA)
        connection.close()

    def tearDown(self):
        self.directory.cleanup()

    def test_two_workers_one_send(self):
        results = []
        barrier = threading.Barrier(2)

        def worker():
            connection = sqlite3.connect(self.path, timeout=10)
            barrier.wait()
            results.append(paid_calls.reserve(connection, "extract", "job-1"))
            connection.close()

        threads = [threading.Thread(target=worker) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(sorted(results), [False, True])

    def test_closed_ok_call_is_never_reserved_again(self):
        connection = sqlite3.connect(self.path)
        self.assertTrue(paid_calls.reserve(connection, "judge", "job-1"))
        with connection:
            paid_calls.close(connection, "judge", "job-1", "ok")
        self.assertFalse(paid_calls.reserve(connection, "judge", "job-1"))

    def test_redo_replaces_only_the_result_it_saw(self):
        first, second = sqlite3.connect(self.path), sqlite3.connect(self.path)
        self.assertTrue(paid_calls.reserve(first, "judge", "job-1"))
        with first:
            paid_calls.close(first, "judge", "job-1", "ok")
        seen = first.execute("SELECT closed_at FROM paid_calls WHERE job_id = 'job-1'").fetchone()[0]
        self.assertTrue(paid_calls.reserve(first, "judge", "job-1", redo_after=seen))
        with first:
            paid_calls.close(first, "judge", "job-1", "ok")
        self.assertFalse(paid_calls.reserve(second, "judge", "job-1", redo_after=seen))

    def test_rate_limit_is_not_billed_and_retried(self):
        connection = sqlite3.connect(self.path)
        calls = []

        def call():
            calls.append(1)
            if len(calls) == 1:
                raise status_error(anthropic.RateLimitError, 429)
            return "response"

        with mock.patch.object(paid_calls.time, "sleep"):
            self.assertEqual(paid_calls.send(connection, "extract", "job-1", call), "response")
        self.assertEqual(len(calls), 2)
        self.assertIsNone(connection.execute("SELECT closed_at FROM paid_calls WHERE job_id = 'job-1'").fetchone()[0])

    def test_server_error_is_held_not_retried(self):
        connection = sqlite3.connect(self.path)
        calls = []

        def call():
            calls.append(1)
            raise status_error(anthropic.InternalServerError, 500)

        self.assertIsNone(paid_calls.send(connection, "extract", "job-1", call))
        self.assertEqual(len(calls), 1)
        self.assertEqual(connection.execute("SELECT outcome FROM paid_calls WHERE job_id = 'job-1'").fetchone()[0], "unknown")
        self.assertIsNone(paid_calls.send(connection, "extract", "job-1", call))
        self.assertEqual(len(calls), 1)


class CountingClient:
    def __init__(self, *args, **kwargs):
        self.calls = 0
        self.messages = self

    def parse(self, **kwargs):
        self.calls += 1
        raise AssertionError("a held call was sent again")


class RestartHoldsUnfinishedCall(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        temporary = Path(self.directory.name)
        self.wave = replace(waves.wave(2), database=temporary / "wave2.sqlite", freeze_manifest=None)
        connection = waves.sqlite3.connect(self.wave.database)
        connection.executescript(SCHEMA)
        connection.execute("INSERT INTO runs VALUES ('w2-test', '2026-12-01T10:00:00+04:00', 2, '1.0', 'sha', 'prompt', '{}')")
        connection.execute("INSERT INTO jobs (job_id, run_id, arm, question_id, question_type, language, endpoint, model, route,"
                           " search, wave, run_index, round, prompt, status) VALUES ('claims:B1:en:openai:w2:r1', 'w2-test', 'claims',"
                           " 'B1', 'brand_named', 'en', 'openai', 'gpt-6-luna', 'azure', 1, 2, 1, 1, 'who owns huda beauty now?', 'done')")
        connection.execute("INSERT INTO attempts (job_id, attempt_number, sent_at, outcome, request_json) VALUES"
                           " ('claims:B1:en:openai:w2:r1', 1, 'now', 'ok', '{}')")
        connection.execute("INSERT INTO answers VALUES ('claims:B1:en:openai:w2:r1', 1, 'now', 'Huda Kattan owns Huda Beauty.',"
                           " '[]', '[]', 0, 1, 1, 0, 'completed', 'gpt-6-luna', 0.0, 0)")
        connection.execute("INSERT INTO extractions VALUES ('claims:B1:en:openai:w2:r1', 'm', 'now', 1, '[]', 'neutral',"
                           " 'not_applicable', '{}', 1, 1, 0.0)")
        connection.execute("INSERT INTO claims VALUES ('claims:B1:en:openai:w2:r1', 1, 'Huda Kattan owns Huda Beauty.',"
                           " 'Huda Kattan owns Huda Beauty.', 'ownership', 'fact')")
        connection.commit()
        connection.close()
        self.patches = [mock.patch.dict(waves.WAVES, {2: self.wave})]
        for patch in self.patches:
            patch.start()

    def tearDown(self):
        for patch in self.patches:
            patch.stop()
        self.directory.cleanup()

    def open_reservation(self, stage: str):
        connection = waves.sqlite3.connect(self.wave.database)
        if stage == "extract":
            connection.execute("DELETE FROM claims")
            connection.execute("DELETE FROM extractions")
        connection.execute("INSERT INTO paid_calls VALUES (?, 'claims:B1:en:openai:w2:r1', 'earlier', NULL, NULL)", (stage,))
        connection.commit()
        connection.close()

    def test_extractor_restart_sends_nothing(self):
        self.open_reservation("extract")
        client = CountingClient()
        with mock.patch.object(sys, "argv", ["extract.py", "--wave", "2", "--budget", "1"]), \
                mock.patch.object(extract, "read_key", lambda name: "fake"), \
                mock.patch.object(extract.anthropic, "Anthropic", lambda **kwargs: client):
            with self.assertRaises(SystemExit) as stopped:
                extract.main()
        self.assertIn("held", str(stopped.exception.code))
        self.assertEqual(client.calls, 0)

    def test_judge_restart_sends_nothing(self):
        self.open_reservation("judge")
        client = CountingClient()
        with mock.patch.object(sys, "argv", ["verify.py", "--wave", "2", "--budget", "1"]), \
                mock.patch.object(verify, "read_key", lambda name: "fake"), \
                mock.patch.object(verify.anthropic, "Anthropic", lambda **kwargs: client):
            with self.assertRaises(SystemExit) as stopped:
                verify.main()
        self.assertIn("held", str(stopped.exception.code))
        self.assertEqual(client.calls, 0)

    def test_extraction_cost_accumulates_over_redo(self):
        connection = waves.connect(2, write=True)
        connection.execute("DELETE FROM claims")
        connection.execute("DELETE FROM extractions")
        connection.commit()
        parsed = extract.Extraction(brands=[], claims=[], stance="neutral", control_response="not_applicable")
        response = SimpleNamespace(usage=SimpleNamespace(input_tokens=1_000_000, output_tokens=0), parsed_output=parsed,
                                   stop_reason="end_turn", to_json=lambda: "{}")
        client = SimpleNamespace(messages=SimpleNamespace(parse=lambda **kwargs: response))
        job_id = "claims:B1:en:openai:w2:r1"
        extract.extract_one(client, connection, job_id, "q", "brand_named", "Huda Kattan owns Huda Beauty.")
        seen = connection.execute("SELECT closed_at FROM paid_calls WHERE job_id = ?", (job_id,)).fetchone()[0]
        extract.extract_one(client, connection, job_id, "q", "brand_named", "Huda Kattan owns Huda Beauty.", redo_after=seen)
        stored = connection.execute("SELECT cost_usd_estimate FROM extractions WHERE job_id = ?", (job_id,)).fetchone()[0]
        self.assertAlmostEqual(stored, 2 * extract.INPUT_PRICE_PER_MILLION)

    def test_redo_refused_after_judging(self):
        connection = waves.connect(2, write=True)
        connection.execute("INSERT INTO verdict_calls VALUES ('claims:B1:en:openai:w2:r1', 'm', 'sha', 'now', 1, '[]', '{}', 1, 1, 0.0)")
        connection.commit()
        client = CountingClient()
        with mock.patch.object(sys, "argv", ["extract.py", "--wave", "2", "--budget", "1", "--only", "claims:B1:en:openai:w2:r1", "--redo"]), \
                mock.patch.object(extract, "read_key", lambda name: "fake"), \
                mock.patch.object(extract.anthropic, "Anthropic", lambda **kwargs: client):
            with self.assertRaises(SystemExit) as stopped:
                extract.main()
        self.assertIn("judged", str(stopped.exception.code))
        self.assertEqual(client.calls, 0)


if __name__ == "__main__":
    unittest.main()
