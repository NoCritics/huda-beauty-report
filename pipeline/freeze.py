"""Freeze everything that defines a wave's measurement, before collection, and check it at every later stage.

    python pipeline/freeze.py --wave 2    # writes data/wave2-freeze.json once; refuses to overwrite

Every wave 2 stage (collect, extract, canonicalise, verify, label_sample, adjudicate, run_analysis) calls require() first
and stops, naming the files, if any frozen file differs from its hash. check_facts.py is not guarded: it runs before the
freeze and writes nothing.
"""
import argparse
import hashlib
import json
import sys

import waves

FROZEN_FILES = (
    "study/questions.yaml", "study/facts-v2.yaml", "study/brand_aliases.yaml", "study/labelling_protocol_wave2.md",
    "study/adjudication_protocol_wave2.md", "pipeline/analysis.sql", "pipeline/schema.sql", "pipeline/waves.py",
    "pipeline/paid_calls.py", "pipeline/freeze.py", "pipeline/endpoints.py", "pipeline/collect.py", "pipeline/extract.py",
    "pipeline/canonicalise.py", "pipeline/verify.py", "pipeline/check_facts.py", "pipeline/label_sample.py",
    "pipeline/adjudicate.py", "pipeline/run_analysis.py", "pipeline/labelling/label_page.html",
    "pipeline/labelling/adjudicate_page.html",
)


def file_hash(name: str) -> str:
    return hashlib.sha256((waves.ROOT / name).read_bytes()).hexdigest()


def write_manifest(wave_number: int) -> dict:
    manifest = {"wave": wave_number, "frozen_at": waves.now(),
                "files": {name: file_hash(name) for name in FROZEN_FILES}}
    waves.wave(wave_number).freeze_manifest.write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    return manifest


def changed_files(wave_number: int) -> list[str]:
    path = waves.wave(wave_number).freeze_manifest
    if not path.is_file():
        return ["<manifest missing>"]
    frozen = json.loads(path.read_text(encoding="utf-8"))["files"]
    missing = [f"{name} (not in the manifest)" for name in FROZEN_FILES if name not in frozen]
    return missing + [name for name in sorted(frozen) if not (waves.ROOT / name).is_file() or file_hash(name) != frozen[name]]


def require(wave_number: int) -> None:
    if waves.wave(wave_number).freeze_manifest is None:
        return
    changed = changed_files(wave_number)
    if changed:
        sys.exit(f"Wave {wave_number} is frozen and these files differ from the freeze: {', '.join(changed)}. Nothing was sent or written.")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--wave", type=int, required=True)
    args = parser.parse_args()
    waves.require_writable(args.wave)
    if waves.wave(args.wave).freeze_manifest.exists():
        sys.exit(f"{waves.wave(args.wave).freeze_manifest} exists; a wave is frozen once.")
    manifest = write_manifest(args.wave)
    print(f"froze {len(manifest['files'])} files into {waves.wave(args.wave).freeze_manifest}")


if __name__ == "__main__":
    main()
