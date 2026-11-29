"""Export wave 1 summaries from data/runs.sqlite to export/dashboard/*.csv for the wave 1 dashboard. No API calls.

    python dashboard_export.py [--wave 1]

answers.csv   one row per collected answer: metadata and counts only, no answer text
mentions.csv  discovery prompts: answers per prompt and endpoint, and how many contain "huda" (plain text match)
domains.csv   per endpoint and source domain: answers that retrieved at least one page from that domain
attempts.csv  failure ledger: HTTP attempts per endpoint and outcome
"""
import argparse
import csv
import json
from collections import Counter
from pathlib import Path
from urllib.parse import urlparse

import freeze
import waves



def domain_of(source: dict, endpoint: str) -> str:
    # Gemini returns vertexaisearch redirect URLs; the real domain is in the title.
    host = source.get("title", "") if endpoint == "google" else urlparse(source.get("url", "")).hostname or ""
    host = host.lower().strip()
    return host.removeprefix("www.")


def write_csv(directory: Path, name: str, header: list[str], rows: list) -> None:
    with open(directory / name, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        writer.writerows(rows)
    print(f"{name}: {len(rows)} rows")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--wave", type=int, required=True)
    args = parser.parse_args()
    waves.require_writable(args.wave)
    freeze.require(args.wave)
    output_directory = waves.wave(args.wave).export_directory
    output_directory.mkdir(parents=True, exist_ok=True)
    connection = waves.connect(args.wave, write=False)

    answers = connection.execute(
        "SELECT j.job_id, j.arm, j.question_id, j.question_type, j.endpoint, j.model, j.search, j.run_index,"
        " a.search_count, a.citations_json, a.retrieved_json, LENGTH(a.text), instr(lower(a.text), 'huda') > 0,"
        " a.input_tokens, a.output_tokens, a.reasoning_tokens, a.finish_reason, a.cost_usd_estimate, t.latency_s"
        " FROM answers a JOIN jobs j USING (job_id) JOIN attempts t ON t.attempt_id = a.attempt_id"
        " WHERE j.wave = ? AND j.status = 'done' ORDER BY j.job_id", (args.wave,)).fetchall()
    write_csv(output_directory, "answers.csv",
              ["job_id", "arm", "question_id", "question_type", "endpoint", "model", "search_offered", "run_index",
               "searches", "cited_sources", "retrieved_sources", "answer_characters", "mentions_huda",
               "input_tokens", "output_tokens", "reasoning_tokens", "finish_reason", "cost_usd_estimate", "latency_s"],
              [(*row[:9], len(json.loads(row[9])), len(json.loads(row[10])), row[11], int(row[12]), *row[13:17],
                round(row[17], 5), round(row[18], 2)) for row in answers])

    mentions = connection.execute(
        "SELECT j.question_id, j.prompt, j.endpoint, COUNT(*), SUM(instr(lower(a.text), 'huda') > 0)"
        " FROM answers a JOIN jobs j USING (job_id) WHERE j.wave = ? AND j.arm = 'instability' AND j.status = 'done'"
        " GROUP BY 1, 2, 3 ORDER BY 1, 3", (args.wave,)).fetchall()
    write_csv(output_directory, "mentions.csv", ["question_id", "prompt", "endpoint", "answers", "mentions_huda"], mentions)

    domain_counts = Counter()
    for job_id, arm, question_id, question_type, endpoint, *rest in answers:
        retrieved = json.loads(rest[5])
        for domain in {domain_of(source, endpoint) for source in retrieved} - {""}:
            domain_counts[(endpoint, domain)] += 1
    write_csv(output_directory, "domains.csv", ["endpoint", "domain", "answers_retrieving"],
              sorted(((endpoint, domain, count) for (endpoint, domain), count in domain_counts.items()),
                     key=lambda row: (row[0], -row[2], row[1])))

    attempts = connection.execute(
        "SELECT j.endpoint, t.outcome, COUNT(*) FROM attempts t JOIN jobs j USING (job_id)"
        " WHERE j.wave = ? GROUP BY 1, 2 ORDER BY 1, 2", (args.wave,)).fetchall()
    write_csv(output_directory, "attempts.csv", ["endpoint", "outcome", "attempts"], attempts)


if __name__ == "__main__":
    main()
