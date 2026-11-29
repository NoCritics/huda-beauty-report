"""Offline tests for search parity: no endpoint is capped, and a rejected or failed search is not a search.

    python -m unittest tests.test_endpoints
"""
import asyncio
import datetime
import hashlib
import json
import sqlite3
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

import yaml

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))
import collect  # noqa: E402  reason=path set up above so the test runs from any directory
import freeze  # noqa: E402  reason=same as above
import waves  # noqa: E402  reason=same as above
from endpoints import ENDPOINTS, build_request, parse_response  # noqa: E402  reason=same as above

ANTHROPIC_REJECTED = {
    "model": "claude-haiku-5-5", "stop_reason": "end_turn",
    "content": [
        {"type": "server_tool_use", "id": "a", "name": "web_search", "input": {"params": {"query": "x"}}},
        {"type": "web_search_tool_result", "tool_use_id": "a", "content": {"type": "web_search_tool_result_error", "error_code": "invalid_tool_input"}},
        {"type": "text", "text": "From memory: Huda Beauty is Dubai-based."},
    ],
    "usage": {"input_tokens": 10, "output_tokens": 5, "server_tool_use": {"web_search_requests": 0}},
}


def openai_with_searches(*statuses: str) -> dict:
    return {"status": "completed", "model": "gpt-6-luna",
            "output": [{"type": "web_search_call", "status": status, "action": {"sources": []}} for status in statuses]
                      + [{"type": "message", "content": [{"type": "output_text", "text": "Answer.", "annotations": []}]}],
            "usage": {"input_tokens": 10, "output_tokens": 5, "output_tokens_details": {"reasoning_tokens": 0}}}


class SearchParity(unittest.TestCase):
    def test_no_endpoint_caps_searches(self):
        for name, endpoint in ENDPOINTS.items():
            with self.subTest(name):
                _, _, body = build_request(endpoint, "system", "question", True, "key")
                text = json.dumps(body)
                self.assertNotIn("max_uses", text)
                self.assertNotIn("max_tool_calls", text)

    def test_anthropic_rejected_searches_are_counted_not_searched(self):
        answer = parse_response(ENDPOINTS["anthropic"], ANTHROPIC_REJECTED)
        self.assertEqual(answer.search_errors, 1)
        self.assertEqual(answer.search_count, 0)

    def test_openai_failed_search_is_not_a_search(self):
        mixed = parse_response(ENDPOINTS["openai"], openai_with_searches("failed", "completed"))
        self.assertEqual((mixed.search_errors, mixed.search_count), (1, 1))
        failed_only = parse_response(ENDPOINTS["openai"], openai_with_searches("failed"))
        self.assertEqual((failed_only.search_errors, failed_only.search_count), (1, 0))

    def test_google_search_errors_unknown(self):
        answer = parse_response(ENDPOINTS["google"], {"candidates": [{"content": {"parts": [{"text": "Answer."}]}, "finishReason": "STOP"}]})
        self.assertIsNone(answer.search_errors)


class PilotGate(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        temporary = Path(self.directory.name)
        manifest = temporary / "freeze.json"
        self.wave = replace(waves.wave(2), database=temporary / "wave2.sqlite", freeze_manifest=manifest)
        self.patch = mock.patch.dict(waves.WAVES, {2: self.wave})
        self.patch.start()
        freeze.write_manifest(2)
        self.digest = hashlib.sha256(manifest.read_bytes()).hexdigest()
        questions = yaml.safe_load(collect.QUESTIONS_PATH.read_bytes())
        self.pilot_jobs = collect.plan_jobs(questions, 2, True, 1002)

    def tearDown(self):
        self.patch.stop()
        self.directory.cleanup()

    def fill_pilot(self, done: int, digest: str, started_at: str | None = None, answers: bool = True, search_errors: int = 0):
        connection = waves.connect(2, write=True, pilot=True)
        started_at = started_at or datetime.datetime.now(collect.DUBAI).isoformat()
        connection.execute("INSERT INTO runs VALUES ('pilot', ?, 2, '1.0', 'sha', 'prompt', ?)",
                           (started_at, json.dumps({"freeze_manifest_sha256": digest})))
        for position, job in enumerate(self.pilot_jobs):
            status = "done" if position < done else "pending"
            connection.execute(
                "INSERT INTO jobs (job_id, run_id, arm, question_id, question_type, language, endpoint, model, route, search, wave,"
                " run_index, round, prompt, status) VALUES (:job_id, 'pilot', :arm, :question_id, :question_type, :language,"
                " :endpoint, :model, :route, :search, :wave, :run_index, :round, :prompt, :status)", {**job, "status": status})
            if answers and status == "done":
                attempt = connection.execute("INSERT INTO attempts (job_id, attempt_number, sent_at, outcome, request_json)"
                                             " VALUES (?, 1, 'now', 'ok', '{}')", (job["job_id"],)).lastrowid
                connection.execute("INSERT INTO answers VALUES (?, ?, 'now', 'text', '[]', '[]', 1, 1, 1, 0, ?, 'm', 0.0, ?)",
                                   (job["job_id"], attempt, collect.CLEAN_FINISH[job["endpoint"]],
                                    None if job["endpoint"] == "google" else search_errors))
        connection.commit()
        connection.close()

    def test_pilot_gate_blocks_full_run(self):
        self.fill_pilot(done=8, digest=self.digest)
        self.assertTrue(collect.pilot_problems(2))
        with mock.patch.object(sys, "argv", ["collect.py", "--wave", "2", "--budget", "1"]), \
                mock.patch.object(collect.httpx, "AsyncClient", side_effect=AssertionError("client built")), \
                mock.patch.object(collect, "read_key", lambda name: "fake"):
            with self.assertRaises(SystemExit) as stopped:
                asyncio.run(collect.main())
        self.assertIn("pilot", str(stopped.exception.code))

    def test_stale_pilot_blocks_full_run(self):
        self.fill_pilot(done=9, digest="an earlier freeze")
        self.assertTrue(collect.pilot_problems(2))

    def test_pilot_without_answers_blocks(self):
        self.fill_pilot(done=9, digest=self.digest, answers=False)
        self.assertTrue(collect.pilot_problems(2))

    def test_pilot_with_search_errors_blocks(self):
        self.fill_pilot(done=9, digest=self.digest, search_errors=1)
        self.assertTrue(collect.pilot_problems(2))

    def test_yesterdays_pilot_blocks_a_new_run(self):
        yesterday = (datetime.datetime.now(collect.DUBAI) - datetime.timedelta(days=1)).isoformat()
        self.fill_pilot(done=9, digest=self.digest, started_at=yesterday)
        self.assertTrue(collect.pilot_problems(2))

    def test_resume_next_day_keeps_the_gate_open(self):
        yesterday = (datetime.datetime.now(collect.DUBAI) - datetime.timedelta(days=1)).isoformat()
        self.fill_pilot(done=9, digest=self.digest, started_at=yesterday)
        main = waves.connect(2, write=True)
        main.execute("INSERT INTO runs VALUES ('w2-main', ?, 2, '1.0', 'sha', 'prompt', '{}')", (yesterday,))
        main.commit()
        main.close()
        self.assertEqual(collect.pilot_problems(2), [])

    def test_passing_pilot_opens_the_gate(self):
        self.fill_pilot(done=9, digest=self.digest)
        self.assertEqual(collect.pilot_problems(2), [])


if __name__ == "__main__":
    unittest.main()
