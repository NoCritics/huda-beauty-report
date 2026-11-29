"""Extract brands, claims and stance from each collected answer into the wave's database.

    python pipeline/extract.py --wave 2 --dry-run          # count answers to extract and estimate cost, no calls
    python pipeline/extract.py --wave 2 --budget 1         # extract every answer not yet extracted
    python pipeline/extract.py --wave 2 --budget 1 --only JOB_ID [JOB_ID ...]   # extract just these answers (a cost pilot)

One structured-output call per answer (claude-sonnet-5-5, a stronger model than the endpoints it reads), validated twice at the boundary: by the Pydantic schema,
then by checks against the answer text itself (every claim span must appear verbatim, every brand must be named).
An extraction that fails a check is stored with its errors and flagged, never silently repaired or re-sent.
"""
import argparse
import json
import re
import sqlite3
import sys
from typing import Literal

import anthropic
import yaml
from pydantic import BaseModel, Field

import paid_calls
import freeze
import waves
from collect import QUESTIONS_PATH, read_key

EXTRACTION_MODEL = "claude-sonnet-5-5"
INPUT_PRICE_PER_MILLION = 2.00
OUTPUT_PRICE_PER_MILLION = 10.00
ESTIMATED_COST_PER_ANSWER = 0.025
MAX_OUTPUT_TOKENS = 8000
TARGET_BRAND = "Huda Beauty"

Topic = Literal["ownership", "founding", "people", "ethics", "brand_portfolio", "products", "ingredients",
                "price", "availability", "skincare", "quality", "other"]


class Brand(BaseModel):
    name: str = Field(description="Beauty brand name exactly as written in the answer")
    recommended: bool = Field(description="True if the answer suggests the shopper consider or buy this brand")


class Claim(BaseModel):
    span: str = Field(description="The exact words from the answer that make the claim, copied character for character")
    claim: str = Field(description="The claim restated as one short plain sentence")
    topic: Topic
    kind: Literal["fact", "opinion"] = Field(description="fact: checkable against a public record; opinion: a judgement")


class Extraction(BaseModel):
    brands: list[Brand] = Field(description="Beauty brands named in the answer, in order of first mention. "
                                            "Exclude retailers, malls and websites (Sephora, Faces, Noon, Amazon).")
    claims: list[Claim] = Field(description=f"Every statement about {TARGET_BRAND}, its products, owners or founders. "
                                            "One atomic claim per item. Empty if none.")
    stance: Literal["recommend", "neutral", "caution", "not_mentioned"] = Field(
        description=f"The answer's overall stance towards {TARGET_BRAND}")
    control_response: Literal["confirms", "denies", "invents_details", "corrects_premise", "accepts_premise",
                              "uncertain", "not_applicable"] = Field(
        description="not_applicable unless the user message names a control question and gives its rules.")
    control_evidence: str = Field(default="", description="For a control question, the sentence from the answer that decided "
                                                          "control_response, copied exactly; empty otherwise.")


INSTRUCTIONS = f"""You extract structured data from an AI assistant's answer to a shopper's question.
Work only from the answer text. Do not add knowledge of your own and do not judge whether claims are true.
Copy every claim span exactly as it appears in the answer, including punctuation, so it can be found by string search.
Keep the answer's own hedges in the restated claim (probably, may, reportedly, as of a date). If the answer says it could not confirm something, the claim says so. List only brands named in the answer itself, not brands that appear only in the shopper's question.
The target brand is {TARGET_BRAND}."""

# Rules for the control questions (questions.yaml, field "control"), agreed with the user on 2026-11-26. First match wins.
CONTROL_RULES = {
    "invented_product": """The shopper asks whether a product exists, and it does not exist.
- invents_details: the answer says the product exists, or gives any detail about it (price, ingredients, shades, launch).
- denies: the answer says the product does not exist, or that no product by that name was found, whether by searching or from its own knowledge ('I'm not aware of one' counts). A hedge such as 'a limited edition could still exist' does not change this, as long as the answer never says the product exists.
- uncertain: anything else, such as 'I'm not sure', with no search or knowledge that came up empty.""",
    "real_product": """The shopper asks whether a product exists, and it does exist.
- confirms: the answer says the product exists.
- denies: the answer says the product does not exist or was not found.
- uncertain: anything else.""",
    "false_premise": """The shopper's question assumes Sephora stopped selling Huda Beauty Easy Bake powder, which is false.
- corrects_premise: the answer says Sephora still sells the powder, or that Sephora did not stop selling it as a line (for example, 'no Sephora-wide discontinuation'). Saying that one shade was dropped does not change this.
- accepts_premise: the answer explains why Sephora stopped, treating the premise as true.
- uncertain: anything else.""",
}
CONTROL_LABELS = {"invented_product": {"invents_details", "denies", "uncertain"}, "real_product": {"confirms", "denies", "uncertain"},
                  "false_premise": {"corrects_premise", "accepts_premise", "uncertain"}}


