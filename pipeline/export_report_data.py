"""Bundle both waves' query outputs into export/report-data.json, the data embedded in the two HTML reports. No API calls.

    python pipeline/export_report_data.py [--output PATH]

Reads data/analysis-wave1.txt and data/analysis-wave2.txt (written by run_analysis.py), analysis.sql, questions.yaml and
both fact sheets. Values stay the exact strings run_analysis.py printed; nothing is recomputed.
"""
import argparse
import json
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent

# Query comments written for wave 1 whose counts do not hold for wave 2.
STALE_COMMENTS = {
    "verdict_totals_judge_vs_corrected": "The comment's 934 claims and 80 labels are wave 1. Wave 2 has 1,192 judged claims and "
        "110 labels. human_estimate is rounded to whole claims, so its rows need not add up to the frame.",
    "verdicts_by_question": "The comment's 'search off is 1 run' is wave 1. Wave 2 ran 3 search-off runs per prompt.",
}


def parse_outputs(path: Path) -> dict:
    """run_analysis.py prints each query as '== name', a header, then rows padded to fixed column widths."""
    queries = {}
    for block in re.split(r"^== ", path.read_text(encoding="utf-8"), flags=re.MULTILINE)[1:]:
        lines = block.split("\n")
        header = lines[1]
        starts = [match.start() for match in re.finditer(r"(?:(?<=^)|(?<=  ))\S", header)]
        ends = starts[1:] + [None]
        rows = [[line[start:end].strip() if start < len(line) else "" for start, end in zip(starts, ends)]
                for line in lines[2:] if line.strip()]
        queries[lines[0].strip()] = {"columns": [header[start:].split("  ")[0].strip() for start in starts], "rows": rows}
    return queries


def query_definitions(path: Path) -> dict:
    """Each query's comment and SQL, without the section banner comments that follow it."""
    definitions = {}
    for block in re.split(r"^-- name: ", path.read_text(encoding="utf-8"), flags=re.MULTILINE)[1:]:
        name, _, body = block.partition("\n")
        lines = body.rstrip().split("\n")
        while lines and (not lines[-1].strip() or lines[-1].startswith("-- ")):
            lines.pop()
        definitions[name.strip()] = "\n".join(lines)
    return definitions


def fact_sheet(path: Path) -> dict:
    content = yaml.safe_load(path.read_text(encoding="utf-8"))
    return {
        "version": content["version"],
        "date_read": content["date_read"],
        "facts": [{key: fact[key] for key in ("id", "topic", "statement")} for fact in content["facts"]],
        "absences": [{key: item[key] for key in ("id", "topic", "statement")} for item in content.get("absences", [])],
        "gaps": [{"id": gap.get("id", ""), "topic": gap["topic"], "note": gap["note"]} for gap in content.get("gaps", [])],
    }


def build() -> dict:
    questions = yaml.safe_load((ROOT / "study" / "questions.yaml").read_text(encoding="utf-8"))
    bundle = {
        "about": "Every named query in analysis.sql, run read-only against each wave's frozen database by run_analysis.py. "
                 "Copied from data/analysis-wave1.txt and data/analysis-wave2.txt. Values are the exact printed strings; "
                 "an empty string is an empty cell (for example no Wilson interval where a stratum was labelled in full). "
                 "Each query carries its SQL, run with :wave set to the wave. The SQL comments were written for wave 1: counts in them "
                 "(934 claims, 80 labels, 14 contradictions, 1 search-off run, facts.yaml v1.0) are wave 1 values; for wave 2 the "
                 "rows and report.md hold, not the comment. NULL prints as an empty cell.",
        "waves": {
            "1": {"collected": "2026-11-22", "fact_sheet": "v1.0", "queries": parse_outputs(ROOT / "data/analysis-wave1.txt")},
            "2": {"collected": "2026-11-26", "fact_sheet": "v2.0", "queries": parse_outputs(ROOT / "data/analysis-wave2.txt")},
        },
        "reference": {
            "about": "Text only, no figures: prompt wording from questions.yaml (same wording in both waves), and fact, absence and "
                     "gap statements from facts.yaml (sheet v1.0, wave 1) and facts-v2.yaml (sheet v2.0, wave 2). Quotes, sources "
                     "and capture hashes are left out; the fact ids match the `facts` column of [contradictions].",
            "rank_of_brands": "In [mention_by_prompt], one entry per answer that names Huda Beauty: its position in order of first "
                              "mention / the number of distinct brands in that answer. 4/9 means fourth of nine.",
            "prompts": [{"id": item["id"], "kind": "discovery", "category": item["category"],
                         "expected_mention": item["expected_mention"], "text": item["en"]} for item in questions["discovery"]]
                       + [{"id": item["id"], "kind": "brand_named", "topic": item["topic"], "text": item["en"]}
                          for item in questions["brand_named"]],
            "fact_sheets": {"1": fact_sheet(ROOT / "study" / "facts.yaml"), "2": fact_sheet(ROOT / "study" / "facts-v2.yaml")},
        },
    }
    definitions = query_definitions(ROOT / "pipeline" / "analysis.sql")
    for wave in bundle["waves"].values():
        for name, query in wave["queries"].items():
            query["sql"] = definitions[name]
            if name in STALE_COMMENTS:
                query["note"] = STALE_COMMENTS[name]
    return bundle


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=ROOT / "export/report-data.json")
    args = parser.parse_args()
    args.output.write_text(json.dumps(build(), ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"wrote {args.output}")


if __name__ == "__main__":
    main()
