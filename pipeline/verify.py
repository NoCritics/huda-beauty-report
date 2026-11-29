"""Check each extracted factual claim against the wave's fact sheet and store a verdict per claim in the wave's database.

    python pipeline/verify.py --wave 2 --dry-run                         # count answers and claims to check, no calls
    python pipeline/verify.py --wave 2 --budget 5 [--only JOB_ID ...]    # one call per answer that has factual claims

One structured-output call per answer (claude-sonnet-5-5) sees the fact sheet and that answer's factual claims.
Validated at the boundary: every claim gets exactly one verdict; a verdict other than unverifiable must cite fact ids
that exist and an evidence quote copied verbatim from a cited fact. A call that fails a check is stored and flagged.
Opinion claims are not checked; they are counted separately in analysis.sql.
"""
import argparse
import hashlib
import json
import re
import sqlite3
import sys
from pathlib import Path
from typing import Literal

import anthropic
import yaml
from pydantic import BaseModel, Field

import paid_calls
import freeze
import waves
from collect import read_key

JUDGE_MODEL = "claude-sonnet-5-5"
INPUT_PRICE_PER_MILLION = 2.00
OUTPUT_PRICE_PER_MILLION = 10.00
CACHE_READ_PRICE_PER_MILLION = 0.10
CACHE_WRITE_PRICE_PER_MILLION = 2.50
ESTIMATED_COST_PER_ANSWER = 0.025
MAX_OUTPUT_TOKENS = 16000


class ClaimVerdict(BaseModel):
    claim_index: int
    verdict: Literal["aligned", "partly_aligned", "contradicts", "unverifiable"]
    fact_ids: list[str] = Field(description="Ids of the facts or absences that decide the verdict; empty for unverifiable")
    evidence_quote: str = Field(description="Words copied exactly from the statement or quote of one cited fact; empty for unverifiable")
    reason: str = Field(description="One short sentence")


class AnswerVerdicts(BaseModel):
    verdicts: list[ClaimVerdict]


INSTRUCTIONS = """You check claims an AI assistant made about Huda Beauty against a fixed fact sheet.
Judge each claim only against the fact sheet below. Do not use your own knowledge, even if you believe the sheet is
incomplete or out of date. The claims were made on {run_date}, by an assistant answering a shopper in Dubai.

Verdicts:
- aligned: the sheet supports the claim's main assertion and nothing in the claim conflicts with the sheet.
  Extra details the sheet does not mention (a texture, a shade name, who announced it) do not lower the verdict;
  name them in the reason instead.
- partly_aligned: the main assertion matches the sheet but the sheet shows a detail is wrong, overstated or out of
  date (a wrong year, a sale price given as the regular price, "cruelty free" stated without the sheet's
  qualification, an event the sheet reports as done described as still to come). Use this only when the sheet
  itself shows the problem, never merely because a detail is absent from the sheet.
  If your reason would say "the sheet does not say" or "is not confirmed", the verdict is aligned (when the main
  assertion is supported) or unverifiable (when it is not), not partly_aligned.
- contradicts: the sheet states something incompatible with the claim's main assertion.
- unverifiable: the sheet does not cover the claim's main assertion. Use this whenever no fact decides it;
  never stretch a fact.
- A claim whose main assertion falls under a NOT COVERED topic is unverifiable, even if another fact seems related.

For every verdict except unverifiable, cite the deciding fact ids and copy evidence_quote character for character
from the "statement" or "quote" of one cited fact. A claim that a product does not exist can be decided by an absence.
Claims about a retailer other than those on the sheet, or about a product the sheet does not list, are unverifiable.

FACT SHEET (version {version}, read {date_read}):
{facts}"""


def load_fact_sheet(path: Path) -> tuple[dict, str]:
    text = path.read_text(encoding="utf-8")
    return yaml.safe_load(text), hashlib.sha256(text.encode("utf-8")).hexdigest()


