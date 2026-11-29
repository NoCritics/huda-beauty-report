"""Select the adjudication items defined in adjudication_protocol.md, and import the results. No API calls.

    python pipeline/adjudicate.py --wave 2                  # writes the wave's adjudication_items.json and page
    python pipeline/adjudicate.py --wave 2 --import FILE    # load exported results (JSON list) into table adjudications
"""
import argparse
import hashlib
import json
import sqlite3
import sys
from pathlib import Path

import freeze
import waves
from label_sample import sheet_payload, write_page

ITEMS_NAME = "adjudication_items.json"
VERDICTS = {"aligned", "partly_aligned", "contradicts", "unverifiable"}
EXTRACTIONS = {"yes", "partly", "no"}
TEMPLATE = waves.PIPELINE / "labelling" / "adjudicate_page.html"


def select_items(connection: sqlite3.Connection, wave_number: int, items_path: Path, protocol_sha256: str) -> None:
    rows = connection.execute(
        "SELECT h.item_id, h.human_verdict != v.verdict, h.extraction != 'yes', j.prompt, c.claim, c.span, a.text,"
        " h.human_verdict, h.extraction, h.note, v.verdict, v.fact_ids_json, v.evidence_quote, v.reason"
        " FROM hand_labels h JOIN verdicts v USING (job_id, claim_index) JOIN claims c USING (job_id, claim_index)"
        " JOIN jobs j USING (job_id) JOIN answers a USING (job_id)"
        " WHERE h.human_verdict != v.verdict OR h.extraction != 'yes' ORDER BY CAST(SUBSTR(h.item_id, 2) AS INTEGER)").fetchall()
    items = [{"item_id": item_id, "review_verdict": bool(review_verdict), "review_extraction": bool(review_extraction),
              "question": question, "claim": claim, "span": span, "answer": answer,
              "blind": {"verdict": human_verdict, "extraction": extraction, "note": note},
              "judge": {"verdict": verdict, "fact_ids": json.loads(fact_ids), "evidence_quote": evidence_quote, "reason": reason}}
             for item_id, review_verdict, review_extraction, question, claim, span, answer, human_verdict, extraction, note,
                 verdict, fact_ids, evidence_quote, reason in rows]
    items_path.parent.mkdir(parents=True, exist_ok=True)
    items_path.write_text(json.dumps({"protocol_sha256": protocol_sha256, "items": items}, indent=1, ensure_ascii=False), encoding="utf-8")
    write_page(TEMPLATE, {"protocol_sha256": protocol_sha256, "store_collection": f"adjudications_wave{wave_number}", "items": items,
                          "sheet": sheet_payload(waves.wave(wave_number).facts)}, items_path.parent / "adjudicate_page.html")
    print(f"{len(items)} items: {sum(item['review_verdict'] for item in items)} verdict reviews,"
          f" {sum(item['review_extraction'] for item in items)} extraction reviews")


def import_results(connection: sqlite3.Connection, items_path: Path, results_path: Path, protocol_sha256: str) -> None:
    items = {item["item_id"]: item for item in json.loads(items_path.read_text(encoding="utf-8"))["items"]}
    results = {result["item_id"]: result for result in json.loads(results_path.read_text(encoding="utf-8"))}
    foreign = sorted(item_id for item_id, result in results.items() if result.get("protocol_sha256") != protocol_sha256)
    if foreign:
        sys.exit(f"{len(foreign)} results were made under a different protocol than the current one: {foreign[:5]}. Nothing imported.")
    incomplete = sorted(item_id for item_id, item in items.items() if item_id in results and (
        (item["review_verdict"] and results[item_id].get("verdict") not in VERDICTS)
        or (item["review_extraction"] and results[item_id].get("extraction") not in EXTRACTIONS)))
    if incomplete:
        sys.exit(f"{len(incomplete)} reviewed items have no valid final verdict or extraction label: {incomplete[:5]}. Nothing imported.")
    missing = sorted(set(items) - set(results))
    if missing:
        sys.exit(f"{len(missing)} items have no result: {missing}")
    with connection:
        connection.execute("DELETE FROM adjudications")
        connection.executemany("INSERT INTO adjudications VALUES (?,?,?,?,?,?)", [
            (item_id, results[item_id].get("verdict") if item["review_verdict"] else None,
             results[item_id].get("extraction") if item["review_extraction"] else None,
             results[item_id].get("note", ""), results[item_id].get("adjudicated_at"), protocol_sha256)
            for item_id, item in items.items()])
    print(f"imported {len(items)} adjudications")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--wave", type=int, required=True)
    parser.add_argument("--import", dest="import_path", type=Path)
    args = parser.parse_args()
    waves.require_writable(args.wave)
    freeze.require(args.wave)
    selected = waves.wave(args.wave)
    protocol_sha256 = hashlib.sha256(selected.adjudication_protocol.read_bytes()).hexdigest()
    items_path = selected.labels_directory / ITEMS_NAME
    if args.import_path:
        import_results(waves.connect(args.wave, write=True), items_path, args.import_path, protocol_sha256)
        return
    if items_path.exists():
        sys.exit(f"{items_path} exists; the items are selected once.")
    connection = waves.connect(args.wave, write=False)
    drawn = len(json.loads((selected.labels_directory / "key.json").read_text(encoding="utf-8"))["items"])
    imported = connection.execute("SELECT COUNT(*) FROM hand_labels").fetchone()[0]
    if imported != drawn:
        sys.exit(f"{imported} of {drawn} blind labels are imported; import all of them before selecting items. Nothing was written.")
    select_items(connection, args.wave, items_path, protocol_sha256)


if __name__ == "__main__":
    main()
