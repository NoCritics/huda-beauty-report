"""Map every extracted brand name to a canonical brand, using brand_aliases.yaml. No API calls.

    python canonicalise.py --wave 2   # rebuild the brand_names table and print the merges

Writes table brand_names(name, canonical, is_brand) in the wave's database, one row per distinct name in brand_mentions.
"""
import argparse
import re
from collections import Counter, defaultdict
from pathlib import Path

import yaml

import freeze
import waves

ALIASES_PATH = Path(__file__).parent / "brand_aliases.yaml"


def match_key(name: str) -> str:
    return re.sub(r"[^\w]|_", "", name.casefold())


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--wave", type=int, required=True)
    args = parser.parse_args()
    waves.require_writable(args.wave)
    freeze.require(args.wave)
    config = yaml.safe_load(ALIASES_PATH.read_text(encoding="utf-8"))
    aliases = {match_key(variant): canonical for variant, canonical in config["aliases"].items()}
    not_brands = {match_key(name) for name in config["not_brands"]}

    connection = waves.connect(args.wave, write=True)
    counts = Counter(dict(connection.execute("SELECT name, COUNT(*) FROM brand_mentions GROUP BY name")))
    groups = defaultdict(list)
    for name in counts:
        groups[match_key(name)].append(name)
    label = {key: max(names, key=lambda name: (counts[name], name)) for key, names in groups.items()}

    rows = []
    for key, names in groups.items():
        canonical = aliases.get(key, label[key])
        canonical = label.get(match_key(canonical), canonical)
        rows += [(name, canonical, int(key not in not_brands)) for name in names]

    unused = set(aliases) - set(groups)
    if unused:
        print(f"note: {len(unused)} alias(es) match no extracted name: {sorted(unused)}")

    with connection:
        connection.execute("DELETE FROM brand_names")
        connection.executemany("INSERT INTO brand_names VALUES (?,?,?)", rows)

    merged = defaultdict(list)
    for name, canonical, is_brand in rows:
        merged[(canonical, is_brand)].append(name)
    for (canonical, is_brand), names in sorted(merged.items(), key=lambda item: item[0][0].casefold()):
        if len(names) > 1 or names[0] != canonical or not is_brand:
            print(f"{canonical:28} {'(not a brand) ' if not is_brand else ''}<- {', '.join(sorted(names))}")
    print(f"{len(rows)} names -> {len({canonical for _, canonical, _ in rows})} canonical")


if __name__ == "__main__":
    main()
