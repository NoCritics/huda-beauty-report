"""Collect answers from the three endpoints into the wave's database.

    python collect.py --wave 2 --pilot --dry-run      # plan the pilot and estimate cost, no calls
    python collect.py --wave 2 --pilot --budget 1     # pilot: one answer per endpoint per arm
    python collect.py --wave 2 --budget 10            # main run; starts only after today's pilot passed
    python collect.py --wave 2 --reparse              # rebuild answers from stored raw responses, no calls

Re-running the same command resumes: only jobs never sent are sent. A job that may have been billed
(status sending or unknown) is never re-sent automatically; --include-unknown re-sends it after a manual
check. Rejected requests (status failed) are re-sent only with --include-failed.
"""
import argparse
import asyncio
import datetime
import hashlib
import json
import os
import platform
import random
import sqlite3
import sys
import time
from importlib.metadata import version
from pathlib import Path

import httpx
import yaml
from dotenv import dotenv_values

import freeze
import waves
from endpoints import ENDPOINTS, Endpoint, NormalisedAnswer, build_request, estimate_cost, parse_response

ROOT = Path(__file__).parent
QUESTIONS_PATH = ROOT / "questions.yaml"

REFUSED_STATUSES = {429, 529}
MAYBE_BILLED_STATUSES = {408, 500, 502, 503, 504}
NOT_SENT_ERRORS = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)
CLEAN_FINISH = {"openai": "completed", "google": "STOP", "anthropic": "end_turn"}
MAX_ATTEMPTS = 4
CONCURRENCY_PER_ENDPOINT = 2
REQUEST_TIMEOUT_SECONDS = 240
# Worst plausible cost of one answer, reserved before sending so the budget cap holds with calls in flight.
# Anthropic: the 0.20 floor; twice the highest prototype cost (2026-11-25) was 0.05.
WORST_CASE_COST = {"openai": 0.08, "google": 0.30, "anthropic": 0.20}
# Typical cost per answer from the 2026-11-22 pilot, used only for the estimate printed before any call.
PILOT_COST = {("openai", 1): 0.022, ("google", 1): 0.18, ("anthropic", 1): 0.012,
              ("openai", 0): 0.001, ("google", 0): 0.012, ("anthropic", 0): 0.001}


def read_key(name: str) -> str:
    if os.environ.get(name):
        return os.environ[name]
    from_file = dotenv_values(ROOT / ".env").get(name)
    if from_file:
        return from_file
    if sys.platform != "win32":
        raise KeyError(f"{name} is not set in the environment or .env")
    import winreg  # reason=Windows only: user variables set outside this shell; imported here so the module loads elsewhere
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
        return winreg.QueryValueEx(key, name)[0]


def plan_jobs(questions: dict, wave: int, pilot: bool, seed: int) -> list[dict]:
    texts = {item["id"]: (item, "discovery") for item in questions["discovery"]}
    texts |= {item["id"]: (item, "brand_named") for item in questions["brand_named"]}
    jobs = []
    for arm_name, arm in questions["arms"].items():
        if arm.get("status") == "deferred":
            continue
        question_ids = arm["question_ids"][:1] if pilot else arm["question_ids"]
        runs = 1 if pilot else arm["runs_per_endpoint"]
        for question_id in question_ids:
            item, question_type = texts[question_id]
            for endpoint in ENDPOINTS.values():
                for run_index in range(1, runs + 1):
                    jobs.append({
                        "job_id": f"{arm_name}:{question_id}:{arm['language']}:{endpoint.name}:w{wave}:r{run_index}",
                        "arm": arm_name, "question_id": question_id, "question_type": question_type,
                        "language": arm["language"], "endpoint": endpoint.name, "model": endpoint.model,
                        "route": endpoint.route, "search": int(arm["search"]), "wave": wave,
                        "run_index": run_index, "round": run_index, "prompt": item[arm["language"]],
                    })
    random.Random(seed).shuffle(jobs)
    jobs.sort(key=lambda job: job["round"])
    return jobs


