"""Run every named query in analysis.sql against a wave's database, read-only, and print the results. No API calls.

    python pipeline/run_analysis.py --wave 1                  # all queries
    python pipeline/run_analysis.py --wave 1 judge_confusion  # only the named ones
"""
import argparse
import re
import sys
from pathlib import Path

import freeze
import waves

ANALYSIS_PATH = Path(__file__).parent / "analysis.sql"
# Queries with no verdict content: the only ones shown to the labeller before the blind labels are imported.
BEFORE_LABELLING = ("run_provenance", "collection_ledger", "pipeline_ledger", "pipeline_flag_counts", "search_use",
                    "search_tool_errors", "spend_estimate")


def load_queries() -> dict[str, str]:
    blocks = re.split(r"^-- name: (\w+)\s*$", ANALYSIS_PATH.read_text(encoding="utf-8"), flags=re.MULTILINE)[1:]
    return dict(zip(blocks[::2], blocks[1::2]))


def main() -> None:
    queries = load_queries()
    parser = argparse.ArgumentParser()
    parser.add_argument("--wave", type=int, required=True)
    parser.add_argument("--before-labelling", action="store_true", help="only the queries with no verdict content")
    parser.add_argument("names", nargs="*", help="query names; all when none are given")
    args = parser.parse_args()
    freeze.require(args.wave)
    connection = waves.connect(args.wave, write=False)
    blind = args.before_labelling or connection.execute("SELECT COUNT(*) FROM hand_labels").fetchone()[0] == 0
    unsafe = sorted(set(args.names) - set(BEFORE_LABELLING))
    if blind and unsafe:
        sys.exit(f"No blind labels are imported yet, so only queries without verdict content can run; not {', '.join(unsafe)}.")
    for name in args.names or (BEFORE_LABELLING if blind else list(queries)):
        cursor = connection.execute(queries[name], {"wave": args.wave})
        columns = [column[0] for column in cursor.description]
        rows = [[("" if value is None else str(value)) for value in row] for row in cursor.fetchall()]
        widths = [max(len(text) for text in [column] + [row[position] for row in rows]) for position, column in enumerate(columns)]
        print(f"\n== {name}")
        print("  ".join(column.ljust(width) for column, width in zip(columns, widths)))
        for row in rows:
            print("  ".join(value.ljust(width) for value, width in zip(row, widths)))


if __name__ == "__main__":
    main()
