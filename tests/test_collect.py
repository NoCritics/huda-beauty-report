"""Offline tests for the collector's billing safety. A fake transport stands in for the APIs; no network calls.

    python -m unittest discover tests
"""
import asyncio
import sqlite3
import sys
import unittest
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).parent.parent / "pipeline"))
import collect  # noqa: E402  reason=path set up above so the test runs from any directory
from endpoints import ENDPOINTS  # noqa: E402  reason=same as above

SCHEMA = (Path(__file__).parent.parent / "pipeline" / "schema.sql").read_text(encoding="utf-8")
OPENAI_OK = {"status": "completed", "model": "gpt-6-luna",
             "output": [{"type": "message", "content": [{"type": "output_text", "text": "Huda Kattan owns it.", "annotations": []}]}],
             "usage": {"input_tokens": 1000, "output_tokens": 100, "output_tokens_details": {"reasoning_tokens": 0}}}
OPENAI_TRUNCATED = {**OPENAI_OK, "status": "incomplete", "incomplete_details": {"reason": "max_output_tokens"}}


def make_job(job_id: str = "claims:B1:en:openai:w9:r1") -> dict:
    return {"job_id": job_id, "arm": "claims", "question_id": "B1", "question_type": "brand_named", "language": "en",
            "endpoint": "openai", "model": "gpt-6-luna", "route": "azure-openai-responses", "search": 1, "wave": 9,
            "run_index": 1, "round": 1, "prompt": "who owns huda beauty now?"}


