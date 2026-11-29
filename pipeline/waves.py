"""Where each wave's data and design files live. Wave 1 is the pilot record and is read-only."""
import datetime
import sqlite3
import sys
from dataclasses import dataclass
from pathlib import Path

PIPELINE = Path(__file__).parent
ROOT = PIPELINE.parent
DATA = ROOT / "data"
STUDY = ROOT / "study"
DUBAI = datetime.timezone(datetime.timedelta(hours=4))


def now() -> str:
    """Every stored timestamp is Dubai time, where the shopper in the prompts is."""
    return datetime.datetime.now(DUBAI).isoformat()


@dataclass(frozen=True)
class Wave:
    number: int
    database: Path
    facts: Path
    sources_directory: Path
    labelling_protocol: Path
    adjudication_protocol: Path
    labels_directory: Path
    freeze_manifest: Path | None
    writable: bool

    @property
    def pilot_database(self) -> Path:
        return self.database.with_stem(self.database.stem + "-pilot")


WAVES = {
    1: Wave(1, DATA / "runs.sqlite", DATA / "facts-v1.0.yaml", DATA / "sources", STUDY / "labelling_protocol.md",
            STUDY / "adjudication_protocol.md", DATA / "labels", None, writable=False),
    2: Wave(2, DATA / "wave2.sqlite", STUDY / "facts-v2.yaml", DATA / "sources-wave2", STUDY / "labelling_protocol_wave2.md",
            STUDY / "adjudication_protocol_wave2.md", DATA / "labels-wave2", DATA / "wave2-freeze.json", writable=True),
}


def wave(number: int) -> Wave:
    return WAVES[number]


def require_writable(number: int) -> None:
    if not wave(number).writable:
        sys.exit(f"wave {number} is read-only; nothing was written.")


def connect(number: int, write: bool, pilot: bool = False) -> sqlite3.Connection:
    selected = wave(number)
    path = selected.pilot_database if pilot else selected.database
    if not write:
        return sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    require_writable(number)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    connection.executescript((PIPELINE / "schema.sql").read_text(encoding="utf-8"))
    return connection