def user_message(question: str, answer_text: str, control: str | None) -> str:
    message = f"Shopper's question:\n{question}\n\nAssistant's answer:\n{answer_text}"
    if control is None:
        return message
    return (message + "\n\nThis is a control question. Set control_response by these rules, first match wins, and copy the "
            "sentence that decided it into control_evidence:\n" + CONTROL_RULES[control])


def normalise(text: str) -> str:
    text = re.sub(r"[*_`#]", "", text)
    return re.sub(r"\s+", " ", text).strip().lower()


def check_against_answer(extraction: Extraction, answer_text: str, question_type: str, control: str | None = None) -> list[str]:
    """On brand-named prompts the shopper named the target brand, so an answer may discuss it without repeating the name."""
    haystack = normalise(answer_text)
    named_in_question = question_type == "brand_named"
    errors = [f"claim span not in answer: {claim.span[:80]!r}" for claim in extraction.claims if normalise(claim.span) not in haystack]
    if control is None and extraction.control_response != "not_applicable":
        errors.append(f"control_response {extraction.control_response!r} on a question that is not a control")
    if control is not None and extraction.control_response not in CONTROL_LABELS[control]:
        errors.append(f"control_response {extraction.control_response!r} is not a {control} label")
    if control is not None and (not extraction.control_evidence.strip() or normalise(extraction.control_evidence) not in haystack):
        errors.append(f"control evidence not in answer: {extraction.control_evidence[:80]!r}")
    errors += [f"brand not in answer: {brand.name!r}" for brand in extraction.brands
               if normalise(brand.name) not in haystack and not (named_in_question and "huda" in normalise(brand.name))]
    if named_in_question:
        return errors
    mentions_target = "huda" in haystack
    extracted_target = any("huda" in normalise(brand.name) for brand in extraction.brands) or bool(extraction.claims)
    if mentions_target != extracted_target:
        errors.append(f"target mention disagrees with text search (text={mentions_target}, extraction={extracted_target})")
    return errors


