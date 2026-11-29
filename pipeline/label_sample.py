"""Draw the blind hand-label sample defined in the wave's labelling protocol, and build the labelling page. No API calls.

    python pipeline/label_sample.py --wave 2                # writes key.json, items.json and label_page.html; refuses to overwrite
    python pipeline/label_sample.py --wave 2 --import FILE  # load exported labels (JSON list) into table hand_labels

key.json links each opaque item id to its claim and stratum and stays local; it is not shown to the labeller.
items.json and the page carry the question, claim, the answer's words and the full answer only. The console says how
many items were drawn and nothing about strata or verdicts.
"""
import argparse
import hashlib
import json
import random
import re
import sqlite3
import sys
from pathlib import Path
from typing import NamedTuple

import yaml

import freeze
import waves

TEMPLATE = waves.PIPELINE / "labelling" / "label_page.html"
SILENCE = re.compile(r"does not (say|state|mention|confirm)|not explicitly|not confirm", re.IGNORECASE)
# None means census: the whole stratum is labelled. Order matters: it is the order the generator is used in.
TARGETS = {"contradicts": None, "partly_aligned_silence": None, "partly_aligned_other": 15, "aligned": 16, "unverifiable": 16}
CENSUS_LIMIT = 60
CLAIM_ERROR = re.compile(r"claim (\d+): ")


class ClaimRow(NamedTuple):
    job_id: str
    claim_index: int
    verdict: str
    reason: str
    valid_extraction: bool


class SampledClaim(NamedTuple):
    job_id: str
    claim_index: int
    stratum: str
    stratum_population: int
    census: bool


def stratum(verdict: str, reason: str) -> str:
    if verdict != "partly_aligned":
        return verdict
    return "partly_aligned_silence" if SILENCE.search(reason) else "partly_aligned_other"


def draw_sample(rows: list[ClaimRow], targets: dict[str, int | None], seed: int) -> list[SampledClaim]:
    """Simple random sampling within verdict strata, as in wave 1, in display order. A stratum no larger than its target
    is taken whole."""
    strata: dict[str, list[ClaimRow]] = {name: [] for name in targets}
    for row in rows:
        if row.valid_extraction:
            strata[stratum(row.verdict, row.reason)].append(row)
    generator = random.Random(seed)
    chosen = []
    for name, target in targets.items():
        members = sorted(strata[name])
        census = target is None or len(members) <= target
        picked = members if census else generator.sample(members, target)
        chosen += [SampledClaim(row.job_id, row.claim_index, name, len(members), census) for row in picked]
    generator.shuffle(chosen)
    return chosen


