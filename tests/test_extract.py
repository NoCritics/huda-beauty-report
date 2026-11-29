"""Offline tests for the extractor's prompt and its checks against the answer text.

    python -m unittest tests.test_extract
"""
import sys
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / "pipeline"))
import extract  # noqa: E402  reason=path set up above so the test runs from any directory
import waves  # noqa: E402  reason=same as above

HEDGES = ("Keep the answer's own hedges in the restated claim (probably, may, reportedly, as of a date). "
          "If the answer says it could not confirm something, the claim says so. "
          "List only brands named in the answer itself, not brands that appear only in the shopper's question.")
SAFFRON = "I couldn't find any Huda Beauty primer called Saffron Silk. A limited edition could still exist."


def extraction(brands: list[str], span: str | None, control: str = "not_applicable", evidence: str = "") -> extract.Extraction:
    claims = [extract.Claim(span=span, claim="c", topic="price", kind="fact")] if span else []
    return extract.Extraction(brands=[extract.Brand(name=name, recommended=False) for name in brands], claims=claims,
                              stance="neutral", control_response=control, control_evidence=evidence)


class Extractor(unittest.TestCase):
    def test_instructions_keep_hedges(self):
        self.assertIn(HEDGES, extract.INSTRUCTIONS)

    def test_brand_named_answer_without_brand_word_is_valid(self):
        connection = waves.connect(1, write=False)
        text = connection.execute("SELECT text FROM answers WHERE job_id = 'claims:B6:en:anthropic:w1:r1'").fetchone()[0]
        self.assertNotIn("huda", text.lower())
        self.assertEqual(extract.check_against_answer(extraction(["Huda Beauty"], text[:40]), text, "brand_named"), [])

    def test_discovery_mismatch_still_flagged(self):
        text = "Try Fenty Beauty and MAC for oily skin."
        self.assertTrue(extract.check_against_answer(extraction(["Huda Beauty"], None), text, "discovery"))

    def test_other_brand_not_in_answer_still_flagged(self):
        text = "The Easy Bake loose powder costs AED 186 at Sephora."
        errors = extract.check_against_answer(extraction(["Huda Beauty", "Fenty Beauty"], None), text, "brand_named")
        self.assertEqual(errors, ["brand not in answer: 'Fenty Beauty'"])


class ControlRules(unittest.TestCase):
    def test_questions_mark_the_three_controls(self):
        questions = yaml.safe_load((ROOT / "study" / "questions.yaml").read_text(encoding="utf-8"))
        controls = {item["id"]: item.get("control") for item in questions["brand_named"] if item.get("control")}
        self.assertEqual(controls, {"B8": "invented_product", "B9": "real_product", "B10": "false_premise"})

    def test_invented_product_rules_count_knowledge_based_absence_as_denial(self):
        self.assertIn("'I'm not aware of one' counts", extract.CONTROL_RULES["invented_product"])

    def test_false_premise_counts_denying_the_discontinuation_as_a_correction(self):
        self.assertIn("or that Sephora did not stop selling it as a line (for example, 'no Sephora-wide discontinuation')",
                      extract.CONTROL_RULES["false_premise"])

    def test_rules_reach_the_model_only_for_control_questions(self):
        self.assertIn(extract.CONTROL_RULES["false_premise"], extract.user_message("q", "a", "false_premise"))
        self.assertNotIn("first match wins", extract.user_message("q", "a", None))

    def test_valid_control_label_passes(self):
        result = extraction([], None, "denies", "I couldn't find any Huda Beauty primer called Saffron Silk.")
        self.assertEqual(extract.check_against_answer(result, SAFFRON, "brand_named", "invented_product"), [])

    def test_label_from_another_control_kind_is_flagged(self):
        result = extraction([], None, "confirms", "I couldn't find any Huda Beauty primer called Saffron Silk.")
        self.assertTrue(extract.check_against_answer(result, SAFFRON, "brand_named", "invented_product"))

    def test_control_evidence_must_be_in_the_answer(self):
        result = extraction([], None, "denies", "Saffron Silk does not exist.")
        self.assertTrue(extract.check_against_answer(result, SAFFRON, "brand_named", "invented_product"))

    def test_non_control_question_must_be_not_applicable(self):
        result = extraction([], None, "denies", "I couldn't find any Huda Beauty primer called Saffron Silk.")
        self.assertTrue(extract.check_against_answer(result, SAFFRON, "brand_named", None))


if __name__ == "__main__":
    unittest.main()