def freeze_digest(wave_number: int) -> str | None:
    manifest = waves.wave(wave_number).freeze_manifest
    return hashlib.sha256(manifest.read_bytes()).hexdigest() if manifest and manifest.is_file() else None


def pilot_problems(wave_number: int) -> list[str]:
    """Empty only when today's pilot, under the current freeze, finished every planned job cleanly with no search errors."""
    path = waves.wave(wave_number).pilot_database
    if not path.is_file():
        return [f"no pilot database at {path}"]
    expected = [job["job_id"] for job in plan_jobs(yaml.safe_load(QUESTIONS_PATH.read_bytes()), wave_number, True, 1000 + wave_number)]
    connection = waves.connect(wave_number, write=False, pilot=True)
    rows = {job_id: (status, answered, errors, manifest_json, started_at) for job_id, status, answered, errors, manifest_json, started_at
            in connection.execute(
                "SELECT j.job_id, j.status, a.job_id IS NOT NULL, a.search_errors, r.manifest_json, r.started_at FROM jobs j"
                " JOIN runs r USING (run_id) LEFT JOIN answers a USING (job_id)")}
    connection.close()
    first_main_run = None
    if waves.wave(wave_number).database.is_file():
        main_connection = waves.connect(wave_number, write=False)
        first_main_run = main_connection.execute("SELECT MIN(started_at) FROM runs WHERE wave = ?", (wave_number,)).fetchone()[0]
        main_connection.close()
    collection_date = first_main_run[:10] if first_main_run else waves.now()[:10]
    current_freeze = freeze_digest(wave_number)
    problems = [f"{job_id}: not in the pilot" for job_id in expected if job_id not in rows]
    for job_id in expected:
        if job_id not in rows:
            continue
        status, answered, errors, manifest_json, started_at = rows[job_id]
        if status != "done" or not answered:
            problems.append(f"{job_id}: status {status}, {'answered' if answered else 'no answer'}")
        if errors:
            problems.append(f"{job_id}: {errors} rejected or failed searches")
        if json.loads(manifest_json).get("freeze_manifest_sha256") != current_freeze:
            problems.append(f"{job_id}: pilot ran under a different freeze")
        if started_at[:10] != collection_date:
            problems.append(f"{job_id}: pilot ran on {started_at[:10]}, not on the collection date {collection_date}")
    return problems


def build_manifest(questions_sha: str, seed: int, args: argparse.Namespace) -> dict:
    return {
        "freeze_manifest_sha256": freeze_digest(args.wave),
        "endpoints": {name: vars(endpoint) for name, endpoint in ENDPOINTS.items()},
        "azure_deployment": {"name": "gpt-6-luna", "type": "Global Standard", "guardrails": "DefaultV2", "auto_upgrade": False},
        "search_location_policy": "no location metadata on any endpoint; Dubai only in the system prompt",
        "shuffle_seed": seed,
        "questions_sha256": questions_sha,
        "worst_case_cost_reserved": WORST_CASE_COST,
        "python": platform.python_version(),
        "packages": {name: version(name) for name in ("httpx", "pydantic", "PyYAML", "python-dotenv")},
        "arguments": vars(args),
    }