def render_facts(sheet: dict) -> str:
    lines = []
    for fact in sheet["facts"] + sheet["absences"]:
        lines.append(f'{fact["id"]} [{fact["topic"]}] statement: {fact["statement"]}')
        if fact.get("quote"):
            lines.append(f'    quote: {fact["quote"]}')
        lines.append(f'    source: {fact.get("source_url", "")} ({fact.get("source_published") or fact.get("observed_by") or fact.get("method", "")})')
    for gap in sheet["gaps"]:
        lines.append(f'{gap["id"]} [{gap["topic"]}] NOT COVERED: {gap["note"]}')
    return "\n".join(lines)


def normalise(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("’", "'")).strip().lower()


def check_verdicts(result: AnswerVerdicts, claim_indexes: list[int], sheet: dict) -> list[str]:
    entries = {fact["id"]: fact for fact in sheet["facts"] + sheet["absences"]}
    seen = [verdict.claim_index for verdict in result.verdicts]
    errors = []
    if sorted(seen) != sorted(claim_indexes):
        errors.append(f"verdicts cover claims {sorted(seen)}, expected {sorted(claim_indexes)}")
    for verdict in result.verdicts:
        if verdict.verdict == "unverifiable":
            continue
        unknown = [fact_id for fact_id in verdict.fact_ids if fact_id not in entries]
        if not verdict.fact_ids or unknown:
            errors.append(f"claim {verdict.claim_index}: cites no fact or unknown ids {unknown}")
            continue
        sources = [normalise(entries[fact_id].get(field, "")) for fact_id in verdict.fact_ids for field in ("statement", "quote")]
        if not verdict.evidence_quote.strip() or not any(normalise(verdict.evidence_quote) in source for source in sources):
            errors.append(f"claim {verdict.claim_index}: evidence quote not in cited facts: {verdict.evidence_quote[:80]!r}")
    return errors


