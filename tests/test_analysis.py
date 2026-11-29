"""Offline tests for analysis.sql: wave as a parameter, the answer-cluster interval, and the before-labelling view.

    python -m unittest tests.test_analysis
"""
import io
import math
import re
import tempfile
from dataclasses import replace
import sqlite3
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / "pipeline"))
import run_analysis  # noqa: E402  reason=path set up above so the test runs from any directory
import waves  # noqa: E402  reason=same as above

SCHEMA = (ROOT / "pipeline" / "schema.sql").read_text(encoding="utf-8")
VERDICT_NAMES = ("aligned", "partly_aligned", "contradicts", "unverifiable")


def labelled_database(labels: list[tuple[str, str, int, bool]]) -> sqlite3.Connection:
    """labels: (job_id, stratum, population, agrees). Strata are named after verdicts so the judge verdict is the stratum."""
    connection = sqlite3.connect(":memory:")
    connection.executescript(SCHEMA)
    for number, (job_id, stratum, population, agrees) in enumerate(labels, start=1):
        human = stratum if agrees else ("unverifiable" if stratum != "unverifiable" else "aligned")
        connection.execute("INSERT INTO verdicts VALUES (?, ?, ?, '[]', '', 'r')", (job_id, number, stratum))
        connection.execute("INSERT INTO hand_labels VALUES (?, ?, ?, ?, ?, ?, 'yes', '[]', '', NULL, 'p')",
                           (f"L{number:02d}", job_id, number, stratum, population, human))
    return connection


def one_row(connection: sqlite3.Connection, name: str) -> dict:
    cursor = connection.execute(run_analysis.load_queries()[name], {"wave": 2})
    return dict(zip([column[0] for column in cursor.description], cursor.fetchone()))


class Queries(unittest.TestCase):
    def test_no_hard_coded_wave(self):
        self.assertEqual(re.findall(r"wave\s*=\s*\d", (ROOT / "pipeline" / "analysis.sql").read_text(encoding="utf-8")), [])

    def test_every_query_runs_on_both_waves(self):
        empty = sqlite3.connect(":memory:")
        empty.executescript(SCHEMA)
        for number, connection in ((1, waves.connect(1, write=False)), (2, empty)):
            for name, query in run_analysis.load_queries().items():
                with self.subTest(wave=number, query=name):
                    connection.execute(query, {"wave": number}).fetchall()

    def test_before_labelling_output_has_no_verdicts(self):
        output = io.StringIO()
        with redirect_stdout(output), mock.patch.object(sys, "argv", ["run_analysis.py", "--wave", "1", "--before-labelling"]):
            run_analysis.main()
        printed = output.getvalue()
        self.assertIn("== pipeline_flag_counts", printed)
        for name in VERDICT_NAMES:
            self.assertNotIn(name, printed)


class CorrectedTotalsAndOverlap(unittest.TestCase):
    def test_corrected_totals_keep_verdicts_the_judge_never_gave(self):
        connection = labelled_database([("a", "aligned", 10, False)])
        connection.execute("UPDATE hand_labels SET human_verdict = 'contradicts'")
        connection.execute("INSERT INTO runs VALUES ('w2', 'now', 2, '1.0', 'sha', 'p', '{}')")
        connection.execute("INSERT INTO jobs (job_id, run_id, arm, question_id, question_type, language, endpoint, model, route, search,"
                           " wave, run_index, round, prompt) VALUES ('a', 'w2', 'claims', 'B1', 'brand_named', 'en', 'openai', 'm', 'r', 1, 2, 1, 1, 'q')")
        rows = connection.execute(run_analysis.load_queries()["verdict_totals_judge_vs_corrected"], {"wave": 2}).fetchall()
        self.assertEqual([row[0] for row in rows], list(VERDICT_NAMES))
        self.assertEqual(dict((row[0], row[2]) for row in rows)["contradicts"], 10)

    def test_answer_with_no_brands_counts_as_no_overlap(self):
        connection = sqlite3.connect(":memory:")
        connection.executescript(SCHEMA)
        connection.execute("INSERT INTO runs VALUES ('w2', 'now', 2, '1.0', 'sha', 'p', '{}')")
        connection.execute("INSERT INTO brand_names VALUES ('Fenty Beauty', 'Fenty Beauty', 1)")
        for run_index in (1, 2, 3):
            job_id = f"instability:D1:en:openai:w2:r{run_index}"
            connection.execute("INSERT INTO jobs (job_id, run_id, arm, question_id, question_type, language, endpoint, model, route, search,"
                               " wave, run_index, round, prompt) VALUES (?, 'w2', 'instability', 'D1', 'discovery', 'en', 'openai', 'm', 'r', 1, 2, ?, ?, 'q')",
                               (job_id, run_index, run_index))
            connection.execute("INSERT INTO attempts (job_id, attempt_number, sent_at, outcome, request_json) VALUES (?, 1, 'now', 'ok', '{}')", (job_id,))
            connection.execute("INSERT INTO answers VALUES (?, ?, 'now', 't', '[]', '[]', 1, 1, 1, 0, 'completed', 'm', 0.0, 0)", (job_id, run_index))
            if run_index < 3:
                connection.execute("INSERT INTO brand_mentions VALUES (?, 1, 'Fenty Beauty', 1)", (job_id,))
        for name in ("brand_list_overlap", "brand_list_overlap_by_endpoint", "brand_list_overlap_exact"):
            with self.subTest(name):
                cursor = connection.execute(run_analysis.load_queries()[name], {"wave": 2})
                row = dict(zip([column[0] for column in cursor.description], cursor.fetchone()))
                self.assertEqual((row["pairs"], row["mean_jaccard"]), (3, 0.333))