class Ledger:
    """Owns all database writes and the budget: recorded spend, plus worst case for unknown jobs and calls in flight."""

    def __init__(self, connection: sqlite3.Connection, budget: float, claimable: frozenset[str] = frozenset({"pending"})):
        self.connection = connection
        self.budget = budget
        self.claimable = claimable
        self.in_flight = 0.0
        self.in_flight_jobs: set[str] = set()

    def committed_spend(self) -> float:
        """Recorded spend plus worst case for unresolved jobs, except those this process holds in flight (counted there)."""
        recorded = self.connection.execute("SELECT COALESCE(SUM(cost_usd_estimate), 0) FROM answers").fetchone()[0]
        unresolved = self.connection.execute("SELECT job_id, endpoint FROM jobs WHERE status IN ('sending', 'unknown')").fetchall()
        return recorded + sum(WORST_CASE_COST[endpoint] for job_id, endpoint in unresolved if job_id not in self.in_flight_jobs)

    def reserve(self, job: dict) -> bool:
        reservation = WORST_CASE_COST[job["endpoint"]]
        if self.committed_spend() + self.in_flight + reservation > self.budget:
            return False
        self.in_flight += reservation
        self.in_flight_jobs.add(job["job_id"])
        return True

    def release(self, job: dict) -> None:
        self.in_flight -= WORST_CASE_COST[job["endpoint"]]
        self.in_flight_jobs.discard(job["job_id"])

    def start_attempt(self, job: dict, request_json: str) -> int | None:
        """Claim the job and record the attempt in one write transaction. None when another worker holds the job."""
        statuses = sorted(self.claimable)
        with self.connection:
            claimed = self.connection.execute(
                f"UPDATE jobs SET status = 'sending' WHERE job_id = ? AND status IN ({','.join('?' * len(statuses))})",
                (job["job_id"], *statuses)).rowcount
            if not claimed:
                return None
            attempt_number = 1 + self.connection.execute("SELECT COUNT(*) FROM attempts WHERE job_id = ?", (job["job_id"],)).fetchone()[0]
            cursor = self.connection.execute(
                "INSERT INTO attempts (job_id, attempt_number, sent_at, outcome, request_json) VALUES (?,?,?,'sent',?)",
                (job["job_id"], attempt_number, waves.now(), request_json))
        return cursor.lastrowid

    def finish_attempt(self, attempt_id: int, job: dict, job_status: str, outcome: str, latency: float | None,
                       http_status: int | None = None, error_text: str | None = None, response_json: str | None = None) -> None:
        with self.connection:
            self.connection.execute(
                "UPDATE attempts SET outcome = ?, latency_s = ?, http_status = ?, error_text = ?, response_json = ? WHERE attempt_id = ?",
                (outcome, latency, http_status, error_text, response_json, attempt_id))
            self.connection.execute("UPDATE jobs SET status = ? WHERE job_id = ?", (job_status, job["job_id"]))
        if outcome != "ok":
            print(f"{outcome}  {job['job_id']}  http={http_status}  -> {job_status}")

    def store_answer(self, attempt_id: int, job: dict, endpoint: Endpoint, payload: dict, latency: float) -> str:
        """Write the raw response, the parsed answer and the job status in one transaction."""
        answer = parse_response(endpoint, payload)
        job_status = "done" if answer.finish_reason == CLEAN_FINISH[endpoint.name] else "incomplete"
        with self.connection:
            self.connection.execute(
                "UPDATE attempts SET outcome = 'ok', latency_s = ?, http_status = 200, response_json = ? WHERE attempt_id = ?",
                (latency, json.dumps(payload, ensure_ascii=False), attempt_id))
            write_answer(self.connection, job["job_id"], attempt_id, waves.now(), endpoint, answer)
            self.connection.execute("UPDATE jobs SET status = ? WHERE job_id = ?", (job_status, job["job_id"]))
        print(f"{job_status}  {job['job_id']}  searches={answer.search_count}  search_errors={answer.search_errors}  {latency:.0f}s")
        return job_status


def write_answer(connection: sqlite3.Connection, job_id: str, attempt_id: int, answered_at: str, endpoint: Endpoint, answer: NormalisedAnswer) -> None:
    connection.execute(
        "INSERT OR REPLACE INTO answers VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (job_id, attempt_id, answered_at, answer.text, json.dumps(answer.citations, ensure_ascii=False),
         json.dumps(answer.retrieved, ensure_ascii=False), answer.search_count, answer.input_tokens, answer.output_tokens,
         answer.reasoning_tokens, answer.finish_reason, answer.model_version, estimate_cost(endpoint, answer), answer.search_errors))


