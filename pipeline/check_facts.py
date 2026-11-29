"""Confirm every fact in a wave's fact sheet against its saved evidence.

    python pipeline/check_facts.py --wave 1    # wave 1: quotes looked up by URL in data/sources/*.json; screenshots must exist
    python pipeline/check_facts.py --wave 2    # wave 2: each fact names its own capture; quotes must be in it, screenshots match sha256
"""
import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

import yaml

import freeze
import waves


def normalise(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def capture_results(path: Path) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8")).get("results", [])


def capture_text(path: Path, url: str) -> str | None:
    for result in capture_results(path):
        if result["url"] == url:
            return normalise(result.get("text") or "")
    return None


def capture_failure(capture: dict, root: Path, sources_directory: Path) -> str | None:
    path = (root / capture["path"]).resolve()
    if not path.is_relative_to(sources_directory.resolve()):
        return f"CAPTURE OUTSIDE {sources_directory}: {capture['path']}"
    if not path.is_file():
        return f"CAPTURE MISSING {path}"
    if hashlib.sha256(path.read_bytes()).hexdigest() != capture.get("sha256"):
        return f"CAPTURE HASH MISMATCH {path}"
    return None


def check_fact(fact: dict, root: Path, legacy_sources: dict[str, str] | None, sources_directory: Path | None = None) -> str | None:
    """None when the fact checks out, else the failure. legacy_sources is the wave 1 URL lookup. Without it (wave 2) every
    fact lists its own captures inside sources_directory, each with a sha256 that must match."""
    if legacy_sources is None:
        if not fact.get("captures"):
            return "NO CAPTURE named for this fact"
        failure = next(filter(None, (capture_failure(capture, root, sources_directory) for capture in fact["captures"])), None)
        if failure:
            return failure
        if fact.get("source_type") == "screenshot":
            return None
        texts = [capture_text(root / capture["path"], fact["source_url"]) for capture in fact["captures"]]
        text = " ".join(filter(None, texts)) or None
    elif fact.get("source_type") == "screenshot":
        path = root / fact["screenshot"]
        return None if path.is_file() else f"SCREENSHOT MISSING {path}"
    else:
        text = legacy_sources.get(fact["source_url"])
    if text is None:
        return f"NO SAVED SOURCE for {fact['source_url']}"
    if normalise(fact["quote"]) not in text:
        return f"QUOTE NOT FOUND in {fact['source_url']}"
    return None


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--wave", type=int, required=True)
    args = parser.parse_args()
    selected = waves.wave(args.wave)
    if selected.freeze_manifest and selected.freeze_manifest.exists():
        freeze.require(args.wave)

    legacy_sources = None
    if args.wave == 1:
        legacy_sources = {result["url"]: normalise(result.get("text") or "")
                          for path in selected.sources_directory.glob("*.json") for result in capture_results(path)}

    facts = yaml.safe_load(selected.facts.read_text(encoding="utf-8"))["facts"]
    failures = 0
    for fact in facts:
        failure = check_fact(fact, waves.ROOT, legacy_sources, selected.sources_directory)
        print(f"{fact['id']}: {failure or 'ok'}")
        failures += failure is not None

    print(f"{len(facts) - failures} of {len(facts)} quotes verified")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
