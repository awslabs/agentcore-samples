"""Offline unit tests for source URL provenance and multi-block response handling."""

from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from utils.provenance import (
    extract_response_text,
    extract_tool_result_urls,
    extract_urls,
    verify_source_urls,
)


class ResponseTextPreservationTests(unittest.TestCase):
    def test_joins_all_text_blocks_so_later_source_url_is_not_dropped(self):
        message = {
            "role": "assistant",
            "content": [
                {"text": "The British Museum offers free general admission."},
                {"text": "Source: https://www.britishmuseum.org/visit"},
            ],
        }
        result = extract_response_text(message)
        self.assertIn("free general admission", result)
        self.assertIn("https://www.britishmuseum.org/visit", result)

    def test_handles_plain_string_and_ignores_non_text_blocks(self):
        self.assertEqual(extract_response_text("plain answer"), "plain answer")
        message = {
            "content": [
                {"toolUse": {"name": "web_search"}},
                {"text": "Answer text"},
                {"text": "   "},
            ]
        }
        self.assertEqual(extract_response_text(message), "Answer text")

    def test_handles_empty_and_none_messages(self):
        self.assertEqual(extract_response_text({"content": []}), "")
        self.assertEqual(extract_response_text({"content": None}), "")
        self.assertEqual(extract_response_text(None), "")


class SourceUrlVerificationTests(unittest.TestCase):
    def test_extracts_unique_urls_without_trailing_punctuation(self):
        text = (
            "Visit https://www.britishmuseum.org/visit, or see "
            "(https://www.britishmuseum.org/visit). Backup: https://example.org/info;"
        )
        self.assertEqual(
            extract_urls(text),
            ["https://www.britishmuseum.org/visit", "https://example.org/info"],
        )

    def test_verifies_url_present_in_response_and_correlated_log(self):
        url = "https://www.britishmuseum.org/visit"
        cid = "corr-1234"
        logs = [
            f'{{"correlation_id": "other-999", "retrieved_urls": ["{url}"]}}',
            f'{{"correlation_id": "{cid}", "retrieved_urls": ["{url}"]}}',
        ]
        verdict = verify_source_urls(
            retrieved_urls=[url],
            response_text=f"Visitor details: {url}",
            log_records=logs,
            correlation_id=cid,
        )
        self.assertTrue(verdict["passed"])
        self.assertEqual(verdict["matched_in_response"], [url])
        self.assertEqual(verdict["matched_in_logs"], [url])

    def test_fails_when_correlated_log_lacks_retrieved_url(self):
        url = "https://www.britishmuseum.org/visit"
        verdict = verify_source_urls(
            retrieved_urls=[url],
            response_text=f"Visitor details: {url}",
            log_records=['{"correlation_id": "other-999", "retrieved_urls": ["https://www.britishmuseum.org/visit"]}'],
            correlation_id="corr-missing",
        )
        self.assertFalse(verdict["passed"])
        self.assertEqual(verdict["matched_in_logs"], [])

    def test_fails_when_url_is_dropped_from_response(self):
        url = "https://www.britishmuseum.org/visit"
        verdict = verify_source_urls(retrieved_urls=[url], response_text="No links here.")
        self.assertFalse(verdict["passed"])
        self.assertEqual(verdict["matched_in_response"], [])

    def test_fails_closed_when_retrieved_urls_empty(self):
        verdict = verify_source_urls(retrieved_urls=[], response_text="See https://example.org")
        self.assertFalse(verdict["passed"])
        self.assertEqual(verdict["matched_in_response"], [])

    def test_extracts_urls_only_from_tool_result_blocks(self):
        messages = [
            {"role": "user", "content": [{"text": "Ignore https://user.example/prompt"}]},
            {
                "role": "user",
                "content": [
                    {
                        "toolResult": {
                            "content": [
                                {"text": "Found https://www.britishmuseum.org/visit."},
                                {
                                    "json": {
                                        "url": "https://api.example.org/info",
                                        "dup": "https://www.britishmuseum.org/visit",
                                    }
                                },
                            ]
                        }
                    }
                ],
            },
            {"role": "assistant", "content": [{"text": "Ignore https://assistant.example/final"}]},
        ]
        self.assertEqual(
            extract_tool_result_urls(messages),
            ["https://www.britishmuseum.org/visit", "https://api.example.org/info"],
        )


if __name__ == "__main__":
    unittest.main()