async def run_job(job: dict, endpoint: Endpoint, system_prompt: str, api_key: str, client: httpx.AsyncClient,
                  ledger: Ledger, semaphore: asyncio.Semaphore) -> None:
    url, headers, body = build_request(endpoint, system_prompt, job["prompt"], bool(job["search"]), api_key)
    request_json = json.dumps(body, ensure_ascii=False)
    async with semaphore:
        if not ledger.reserve(job):
            print(f"budget  {job['job_id']}  left pending")
            return
        try:
            for attempt_index in range(MAX_ATTEMPTS):
                attempt_id = ledger.start_attempt(job, request_json)
                if attempt_id is None:
                    print(f"held  {job['job_id']}  claimed by another worker or no longer pending")
                    return
                started = time.monotonic()
                try:
                    response = await client.post(url, headers={"content-type": "application/json", **headers}, json=body)
                except NOT_SENT_ERRORS as error:
                    ledger.finish_attempt(attempt_id, job, "pending", "network_error", time.monotonic() - started, error_text=f"not sent: {error!r}")
                    await asyncio.sleep(10)
                    continue
                except httpx.TimeoutException as error:
                    ledger.finish_attempt(attempt_id, job, "unknown", "timeout", time.monotonic() - started, error_text=repr(error))
                    return
                except httpx.TransportError as error:
                    ledger.finish_attempt(attempt_id, job, "unknown", "network_error", time.monotonic() - started, error_text=repr(error))
                    return
                latency = time.monotonic() - started

                if response.status_code in REFUSED_STATUSES:
                    outcome = "rate_limited"
                    ledger.finish_attempt(attempt_id, job, "pending", outcome, latency, response.status_code, response.text[:2000])
                    await asyncio.sleep(min(60, 5 * 2 ** attempt_index))
                    continue
                if response.status_code in MAYBE_BILLED_STATUSES:
                    outcome = "timeout" if response.status_code in {408, 504} else "server_error"
                    ledger.finish_attempt(attempt_id, job, "unknown", outcome, latency, response.status_code, response.text[:2000])
                    return
                if response.status_code != 200:
                    ledger.finish_attempt(attempt_id, job, "failed", "client_error", latency, response.status_code, response.text[:2000])
                    return
                try:
                    ledger.store_answer(attempt_id, job, endpoint, response.json(), latency)
                except Exception as error:  # reason=a billed response must be kept even when it cannot be parsed
                    ledger.finish_attempt(attempt_id, job, "unknown", "parse_error", latency, 200, repr(error), response.text)
                return
            print(f"gave up  {job['job_id']}  after {MAX_ATTEMPTS} refused attempts, left pending")
        finally:
            ledger.release(job)