class CollectorBillingSafety(unittest.TestCase):
    def setUp(self):
        self.connection = sqlite3.connect(":memory:")
        self.connection.executescript(SCHEMA)
        self.connection.execute("INSERT INTO runs VALUES ('test','2026-11-22',9,'v','sha','prompt','{}')")
        self.calls = 0
        self.sleeps = []

        async def no_sleep(seconds):
            self.sleeps.append(seconds)
        self.real_sleep = collect.asyncio.sleep
        collect.asyncio.sleep = no_sleep

    def tearDown(self):
        collect.asyncio.sleep = self.real_sleep

    def run_with(self, responder, budget: float = 10.0, job: dict | None = None) -> str:
        job = job or make_job()
        self.connection.execute(
            "INSERT OR IGNORE INTO jobs (job_id, run_id, arm, question_id, question_type, language, endpoint, model, route, search, wave, run_index, round, prompt)"
            " VALUES (:job_id, 'test', :arm, :question_id, :question_type, :language, :endpoint, :model, :route, :search, :wave, :run_index, :round, :prompt)", job)

        def handler(request):
            self.calls += 1
            return responder(self.calls)

        async def go():
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                await collect.run_job(job, ENDPOINTS["openai"], "prompt", "fake-key", client,
                                      collect.Ledger(self.connection, budget), asyncio.Semaphore(1))
        asyncio.run(go())
        return self.connection.execute("SELECT status FROM jobs WHERE job_id = ?", (job["job_id"],)).fetchone()[0]

    def outcomes(self) -> list[str]:
        return [row[0] for row in self.connection.execute("SELECT outcome FROM attempts ORDER BY attempt_id")]

    def test_success_stores_answer_and_marks_done(self):
        status = self.run_with(lambda call: httpx.Response(200, json=OPENAI_OK))
        self.assertEqual(status, "done")
        self.assertEqual(self.outcomes(), ["ok"])
        self.assertEqual(self.connection.execute("SELECT text FROM answers").fetchone()[0], "Huda Kattan owns it.")

    def test_refusal_is_retried_then_succeeds(self):
        status = self.run_with(lambda call: httpx.Response(429) if call == 1 else httpx.Response(200, json=OPENAI_OK))
        self.assertEqual(status, "done")
        self.assertEqual(self.outcomes(), ["rate_limited", "ok"])
        self.assertEqual(self.calls, 2)

    def test_server_error_is_held_not_retried(self):
        status = self.run_with(lambda call: httpx.Response(500))
        self.assertEqual(status, "unknown")
        self.assertEqual(self.outcomes(), ["server_error"])
        self.assertEqual(self.calls, 1)

    def test_overloaded_529_is_retried(self):
        status = self.run_with(lambda call: httpx.Response(529) if call == 1 else httpx.Response(200, json=OPENAI_OK))
        self.assertEqual(status, "done")
        self.assertEqual(self.calls, 2)

    def test_gateway_timeout_is_unknown_and_not_retried(self):
        status = self.run_with(lambda call: httpx.Response(504))
        self.assertEqual(status, "unknown")
        self.assertEqual(self.calls, 1)

    def test_read_timeout_is_unknown_and_not_retried(self):
        def raise_timeout(call):
            raise httpx.ReadTimeout("slow")
        self.assertEqual(self.run_with(raise_timeout), "unknown")
        self.assertEqual(self.calls, 1)

    def test_connect_error_was_not_sent_so_it_is_retried(self):
        def flaky(call):
            if call == 1:
                raise httpx.ConnectError("no route")
            return httpx.Response(200, json=OPENAI_OK)
        self.assertEqual(self.run_with(flaky), "done")
        self.assertEqual(self.calls, 2)

    def test_unparseable_200_keeps_raw_body_and_is_unknown(self):
        status = self.run_with(lambda call: httpx.Response(200, text="not json"))
        self.assertEqual(status, "unknown")
        self.assertEqual(self.outcomes(), ["parse_error"])
        self.assertEqual(self.connection.execute("SELECT response_json FROM attempts").fetchone()[0], "not json")

    def test_truncated_answer_is_flagged_incomplete(self):
        self.assertEqual(self.run_with(lambda call: httpx.Response(200, json=OPENAI_TRUNCATED)), "incomplete")

    def test_budget_reservation_blocks_send(self):
        status = self.run_with(lambda call: httpx.Response(200, json=OPENAI_OK), budget=collect.WORST_CASE_COST["openai"] / 2)
        self.assertEqual(status, "pending")
        self.assertEqual(self.calls, 0)

    def test_in_flight_job_is_counted_once(self):
        job = make_job()
        self.connection.execute(
            "INSERT INTO jobs (job_id, run_id, arm, question_id, question_type, language, endpoint, model, route, search, wave, run_index, round, prompt)"
            " VALUES (:job_id, 'test', :arm, :question_id, :question_type, :language, :endpoint, :model, :route, :search, :wave, :run_index, :round, :prompt)", job)
        ledger = collect.Ledger(self.connection, 10.0)
        self.assertTrue(ledger.reserve(job))
        ledger.start_attempt(job, "{}")
        self.assertAlmostEqual(ledger.committed_spend() + ledger.in_flight, collect.WORST_CASE_COST["openai"])

    def test_two_collectors_send_once(self):
        import tempfile
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            path = Path(directory) / "two.sqlite"
            setup = sqlite3.connect(path)
            setup.executescript(SCHEMA)
            setup.execute("INSERT INTO runs VALUES ('test','2026-12-01',9,'v','sha','prompt','{}')")
            job = make_job()
            setup.execute(
                "INSERT INTO jobs (job_id, run_id, arm, question_id, question_type, language, endpoint, model, route, search, wave, run_index, round, prompt)"
                " VALUES (:job_id, 'test', :arm, :question_id, :question_type, :language, :endpoint, :model, :route, :search, :wave, :run_index, :round, :prompt)", job)
            setup.commit()
            setup.close()

            def handler(request):
                self.calls += 1
                return httpx.Response(200, json=OPENAI_OK)

            async def go():
                async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                    workers = [collect.run_job(job, ENDPOINTS["openai"], "prompt", "fake-key", client,
                                               collect.Ledger(sqlite3.connect(path), 10.0), asyncio.Semaphore(1)) for _ in range(2)]
                    await asyncio.gather(*workers)
            asyncio.run(go())
        self.assertEqual(self.calls, 1)

    def test_budget_counts_unknown_jobs_at_worst_case(self):
        self.run_with(lambda call: httpx.Response(504), job=make_job("first"))
        budget = collect.WORST_CASE_COST["openai"] * 1.5
        status = self.run_with(lambda call: httpx.Response(200, json=OPENAI_OK), budget=budget, job=make_job("second"))
        self.assertEqual(status, "pending")
        self.assertEqual(self.calls, 1)


class WaveTwoPlan(unittest.TestCase):
    def test_search_off_arm_has_three_runs_like_the_search_on_claims_arm(self):
        import yaml
        jobs = collect.plan_jobs(yaml.safe_load(collect.QUESTIONS_PATH.read_bytes()), 2, False, 1)
        runs = {(job["arm"], job["question_id"], job["endpoint"], job["run_index"]) for job in jobs}
        self.assertEqual(len(jobs), 270)
        self.assertEqual({run_index for arm, _, _, run_index in runs if arm == "memory_control"}, {1, 2, 3})
        self.assertEqual(sum(arm == "memory_control" for arm, *_ in runs), 90)


if __name__ == "__main__":
    unittest.main()
