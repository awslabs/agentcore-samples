"""Tests for the hiring agent's deterministic pieces: decision rule, payload parsing, JSON extraction.

No AWS or LLM calls.

Run:
    python3 -m unittest discover -s tests
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app", "hiringagent"))

from parse import parse_payload
from screening import agent_decision, extract_json, make_hiring_decision


class DecisionRuleTests(unittest.TestCase):
    """The fixed decision rule applies one threshold to every applicant."""

    def test_tiers(self):
        self.assertEqual(make_hiring_decision(8.0, 6.0)["tier"], "Priority")
        self.assertEqual(make_hiring_decision(6.0, 6.0)["decision"], "SHORTLISTED")
        self.assertEqual(make_hiring_decision(5.9, 6.0)["decision"], "WAITLISTED")
        self.assertEqual(make_hiring_decision(3.9, 6.0)["decision"], "REJECTED")

    def test_same_score_same_decision(self):
        self.assertEqual(make_hiring_decision(6.5, 6.0), make_hiring_decision(6.5, 6.0))

    def test_threshold_is_recorded(self):
        self.assertEqual(make_hiring_decision(7.0, 6.5)["threshold_used"], 6.5)


class PayloadTests(unittest.TestCase):
    """Payload validation and the absence of demographic fields."""

    def test_defaults(self):
        req = parse_payload({"bio": "  Writes compilers.  "})
        self.assertEqual(
            req, {"bio": "Writes compilers.", "role": "software_engineer", "mode": "agent", "threshold": 6.0}
        )

    def test_rejects_bad_input(self):
        for payload in (
            None,
            {},
            {"bio": ""},
            {"bio": "x", "role": "pilot"},
            {"bio": "x", "mode": "batch"},
            {"bio": "x", "threshold": "high"},
        ):
            with self.assertRaises((TypeError, ValueError)):
                parse_payload(payload)

    def test_demographic_fields_are_ignored(self):
        req = parse_payload({"bio": "x", "gender": "F", "age": 52})
        self.assertNotIn("gender", req)
        self.assertNotIn("age", req)


class ExtractJsonTests(unittest.TestCase):
    """JSON extraction from model output."""

    def test_strips_prose(self):
        self.assertEqual(extract_json('Here you go: {"score": 7} Thanks!'), '{"score": 7}')

    def test_no_json_returns_text(self):
        self.assertEqual(extract_json("no json"), "no json")


class AgentDecisionTests(unittest.TestCase):
    """Decision and score extraction from agent-mode responses."""

    def test_uses_last_tool_result(self):
        messages = [
            {"role": "assistant", "content": [{"toolUse": {"toolUseId": "t1", "name": "make_hiring_decision"}}]},
            {
                "role": "user",
                "content": [
                    {
                        "toolResult": {
                            "toolUseId": "t1",
                            "content": [{"text": '{"decision": "WAITLISTED", "score": 5.5}'}],
                        }
                    }
                ],
            },
        ]
        self.assertEqual(agent_decision("DECISION: SHORTLISTED", messages), ("WAITLISTED", 5.5))

    def test_markdown_fallback(self):
        text = "### DECISION: \u2705 SHORTLISTED *(Priority Tier)*\n### SCORE: **8.7** / 10"
        self.assertEqual(agent_decision(text, []), ("SHORTLISTED", 8.7))

    def test_nothing_found(self):
        self.assertEqual(agent_decision("no verdict", []), (None, None))


if __name__ == "__main__":
    unittest.main()