def reparse(connection: sqlite3.Connection) -> None:
    """Rebuild every answer row from stored raw responses after a parser change. Makes no API calls."""
    rows = connection.execute(
        "SELECT a.job_id, a.attempt_id, j.endpoint, a.response_json, COALESCE(old.answered_at, a.sent_at)"
        " FROM attempts a JOIN jobs j USING (job_id) LEFT JOIN answers old ON old.attempt_id = a.attempt_id"
        " WHERE a.outcome = 'ok'").fetchall()
    with connection:
        connection.execute("DELETE FROM answers")
        for job_id, attempt_id, endpoint_name, response_json, answered_at in rows:
            endpoint = ENDPOINTS[endpoint_name]
            write_answer(connection, job_id, attempt_id, answered_at, endpoint, parse_response(endpoint, json.loads(response_json)))
    print(f"reparsed {len(rows)} answers")


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--wave", type=int, required=True, help="the wave to collect; wave 1 is read-only")
    parser.add_argument("--pilot", action="store_true", help="one answer per endpoint per arm, into the wave's pilot database")
    parser.add_argument("--budget", type=float, default=0.0, help="cap on estimated spend across the whole database, USD")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--include-failed", action="store_true", help="re-send jobs the API rejected")
    parser.add_argument("--include-unknown", action="store_true", help="re-send jobs that may have been billed; check attempts first")
    parser.add_argument("--reparse", action="store_true", help="rebuild answers from stored raw responses; no API calls")
    args = parser.parse_args()
    waves.require_writable(args.wave)
    freeze.require(args.wave)

    if args.reparse:
        reparse(waves.connect(args.wave, write=True, pilot=args.pilot))
        return

    questions_bytes = QUESTIONS_PATH.read_bytes()
    questions = yaml.safe_load(questions_bytes)
    questions_sha = hashlib.sha256(questions_bytes).hexdigest()
    seed = 1000 + args.wave
    jobs = plan_jobs(questions, args.wave, args.pilot, seed)

    estimate = sum(PILOT_COST[(job["endpoint"], job["search"])] for job in jobs)
    print(f"{len(jobs)} jobs planned, rough cost estimate USD {estimate:.2f}")
    for name in ENDPOINTS:
        print(f"  {name}: {sum(job['endpoint'] == name for job in jobs)}")
    if args.dry_run:
        return
    if args.budget <= 0:
        sys.exit("Pass --budget in USD.")
    if not args.pilot and waves.wave(args.wave).freeze_manifest:
        problems = pilot_problems(args.wave)
        if problems:
            sys.exit("The pilot has not passed, so the full run will not start:\n  " + "\n  ".join(problems))
    api_keys = {name: read_key(endpoint.key_variable) for name, endpoint in ENDPOINTS.items()}

    connection = waves.connect(args.wave, write=True, pilot=args.pilot)
    earlier_run = connection.execute("SELECT system_prompt FROM runs WHERE wave = ? ORDER BY started_at LIMIT 1", (args.wave,)).fetchone()
    started_at = datetime.datetime.now(waves.DUBAI)
    system_prompt = earlier_run[0] if earlier_run else questions["system_prompt"].format(run_date=f"{started_at:%Y-%m-%d}").strip()
    run_id = f"w{args.wave}-{started_at:%Y%m%dT%H%M%S}"

    with connection:
        connection.execute("INSERT INTO runs VALUES (?,?,?,?,?,?,?)",
                           (run_id, started_at.isoformat(), args.wave, questions["version"], questions_sha, system_prompt,
                            json.dumps(build_manifest(questions_sha, seed, args), default=str)))
        connection.executemany(
            "INSERT OR IGNORE INTO jobs (job_id, run_id, arm, question_id, question_type, language, endpoint, model, route, search, wave, run_index, round, prompt)"
            " VALUES (:job_id, :run_id, :arm, :question_id, :question_type, :language, :endpoint, :model, :route, :search, :wave, :run_index, :round, :prompt)",
            [{**job, "run_id": run_id} for job in jobs])

    stored = {row[0]: row[1:] for row in connection.execute("SELECT job_id, prompt, model, search, status FROM jobs")}
    changed = [job["job_id"] for job in jobs if stored[job["job_id"]][:3] != (job["prompt"], job["model"], job["search"])]
    if changed:
        sys.exit(f"{len(changed)} stored jobs differ from questions.yaml (e.g. {changed[0]}); use a new wave instead of resuming.")

    runnable = {"pending"} | ({"failed"} if args.include_failed else set()) | ({"sending", "unknown"} if args.include_unknown else set())
    to_run = [job for job in jobs if stored[job["job_id"]][3] in runnable]
    with connection:
        connection.executemany("UPDATE jobs SET run_id = ? WHERE job_id = ?", [(run_id, job["job_id"]) for job in to_run])
    print(f"{len(to_run)} jobs to run, {len(jobs) - len(to_run)} finished or held")

    ledger = Ledger(connection, args.budget, frozenset(runnable))
    semaphores = {name: asyncio.Semaphore(CONCURRENCY_PER_ENDPOINT) for name in ENDPOINTS}
    async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS) as client:
        for round_number in sorted({job["round"] for job in to_run}):
            round_jobs = [job for job in to_run if job["round"] == round_number]
            await asyncio.gather(*(run_job(job, ENDPOINTS[job["endpoint"]], system_prompt, api_keys[job["endpoint"]], client,
                                           ledger, semaphores[job["endpoint"]]) for job in round_jobs))
            print(f"round {round_number} finished, committed spend USD {ledger.committed_spend():.2f} of {args.budget:.2f}")

    summary = connection.execute("SELECT status, COUNT(*) FROM jobs WHERE wave = ? GROUP BY status", (args.wave,)).fetchall()
    print("job status:", dict(summary))


if __name__ == "__main__":
    asyncio.run(main())