def write_page(template: Path, payload: dict, output: Path) -> None:
    page = template.read_text(encoding="utf-8")
    if page.count("/*PAYLOAD*/") != 1:
        sys.exit(f"{template} must contain exactly one /*PAYLOAD*/ marker.")
    output.write_text(page.replace("/*PAYLOAD*/", json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")), encoding="utf-8")


def sheet_payload(facts_path: Path) -> dict:
    sheet = yaml.safe_load(facts_path.read_text(encoding="utf-8"))
    entries = [{"id": entry["id"], "topic": entry["topic"], "statement": entry["statement"], "quote": entry.get("quote", ""),
                "source_url": entry.get("source_url", ""),
                "source_note": entry.get("source_published") or entry.get("observed_by") or entry.get("method", "")}
               for entry in sheet["facts"] + sheet["absences"]]
    return {"version": sheet["version"], "date_read": sheet["date_read"], "entries": entries, "gaps": sheet["gaps"]}


def pipeline_gaps(connection: sqlite3.Connection, wave_number: int) -> list[str]:
    """Reasons the frame is not complete yet. Counts only: nothing here names a verdict or a stratum."""
    checks = {
        "jobs not finished (status other than done or incomplete)":
            "SELECT COUNT(*) FROM jobs WHERE wave = ? AND status NOT IN ('done', 'incomplete')",
        "answers not extracted":
            "SELECT COUNT(*) FROM answers a JOIN jobs j USING (job_id) LEFT JOIN extractions e USING (job_id) WHERE j.wave = ? AND e.job_id IS NULL",
    }
    gaps = []
    for reason, query in checks.items():
        count = connection.execute(query, (wave_number,)).fetchone()[0]
        if count:
            gaps.append(f"{count} {reason}")
    unplaced = flagged_judge_errors(connection, wave_number)[1]
    if unplaced:
        gaps.append(f"{unplaced} flagged judge calls with an error that names no claim; judge them again before drawing")
    return gaps


def flagged_judge_errors(connection: sqlite3.Connection, wave_number: int) -> tuple[set[tuple[str, int]], int]:
    """Claims that a flagged judge call's own errors name (left out of the frame), and the number of flagged calls with an
    error that names no claim (these stop the draw). Decided 2026-11-26, after collection and before any draw."""
    named, unplaced = set(), 0
    for job_id, errors_json in connection.execute(
            "SELECT v.job_id, v.errors_json FROM verdict_calls v JOIN jobs j USING (job_id) WHERE j.wave = ? AND v.valid = 0", (wave_number,)):
        indexes = [CLAIM_ERROR.match(error) for error in json.loads(errors_json)]
        unplaced += not all(indexes)
        named |= {(job_id, int(match.group(1))) for match in indexes if match}
    return named, unplaced


def draw(connection: sqlite3.Connection, wave_number: int, labels_directory: Path, protocol_sha256: str,
         items_approved: int | None = None) -> None:
    gaps = pipeline_gaps(connection, wave_number)
    if gaps:
        sys.exit("The frame is not complete, so nothing was drawn: " + "; ".join(gaps) + ".")
    frame = connection.execute(
        "SELECT c.job_id, c.claim_index, v.verdict, v.reason, j.prompt, c.claim, c.span, a.text FROM claims c"
        " JOIN extractions e USING (job_id) JOIN jobs j USING (job_id) JOIN answers a USING (job_id)"
        " LEFT JOIN verdicts v USING (job_id, claim_index)"
        " WHERE j.wave = ? AND c.kind = 'fact' AND e.valid = 1 ORDER BY c.job_id, c.claim_index", (wave_number,)).fetchall()
    left_out = flagged_judge_errors(connection, wave_number)[0]
    frame = [row for row in frame if (row[0], row[1]) not in left_out]
    unjudged = sum(row[2] is None for row in frame)
    if unjudged:
        sys.exit(f"{unjudged} valid fact claims have no verdict; judge them before drawing. Nothing was drawn.")
    started_at = connection.execute("SELECT MIN(started_at) FROM runs WHERE wave = ?", (wave_number,)).fetchone()[0]
    seed = int(started_at[:10].replace("-", ""))
    details = {(row[0], row[1]): row[4:] for row in frame}
    chosen = draw_sample([ClaimRow(row[0], row[1], row[2], row[3], True) for row in frame], TARGETS, seed)
    if sum(TARGETS[pick.stratum] is None for pick in chosen) > CENSUS_LIMIT and items_approved != len(chosen):
        sys.exit(f"The census strata hold more than {CENSUS_LIMIT} claims; ask the user before labelling this many. Nothing was drawn.")

    key, items = [], []
    for number, pick in enumerate(chosen, start=1):
        item_id = f"L{number:02d}"
        question, claim, span, answer = details[(pick.job_id, pick.claim_index)]
        key.append({"item_id": item_id, **pick._asdict()})
        items.append({"item_id": item_id, "question": question, "claim": claim, "span": span, "answer": answer})

    strata = {name: {"population": next((pick.stratum_population for pick in chosen if pick.stratum == name), 0),
                     "sampled": sum(pick.stratum == name for pick in chosen)} for name in TARGETS}
    labels_directory.mkdir(parents=True, exist_ok=True)
    (labels_directory / "key.json").write_text(json.dumps({"protocol_sha256": protocol_sha256, "seed": seed, "frame": len(frame),
                                                           "left_out_by_judge_flag": sorted(left_out),
                                                           "items_approved_by_user": items_approved,
                                                           "strata": strata, "items": key}, indent=1), encoding="utf-8")
    (labels_directory / "items.json").write_text(json.dumps({"protocol_sha256": protocol_sha256, "items": items}, indent=1, ensure_ascii=False),
                                                 encoding="utf-8")
    write_page(TEMPLATE, {"protocol_sha256": protocol_sha256, "run_date": started_at[:10], "store_collection": f"labels_wave{wave_number}",
                          "items": items, "sheet": sheet_payload(waves.wave(wave_number).facts)}, labels_directory / "label_page.html")
    print(f"{len(items)} items drawn; page at {labels_directory / 'label_page.html'}")


def import_labels(connection: sqlite3.Connection, labels_directory: Path, labels_path: Path, protocol_sha256: str) -> None:
    key = {entry["item_id"]: entry for entry in json.loads((labels_directory / "key.json").read_text(encoding="utf-8"))["items"]}
    labels = json.loads(labels_path.read_text(encoding="utf-8"))
    foreign = sorted(label["item_id"] for label in labels if label.get("protocol_sha256") != protocol_sha256)
    if foreign:
        sys.exit(f"{len(foreign)} labels were made under a different protocol than the current one: {foreign[:5]}. Nothing imported.")
    missing = sorted(set(key) - {label["item_id"] for label in labels})
    if missing:
        sys.exit(f"{len(missing)} items have no label: {missing}")
    with connection:
        connection.execute("DELETE FROM hand_labels")
        connection.executemany("INSERT INTO hand_labels VALUES (?,?,?,?,?,?,?,?,?,?,?)", [
            (label["item_id"], key[label["item_id"]]["job_id"], key[label["item_id"]]["claim_index"], key[label["item_id"]]["stratum"],
             key[label["item_id"]]["stratum_population"], label["verdict"], label["extraction"], json.dumps(label.get("fact_ids", [])),
             label.get("note", ""), label.get("labelled_at"), protocol_sha256) for label in labels if label["item_id"] in key])
    print(f"imported {len(key)} labels")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--wave", type=int, required=True)
    parser.add_argument("--import", dest="import_path", type=Path)
    parser.add_argument("--items-approved", type=int, help="the item count the user approved after a census-limit stop")
    args = parser.parse_args()
    waves.require_writable(args.wave)
    freeze.require(args.wave)
    selected = waves.wave(args.wave)
    protocol_sha256 = hashlib.sha256(selected.labelling_protocol.read_bytes()).hexdigest()
    if args.import_path:
        import_labels(waves.connect(args.wave, write=True), selected.labels_directory, args.import_path, protocol_sha256)
        return
    if (selected.labels_directory / "key.json").exists():
        sys.exit(f"{selected.labels_directory / 'key.json'} exists; the sample is drawn once.")
    draw(waves.connect(args.wave, write=False), args.wave, selected.labels_directory, protocol_sha256, args.items_approved)


if __name__ == "__main__":
    main()