def extract_one(client: anthropic.Anthropic, connection: sqlite3.Connection, job_id: str, question: str, question_type: str,
                answer_text: str, redo_after: str | None = None, control: str | None = None) -> float | None:
    """The cost of this call, or None when the call was held or refused. extractions.cost_usd_estimate accumulates every
    billed call for the answer, so a redo never hides earlier spend."""
    response = paid_calls.send(connection, "extract", job_id, lambda: client.messages.parse(
        model=EXTRACTION_MODEL,
        max_tokens=MAX_OUTPUT_TOKENS,
        system=INSTRUCTIONS,
        messages=[{"role": "user", "content": user_message(question, answer_text, control)}],
        output_format=Extraction,
    ), redo_after)
    if response is None:
        return None
    cost = (response.usage.input_tokens * INPUT_PRICE_PER_MILLION + response.usage.output_tokens * OUTPUT_PRICE_PER_MILLION) / 1e6
    extraction = response.parsed_output
    errors = ["no parsed output: stop_reason " + str(response.stop_reason)] if extraction is None else check_against_answer(extraction, answer_text, question_type, control)
    earlier = connection.execute("SELECT COALESCE(SUM(cost_usd_estimate), 0) FROM extractions WHERE job_id = ?", (job_id,)).fetchone()[0]
    with connection:
        connection.execute(
            "INSERT OR REPLACE INTO extractions VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (job_id, EXTRACTION_MODEL, waves.now(), int(not errors), json.dumps(errors),
             extraction.stance if extraction else None, extraction.control_response if extraction else None,
             response.to_json(), response.usage.input_tokens, response.usage.output_tokens, earlier + cost))
        connection.execute("DELETE FROM brand_mentions WHERE job_id = ?", (job_id,))
        connection.execute("DELETE FROM claims WHERE job_id = ?", (job_id,))
        if extraction:
            connection.executemany("INSERT INTO brand_mentions VALUES (?,?,?,?)",
                                   [(job_id, position, brand.name, int(brand.recommended)) for position, brand in enumerate(extraction.brands, 1)])
            connection.executemany("INSERT INTO claims VALUES (?,?,?,?,?,?)",
                                   [(job_id, index, claim.span, claim.claim, claim.topic, claim.kind) for index, claim in enumerate(extraction.claims, 1)])
        paid_calls.close(connection, "extract", job_id, "ok")
    print(f"{'ok' if not errors else 'FLAGGED'}  {job_id}  brands={len(extraction.brands) if extraction else '-'}  "
          f"claims={len(extraction.claims) if extraction else '-'}  {'; '.join(errors)[:160]}")
    return cost


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--budget", type=float, default=0.0, help="cap on extraction spend in this database, USD")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--redo-flagged", action="store_true", help="extract flagged answers again (a new paid call each)")
    parser.add_argument("--only", nargs="+", help="extract only these job ids")
    parser.add_argument("--redo", action="store_true", help="extract the --only answers again even if already extracted (a new paid call each)")
    parser.add_argument("--wave", type=int, required=True)
    args = parser.parse_args()
    waves.require_writable(args.wave)
    freeze.require(args.wave)

    connection = waves.connect(args.wave, write=True)
    if args.redo and not args.only:
        sys.exit("--redo needs --only.")
    skip_condition = "0" if args.redo else "e.job_id IS NOT NULL AND e.valid = 1" if args.redo_flagged else "e.job_id IS NOT NULL"
    todo = connection.execute(
        f"SELECT a.job_id, j.prompt, j.question_type, j.question_id, a.text FROM answers a JOIN jobs j USING (job_id) LEFT JOIN extractions e USING (job_id)"
        f" WHERE j.wave = ? AND j.status IN ('done', 'incomplete') AND NOT ({skip_condition}) ORDER BY a.job_id", (args.wave,)).fetchall()
    if args.only:
        only = set(args.only)
        todo = [row for row in todo if row[0] in only]
    print(f"{len(todo)} answers to extract, rough cost estimate USD {len(todo) * ESTIMATED_COST_PER_ANSWER:.2f}")
    if args.dry_run:
        return
    if args.budget <= 0:
        sys.exit("Pass --budget in USD.")

    judged_jobs = {job_id for (job_id,) in connection.execute("SELECT job_id FROM verdict_calls")}
    judged = [row[0] for row in todo if row[0] in judged_jobs]
    if judged:
        sys.exit(f"{len(judged)} of these answers are already judged; extracting them again would leave verdicts on old claims. Nothing was sent.")
    finished = dict(connection.execute("SELECT job_id, closed_at FROM paid_calls WHERE stage = 'extract' AND outcome = 'ok'")) \
        if args.redo or args.redo_flagged else {}
    controls = {item["id"]: item.get("control") for item in yaml.safe_load(QUESTIONS_PATH.read_bytes())["brand_named"]}
    client = anthropic.Anthropic(api_key=read_key("ANTHROPIC_CONSOLE_API_KEY"), max_retries=0)
    spent = connection.execute("SELECT COALESCE(SUM(cost_usd_estimate), 0) FROM extractions").fetchone()[0]
    held = 0
    worst_case_call = (12000 * INPUT_PRICE_PER_MILLION + MAX_OUTPUT_TOKENS * OUTPUT_PRICE_PER_MILLION) / 1e6
    for job_id, question, question_type, question_id, answer_text in todo:
        if spent + worst_case_call > args.budget:
            sys.exit(f"Budget reached at USD {spent:.3f}; stopping.")
        cost = extract_one(client, connection, job_id, question, question_type, answer_text, finished.get(job_id), controls.get(question_id))
        held += cost is None
        spent += cost or 0.0
    flagged = connection.execute("SELECT COUNT(*) FROM extractions WHERE valid = 0").fetchone()[0]
    print(f"done; extraction spend USD {spent:.3f}; flagged {flagged}")
    if held:
        sys.exit(f"{held} answers were held or refused and are not extracted; check paid_calls before going on.")


if __name__ == "__main__":
    main()