class BlindByDefault(unittest.TestCase):
    def test_wave_without_labels_shows_only_safe_queries(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            wave = replace(waves.wave(2), database=Path(directory) / "wave2.sqlite", freeze_manifest=None)
            with mock.patch.dict(waves.WAVES, {2: wave}):
                waves.connect(2, write=True).close()
                output = io.StringIO()
                with redirect_stdout(output), mock.patch.object(sys, "argv", ["run_analysis.py", "--wave", "2"]):
                    run_analysis.main()
                shown = re.findall(r"^== (\w+)", output.getvalue(), flags=re.MULTILINE)
                self.assertEqual(shown, list(run_analysis.BEFORE_LABELLING))
                with mock.patch.object(sys, "argv", ["run_analysis.py", "--wave", "2", "judge_confusion"]):
                    with self.assertRaises(SystemExit) as stopped:
                        run_analysis.main()
                self.assertIn("blind", str(stopped.exception.code))


class ClusterInterval(unittest.TestCase):
    def test_zero_when_strata_constant(self):
        labels = [(f"a{number}", "aligned", 100, True) for number in range(4)] + [(f"u{number}", "unverifiable", 100, False) for number in range(4)]
        row = one_row(labelled_database(labels), "judge_agreement_cluster_interval")
        self.assertEqual((row["agreement"], row["low"], row["high"]), (0.5, 0.5, 0.5))

    def test_matches_independent_calculation(self):
        # Three answers; answer "x" has a claim in each sampled stratum. Census stratum "contradicts" adds no variance.
        labels = [("x", "aligned", 50, False), ("x", "aligned", 50, True), ("y", "aligned", 50, True), ("z", "aligned", 50, True),
                  ("x", "unverifiable", 100, False), ("y", "unverifiable", 100, True), ("z", "unverifiable", 100, False),
                  ("c", "contradicts", 2, True), ("d", "contradicts", 2, False)]
        strata = {"aligned": (50, [0, 1, 1, 1]), "unverifiable": (100, [0, 1, 0]), "contradicts": (2, [1, 0])}
        frame = sum(population for population, _ in strata.values())
        agreement = sum(population * sum(values) / len(values) for population, values in strata.values()) / frame
        weights = {name: population / len(values) * math.sqrt(1 - len(values) / population) for name, (population, values) in strata.items()}
        means = {name: sum(values) / len(values) for name, (_, values) in strata.items()}
        contributions = {}
        for job_id, stratum, _, agrees in labels:
            if stratum != "contradicts":
                contributions[job_id] = contributions.get(job_id, 0.0) + weights[stratum] * (agrees - means[stratum])
        answers = len(contributions)
        variance = answers / (answers - 1) * sum(value ** 2 for value in contributions.values()) / frame ** 2
        row = one_row(labelled_database(labels), "judge_agreement_cluster_interval")
        self.assertEqual(row["answers"], 3)
        self.assertAlmostEqual(row["low"], round(agreement - 1.96 * math.sqrt(variance), 3))
        self.assertAlmostEqual(row["high"], round(agreement + 1.96 * math.sqrt(variance), 3))

    def test_null_when_a_sampled_stratum_has_one_answer(self):
        labels = [("first", "aligned", 100, number < 3) for number in range(5)] + [("second", "unverifiable", 100, True) for _ in range(5)]
        row = one_row(labelled_database(labels), "judge_agreement_cluster_interval")
        self.assertIsNone(row["low"])

    def test_single_census_claim_has_zero_width(self):
        row = one_row(labelled_database([("only", "contradicts", 1, True)]), "judge_agreement_overall")
        self.assertEqual((row["low"], row["high"]), (1.0, 1.0))

    def test_clustering_widens_the_interval(self):
        others = [(f"a{number}", "aligned", 274, number > 2) for number in range(15)]
        others += [(f"u{number}", "unverifiable", 546, number > 2) for number in range(15)]
        together = [("shared", "aligned", 274, True), ("shared", "unverifiable", 546, True)] + others
        apart = [("shared-1", "aligned", 274, True), ("shared-2", "unverifiable", 546, True)] + others
        clustered = one_row(labelled_database(together), "judge_agreement_cluster_interval")
        separate = one_row(labelled_database(apart), "judge_agreement_cluster_interval")
        self.assertGreater(clustered["high"] - clustered["low"], separate["high"] - separate["low"])

    def test_null_for_one_answer(self):
        labels = [("only", "aligned", 100, True), ("only", "aligned", 100, False)]
        row = one_row(labelled_database(labels), "judge_agreement_cluster_interval")
        self.assertIsNone(row["low"])


if __name__ == "__main__":
    unittest.main()