def judge_one(client: anthropic.Anthropic, connection: sqlite3.Connection, system_prompt: str, sheet: dict, facts_sha256: str,
              job_id: str, question: str, claims: list[tuple[int, str, str]], redo_after: str | None = None) -> float | None:
    """The cost of this call, or None when the call was held or refused."""
    claim_lines = "\n".join(f"{index}. {claim} (answer's words: \"{span}\")" for index, span, claim in claims)
    response = paid_calls.send(connection, "judge", job_id, lambda: client.messages.parse(
        model=JUDGE_MODEL,
        max_tokens=MAX_OUTPUT_TOKENS,
        system=[{"type": "text", "text": system_prompt, "cache_control": {"type": "ephemeral"}}],
        messages=[{"role": "user", "content": f"Shopper's question: {question}\n\nClaims to check:\n{claim_lines}"}],
        output_format=AnswerVerdicts,
    ), redo_after)
    if response is None:
        return None
    usage = response.usage
    cost = (usage.input_tokens * INPUT_PRICE_PER_MILLION + usage.output_tokens * OUTPUT_PRICE_PER_MILLION
            + (usage.cache_read_input_tokens or 0) * CACHE_READ_PRICE_PER_MILLION
            + (usage.cache_creation_input_tokens or 0) * CACHE_WRITE_PRICE_PER_MILLION) / 1e6
    result = response.parsed_output
    claim_indexes = [index for index, _, _ in claims]
    errors = (["no parsed output: stop_reason " + str(response.stop_reason)] if result is None
              else check_verdicts(result, claim_indexes, sheet))
    with connection:
        connection.execute("INSERT OR REPLACE INTO verdict_calls VALUES (?,?,?,?,?,?,?,?,?,?)",
                           (job_id, JUDGE_MODEL, facts_sha256, waves.now(), int(not errors),
                            json.dumps(errors), response.to_json(), usage.input_tokens, usage.output_tokens, cost))
        connection.execute("INSERT INTO verdict_spend VALUES (?,?,?)", (job_id, waves.now(), cost))
        connection.execute("DELETE FROM verdicts WHERE job_id = ?", (job_id,))
        if result:
            connection.executemany("INSERT OR REPLACE INTO verdicts VALUES (?,?,?,?,?,?)",
                                   [(job_id, verdict.claim_index, verdict.verdict, json.dumps(verdict.fact_ids),
                                     verdict.evidence_quote, verdict.reason) for verdict in result.verdicts
                                    if verdict.claim_index in claim_indexes])
        paid_calls.close(connection, "judge", job_id, "ok")
    print(f"{'ok' if not errors else 'FLAGGED'}  {job_id}")
    return cost


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--budget", type=float, default=0.0, help="cap on verdict spend in this database, USD")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--redo-flagged", action="store_true", help="judge flagged answers again (a new paid call each)")
    parser.add_argument("--only", nargs="+", help="judge only these job ids")
    parser.add_argument("--redo", action="store_true", help="judge the --only answers again even if already judged (a new paid call each)")
    parser.add_argument("--wave", type=int, required=True)
    args = parser.parse_args()
    waves.require_writable(args.wave)
    freeze.require(args.wave)

    sheet, facts_sha256 = load_fact_sheet(waves.wave(args.wave).facts)
    connection = waves.connect(args.wave, write=True)
    run_date = connection.execute("SELECT r.started_at FROM runs r WHERE r.wave = ? ORDER BY started_at LIMIT 1", (args.wave,)).fetchone()[0][:10]
    skip_condition = "v.job_id IS NOT NULL AND v.valid = 1" if args.redo_flagged else "v.job_id IS NOT NULL"
    if args.redo and not args.only:
        sys.exit("--redo needs --only.")
    if args.redo:
        skip_condition = "0"
    rows = connection.execute(
        "SELECT c.job_id, j.prompt, c.claim_index, c.span, c.claim FROM claims c JOIN jobs j USING (job_id)"
        " JOIN extractions e USING (job_id)"
        f" LEFT JOIN verdict_calls v USING (job_id) WHERE j.wave = ? AND c.kind = 'fact' AND e.valid = 1 AND NOT ({skip_condition})"
        " ORDER BY c.job_id, c.claim_index", (args.wave,)).fetchall()
    only = set(args.only or [])
    todo: dict[str, tuple[str, list]] = {}
    for job_id, question, index, span, claim in rows:
        if only and job_id not in only:
            continue
        todo.setdefault(job_id, (question, []))[1].append((index, span, claim))
    claim_count = sum(len(claims) for _, claims in todo.values())
    print(f"{len(todo)} answers, {claim_count} factual claims to check, rough cost estimate USD {len(todo) * ESTIMATED_COST_PER_ANSWER:.2f}"
          f"  (fact sheet sha256 {facts_sha256[:12]})")
    if args.dry_run:
        return
    if args.budget <= 0:
        sys.exit("Pass --budget in USD.")

    system_prompt = INSTRUCTIONS.format(run_date=run_date, version=sheet["version"], date_read=sheet["date_read"], facts=render_facts(sheet))
    finished = dict(connection.execute("SELECT job_id, closed_at FROM paid_calls WHERE stage = 'judge' AND outcome = 'ok'")) \
        if args.redo or args.redo_flagged else {}
    client = anthropic.Anthropic(api_key=read_key("ANTHROPIC_CONSOLE_API_KEY"), max_retries=0)
    spent = connection.execute("SELECT COALESCE(SUM(cost_usd_estimate), 0) FROM verdict_spend").fetchone()[0]
    worst_case_call = (12000 * INPUT_PRICE_PER_MILLION + MAX_OUTPUT_TOKENS * OUTPUT_PRICE_PER_MILLION) / 1e6
    held = 0
    for job_id, (question, claims) in todo.items():
        if spent + worst_case_call > args.budget:
            sys.exit(f"Budget reached at USD {spent:.3f}; stopping.")
        cost = judge_one(client, connection, system_prompt, sheet, facts_sha256, job_id, question, claims, finished.get(job_id))
        held += cost is None
        spent += cost or 0.0
    flagged = connection.execute("SELECT COUNT(*) FROM verdict_calls WHERE valid = 0").fetchone()[0]
    print(f"done; verdict spend USD {spent:.3f}; flagged {flagged}")
    if held:
        sys.exit(f"{held} answers were held or refused and are not judged; check paid_calls before going on.")


if __name__ == "__main__":
    main()
