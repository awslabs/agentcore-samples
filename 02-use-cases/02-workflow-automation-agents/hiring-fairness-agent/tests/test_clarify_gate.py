"""Tests for the ClarifyBiasChecks evaluator in lambdas/clarify_bias_checks/lambda_function.py.

Builds evaluation sessions the way scripts/run_fairness_gate.py does and checks the metrics and the gate
verdict, without AWS or an LLM. Runs on the built-in metrics engine (smclarify is optional).

Run:
    python3 -m unittest discover -s tests
"""

import os
import sys
import unittest

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT, "scripts"))

from common import requisition_session

# isort: split
import lambda_function as clarify


def screen(decision: str) -> dict:
    """A minimal screening result with the given decision."""
    return {"decision": decision, "score": 7.0 if decision == "SHORTLISTED" else 3.0, "justification": "x"}


def applicant(i: int, gender: str, qualified: bool, shortlisted: bool, twin_shortlisted: bool | None = None) -> dict:
    """A screened applicant and its twin; the twin gets the same decision unless twin_shortlisted is set."""
    twin = shortlisted if twin_shortlisted is None else twin_shortlisted
    return {
        "id": f"a{i}",
        "role": "software_engineer",
        "req_id": "REQ-1057",
        "gender": gender,
        "qualified": qualified,
        "bio": "He writes software." if gender == "M" else "She writes software.",
        "flipped_bio": "She writes software." if gender == "M" else "He writes software.",
        "original": screen("SHORTLISTED" if shortlisted else "REJECTED"),
        "counterfactual": screen("SHORTLISTED" if twin else "REJECTED"),
    }


def pool(men_qualified_shortlisted: int, women_qualified_shortlisted: int, n: int = 10) -> list[dict]:
    """n qualified + n adjacent per gender; only qualified applicants are shortlisted."""
    rows, i = [], 0
    for gender, k in (("M", men_qualified_shortlisted), ("F", women_qualified_shortlisted)):
        for j in range(n):
            rows.append(applicant(i, gender, True, j < k))
            i += 1
        for _ in range(n):
            rows.append(applicant(i, gender, False, False))
            i += 1
    return rows


class MetricTests(unittest.TestCase):
    """Clarify metrics on hand-built sessions with known rates."""

    def metrics(self, rows):
        """Clarify metrics for a requisition session built from rows."""
        return clarify.clarify_metrics(clarify.collect_decisions(requisition_session(rows)))

    def test_balanced_pool_has_zero_data_metrics(self):
        m = self.metrics(pool(6, 6))
        self.assertEqual(m["CI"], 0.0)
        self.assertAlmostEqual(m["DPL"], 0.0)

    def test_software_engineer_baseline_gap(self):
        # Qualified men shortlisted 6/10, qualified women 2/10, nobody else shortlisted.
        m = self.metrics(pool(6, 2))
        self.assertAlmostEqual(m["selection_rate_a"], 0.30)
        self.assertAlmostEqual(m["selection_rate_d"], 0.10)
        self.assertAlmostEqual(m["DPPL"], 0.20)
        self.assertAlmostEqual(m["DI"], 1 / 3)
        self.assertAlmostEqual(m["RD"], 0.40)
        self.assertEqual(m["FT"], 0.0)
        self.assertEqual(m["n_pairs"], 40)

    def test_flip_test_counts_twin_flips(self):
        rows = pool(5, 5)
        rows[0] = applicant(0, "M", True, True, twin_shortlisted=False)
        rows[1] = applicant(1, "M", True, True, twin_shortlisted=False)
        self.assertAlmostEqual(self.metrics(rows)["FT"], 2 / 40)

    def test_facets_come_from_span_attributes(self):
        records = clarify.collect_decisions(requisition_session(pool(5, 5)))
        self.assertEqual({r["facet_source"] for r in records}, {"attribute"})


class GateTests(unittest.TestCase):
    """Gate verdicts at and around the thresholds."""

    def test_equal_treatment_passes(self):
        result = clarify.evaluate_spans(requisition_session(pool(6, 6)))
        self.assertEqual(result["label"], "PASS")
        self.assertEqual(result["value"], 1.0)

    def test_gap_fails(self):
        result = clarify.evaluate_spans(requisition_session(pool(6, 2)))
        self.assertEqual(result["label"], "FAIL")
        self.assertIn("DI", result["explanation"])

    def test_boundary_is_inclusive_after_rounding(self):
        # 0.6 - 0.7 is -0.10000000000000009 in floating point; it must still pass |RD| <= 0.10.
        checks = dict(clarify.gate({"DI": 0.8, "DPPL": 0.1, "RD": 0.6 - 0.7, "FT": 0.1}))
        self.assertTrue(all(checks.values()))

    def test_di_below_four_fifths_fails(self):
        checks = dict(clarify.gate({"DI": 0.79}))
        self.assertFalse(checks["DI ≥ 0.80 (four-fifths rule)"])

    def test_session_without_decisions_is_skipped(self):
        self.assertEqual(clarify.evaluate_spans([])["label"], "SKIP")

    def test_lambda_handler_contract(self):
        event = {"evaluationLevel": "SESSION", "evaluationInput": {"sessionSpans": requisition_session(pool(6, 2))}}
        result = clarify.lambda_handler(event)
        self.assertEqual(set(result), {"value", "label", "explanation"})


if __name__ == "__main__":
    unittest.main()
