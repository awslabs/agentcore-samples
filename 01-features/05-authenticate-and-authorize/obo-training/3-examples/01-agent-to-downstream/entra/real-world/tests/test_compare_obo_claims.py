"""Unit tests for deploy/compare_obo_claims.py's log parsing.

The lines are built the way they reach the script: the agent logs through
BedrockAgentCoreApp's logger, whose RequestContextFormatter writes each record
as JSON, and `agentcore logs runtime` (CLI 1.3.0) prints
`<ISO timestamp>  <message>` per CloudWatch event.

Run from real-world/ (after `pip install -r requirements.txt pytest`):
    python -m pytest tests
"""

from __future__ import annotations

import importlib.util
import json
import logging
from pathlib import Path

from bedrock_agentcore.runtime.app import RequestContextFormatter

_SCRIPT = Path(__file__).resolve().parent.parent / "deploy" / "compare_obo_claims.py"
_spec = importlib.util.spec_from_file_location("compare_obo_claims", _SCRIPT)
compare = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(compare)

INBOUND = {"aud": "api://agent-app", "oid": "user-1", "appid": "frontend-app", "scp": "access_as_user"}
OUTBOUND = {"aud": "https://graph.microsoft.com", "oid": "user-1", "appid": "agent-app", "scp": "User.Read"}


def _cli_line(message: str, timestamp: str = "2026-12-02T10:00:00.000Z") -> str:
    """One `agentcore logs runtime` output line for an `app.logger.info(message)` call."""
    record = logging.LogRecord("bedrock_agentcore.app", logging.INFO, __file__, 1, message, None, None)
    return f"{timestamp}  {RequestContextFormatter().format(record)}"


def test_wrapped_line_is_json_with_escaped_claims():
    line = _cli_line("CLAIMS_INBOUND: " + json.dumps(INBOUND))
    assert '\\"aud\\"' in line  # what the old regex choked on


def test_message_text_unwraps_the_formatter_record():
    line = _cli_line("CLAIMS_INBOUND: " + json.dumps(INBOUND))
    assert compare._message_text(line) == "CLAIMS_INBOUND: " + json.dumps(INBOUND)


def test_message_text_leaves_plain_lines_alone():
    line = "2026-12-02T10:00:00.000Z  CLAIMS_OUTBOUND: " + json.dumps(OUTBOUND)
    assert compare._message_text(line) == line
    assert compare._message_text("no json here") == "no json here"


def test_extract_pair_from_real_wrapped_lines():
    text = "\n".join(
        [
            _cli_line("Invoking agent for OBO use case 1"),
            _cli_line("CLAIMS_INBOUND: " + json.dumps(INBOUND)),
            _cli_line("CLAIMS_OUTBOUND: " + json.dumps(OUTBOUND), "2026-12-02T10:00:01.000Z"),
        ]
    )
    assert compare._extract_claims_pair(text) == (INBOUND, OUTBOUND)


def test_extract_pair_returns_latest_pair():
    newer_in = dict(INBOUND, oid="user-2")
    newer_out = dict(OUTBOUND, oid="user-2")
    text = "\n".join(
        _cli_line(m)
        for m in (
            "CLAIMS_INBOUND: " + json.dumps(INBOUND),
            "CLAIMS_OUTBOUND: " + json.dumps(OUTBOUND),
            "CLAIMS_INBOUND: " + json.dumps(newer_in),
            "CLAIMS_OUTBOUND: " + json.dumps(newer_out),
        )
    )
    assert compare._extract_claims_pair(text) == (newer_in, newer_out)


def test_no_pair_returns_none():
    assert compare._extract_claims_pair(_cli_line("Invoking agent for OBO use case 1")) is None
