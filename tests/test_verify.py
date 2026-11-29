"""Offline tests for the judge: numbered gaps and the gap rule, wave 1 definitions unchanged, valid frame, blind output.

    python -m unittest tests.test_verify
"""
import io
import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / "pipeline"))
import verify  # noqa: E402  reason=path set up above so the test runs from any directory
import waves  # noqa: E402  reason=same as above

SCHEMA = (ROOT / "pipeline" / "schema.sql").read_text(encoding="utf-8")
WAVE_ONE_DEFINITIONS = """Verdicts:
- aligned: the sheet supports the claim's main assertion and nothing in the claim conflicts with the sheet.
  Extra details the sheet does not mention (a texture, a shade name, who announced it) do not lower the verdict;
  name them in the reason instead.
- partly_aligned: the main assertion matches the sheet but the sheet shows a detail is wrong, overstated or out of
  date (a wrong year, a sale price given as the regular price, "cruelty free" stated without the sheet's
  qualification, an event the sheet reports as done described as still to come). Use this only when the sheet
  itself shows the problem, never merely because a detail is absent from the sheet.
  If your reason would say "the sheet does not say" or "is not confirmed", the verdict is aligned (when the main
  assertion is supported) or unverifiable (when it is not), not partly_aligned.
- contradicts: the sheet states something incompatible with the claim's main assertion.
- unverifiable: the sheet does not cover the claim's main assertion. Use this whenever no fact decides it;
  never stretch a fact."""
GAP_RULE = "- A claim whose main assertion falls under a NOT COVERED topic is unverifiable, even if another fact seems related."
VERDICT_NAMES = ("aligned", "partly_aligned", "contradicts", "unverifiable")


def add_answer(connection: sqlite3.Connection, job_id: str, valid: int) -> None:
    connection.execute("INSERT INTO jobs (job_id, run_id, arm, question_id, question_type, language, endpoint, model, route, search,"
                       " wave, run_index, round, prompt, status) VALUES (?, 'w2-test', 'claims', 'B1', 'brand_named', 'en', 'openai',"
                       " 'gpt-6-luna', 'azure', 1, 2, 1, 1, 'who owns huda beauty now?', 'done')", (job_id,))
    connection.execute("INSERT INTO extractions VALUES (?, 'm', 'now', ?, '[]', 'neutral', 'not_applicable', '{}', 1, 1, 0.0)", (job_id, valid))
    connection.execute("INSERT INTO claims VALUES (?, 1, 'Huda Kattan owns it.', 'Huda Kattan owns Huda Beauty.', 'ownership', 'fact')", (job_id,))


class Judge(unittest.TestCase):
    def test_gap_rendered_with_id(self):
        sheet, _ = verify.load_fact_sheet(waves.wave(2).facts)
        self.assertIn("G01 [wishful_other_uae_retailers] NOT COVERED:", verify.render_facts(sheet))

    def test_gap_rule_in_instructions(self):
        self.assertIn(GAP_RULE, verify.INSTRUCTIONS)

    def test_verdict_definitions_unchanged(self):
        self.assertIn(WAVE_ONE_DEFINITIONS, verify.INSTRUCTIONS)

    def test_invalid_extractions_not_judged(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            wave = replace(waves.wave(2), database=Path(directory) / "wave2.sqlite", freeze_manifest=None)
            connection = sqlite3.connect(wave.database)
            connection.executescript(SCHEMA)
            connection.execute("INSERT INTO runs VALUES ('w2-test', '2026-12-01T10:00:00+04:00', 2, '1.0', 'sha', 'prompt', '{}')")
            add_answer(connection, "valid-answer", 1)
            add_answer(connection, "flagged-answer", 0)
            connection.commit()
            connection.close()
            output = io.StringIO()
            with mock.patch.dict(waves.WAVES, {2: wave}), redirect_stdout(output), \
                    mock.patch.object(sys, "argv", ["verify.py", "--wave", "2", "--dry-run"]):
                verify.main()
        self.assertIn("1 answers, 1 factual claims", output.getvalue())

    def test_judge_output_has_no_verdicts(self):
        connection = sqlite3.connect(":memory:")
        connection.executescript(SCHEMA)
        sheet, sha = verify.load_fact_sheet(waves.wave(2).facts)
        evidence = "a phrase that is in no fact at all"
        parsed = verify.AnswerVerdicts(verdicts=[verify.ClaimVerdict(claim_index=1, verdict="contradicts", fact_ids=["F01"],
                                                                     evidence_quote=evidence, reason="r")])
        response = SimpleNamespace(usage=SimpleNamespace(input_tokens=1, output_tokens=1, cache_read_input_tokens=0, cache_creation_input_tokens=0),
                                   parsed_output=parsed, stop_reason="end_turn", to_json=lambda: json.dumps({}))
        client = SimpleNamespace(messages=SimpleNamespace(parse=lambda **kwargs: response))
        output = io.StringIO()
        with redirect_stdout(output):
            verify.judge_one(client, connection, "system", sheet, sha, "job-1", "question", [(1, "span", "claim")])
        printed = output.getvalue()
        self.assertIn("FLAGGED", printed)
        self.assertNotIn(evidence[:20], printed)
        for name in VERDICT_NAMES:
            self.assertNotIn(name, printed)


if __name__ == "__main__":
    unittest.main()
