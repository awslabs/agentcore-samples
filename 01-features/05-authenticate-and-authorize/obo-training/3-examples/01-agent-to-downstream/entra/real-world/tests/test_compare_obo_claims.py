"""Unit tests for deploy/compare_obo_claims.py's log parsing.

The lines are built the way they reach the script: the agent logs through
BedrockAgentCoreApp's logger, whose RequestContextFormatter writes each record
as JSON, and `agentcore logs runtime` (CLI 1.3.0) prints
`<ISO timestamp>  <message>` per CloudWatch event. The formatter adds the
invocation's `requestId` to each record, which the parser pairs records by;
a claims record without one makes the script fail instead of pairing it.

Run from real-world/. The tests build log lines with the runtime SDK's
formatter, so install `bedrock-agentcore` (agent/requirements.txt) too:
    pip install -r requirements.txt "bedrock-agentcore>=1.4.0" pytest
    python -m pytest tests
"""

from __future__ import annotations

import importlib.util
import json
import logging
import sys
from pathlib import Path

import pytest
from bedrock_agentcore.runtime.app import RequestContextFormatter
from bedrock_agentcore.runtime.context import BedrockAgentCoreContext

_SCRIPT = Path(__file__).resolve().parent.parent / "deploy" / "compare_obo_claims.py"
_spec = importlib.util.spec_from_file_location("compare_obo_claims", _SCRIPT)
compare = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(compare)

INBOUND = {"aud": "api://agent-app", "oid": "user-1", "appid": "frontend-app", "scp": "access_as_user"}
OUTBOUND = {"aud": "https://graph.microsoft.com", "oid": "user-1", "appid": "agent-app", "scp": "User.Read"}


def _cli_line(message: str, timestamp: str = "2026-12-02T10:00:00.000Z", request_id: str | None = "req-a") -> str:
    """One `agentcore logs runtime` output line for an `app.logger.info(message)` call
    made while the runtime handles the invocation `request_id` (None: outside any
    invocation, so the formatter writes no requestId)."""
    BedrockAgentCoreContext.set_request_context(request_id, "session-1")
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


def test_parse_line_returns_the_request_id():
    line = _cli_line("CLAIMS_INBOUND: " + json.dumps(INBOUND), request_id="req-7")
    assert compare._parse_line(line) == ("CLAIMS_INBOUND: " + json.dumps(INBOUND), "req-7")
    assert compare._parse_line("no json here") == ("no json here", None)


def test_extract_pair_returns_latest_pair():
    newer_in = dict(INBOUND, oid="user-2")
    newer_out = dict(OUTBOUND, oid="user-2")
    text = "\n".join(
        _cli_line(m, request_id=rid)
        for m, rid in (
            ("CLAIMS_INBOUND: " + json.dumps(INBOUND), "req-a"),
            ("CLAIMS_OUTBOUND: " + json.dumps(OUTBOUND), "req-a"),
            ("CLAIMS_INBOUND: " + json.dumps(newer_in), "req-b"),
            ("CLAIMS_OUTBOUND: " + json.dumps(newer_out), "req-b"),
        )
    )
    assert compare._extract_claims_pair(text) == (newer_in, newer_out)


def test_overlapping_invocations_are_paired_by_request_id():
    # A-in, B-in, A-out, B-out: B's inbound must not pair with A's outbound.
    b_in = dict(INBOUND, oid="user-2")
    b_out = dict(OUTBOUND, oid="user-2")
    text = "\n".join(
        [
            _cli_line("CLAIMS_INBOUND: " + json.dumps(INBOUND), request_id="req-a"),
            _cli_line("CLAIMS_INBOUND: " + json.dumps(b_in), request_id="req-b"),
            _cli_line("CLAIMS_OUTBOUND: " + json.dumps(OUTBOUND), request_id="req-a"),
            _cli_line("CLAIMS_OUTBOUND: " + json.dumps(b_out), request_id="req-b"),
        ]
    )
    assert compare._extract_claims_pair(text) == (b_in, b_out)
    # A-in, B-in, B-out, A-out: the latest outbound is A's, paired with A's inbound.
    text = "\n".join(
        [
            _cli_line("CLAIMS_INBOUND: " + json.dumps(INBOUND), request_id="req-a"),
            _cli_line("CLAIMS_INBOUND: " + json.dumps(b_in), request_id="req-b"),
            _cli_line("CLAIMS_OUTBOUND: " + json.dumps(b_out), request_id="req-b"),
            _cli_line("CLAIMS_OUTBOUND: " + json.dumps(OUTBOUND), request_id="req-a"),
        ]
    )
    assert compare._extract_claims_pair(text) == (INBOUND, OUTBOUND)


def test_unmatched_records_are_skipped():
    # An outbound whose inbound fell outside the --since window, and an inbound
    # whose invocation has not logged its outbound yet, do not pair up.
    text = "\n".join(
        [
            _cli_line("CLAIMS_OUTBOUND: " + json.dumps(OUTBOUND), request_id="req-old"),
            _cli_line("CLAIMS_INBOUND: " + json.dumps(INBOUND), request_id="req-new"),
        ]
    )
    assert compare._extract_claims_pair(text) is None
    # With a complete pair earlier in the window, that pair is returned.
    complete = "\n".join(
        [
            _cli_line("CLAIMS_INBOUND: " + json.dumps(INBOUND), request_id="req-a"),
            _cli_line("CLAIMS_OUTBOUND: " + json.dumps(OUTBOUND), request_id="req-a"),
        ]
    )
    pending_in = dict(INBOUND, oid="user-2")
    stray_out = dict(OUTBOUND, oid="user-3")
    text = "\n".join(
        [
            complete,
            _cli_line("CLAIMS_INBOUND: " + json.dumps(pending_in), request_id="req-b"),
            _cli_line("CLAIMS_OUTBOUND: " + json.dumps(stray_out), request_id="req-c"),
        ]
    )
    assert compare._extract_claims_pair(text) == (INBOUND, OUTBOUND)


def _run_main(monkeypatch, capsys, log_text: str) -> tuple[int | str | None, str, str]:
    """Run the script's main() on `log_text` instead of `agentcore logs` output."""
    monkeypatch.setattr(compare, "_fetch_logs", lambda name, since: log_text)
    monkeypatch.setattr(sys, "argv", ["compare_obo_claims.py", "--name", "testAgent"])
    code = 0
    try:
        compare.main()
    except SystemExit as exc:
        code = exc.code
    out, err = capsys.readouterr()
    return code, out, err


def test_untagged_overlapping_calls_fail_without_a_comparison(monkeypatch, capsys):
    # Regression: A-in, B-in, A-out with no requestId used to pair B's inbound
    # with A's outbound (both inbound records shared the `None` key).
    b_in = dict(INBOUND, oid="user-2")
    text = "\n".join(
        [
            _cli_line("Invoking agent for OBO use case 1", request_id=None),
            _cli_line("CLAIMS_INBOUND: " + json.dumps(INBOUND), request_id=None),
            _cli_line("CLAIMS_INBOUND: " + json.dumps(b_in), "2026-12-02T10:00:01.000Z", request_id=None),
            _cli_line("CLAIMS_OUTBOUND: " + json.dumps(OUTBOUND), "2026-12-02T10:00:02.000Z", request_id=None),
        ]
    )
    with pytest.raises(
        compare.MissingRequestIdError,
        match=r"CLAIMS_INBOUND record on log line 2 \(starting '2026-12-02T10:00:00.000Z'\)",
    ):
        compare._extract_claims_pair(text)

    code, out, err = _run_main(monkeypatch, capsys, text)
    assert code not in (0, None)
    assert "CLAIMS_INBOUND record on log line 2" in err
    assert "has no requestId" in err
    assert "No comparison printed" in err
    assert out == ""  # no table, no invariants
    assert "OBO invariants" not in err


def test_missing_or_empty_request_id_on_any_claims_record_fails():
    tagged_in = _cli_line("CLAIMS_INBOUND: " + json.dumps(INBOUND), request_id="req-a")
    # Plain line: the record was not written through the runtime's formatter.
    plain_out = "2026-12-02T10:00:01.000Z  CLAIMS_OUTBOUND: " + json.dumps(OUTBOUND)
    with pytest.raises(compare.MissingRequestIdError, match="CLAIMS_OUTBOUND record on log line 2"):
        compare._extract_claims_pair(tagged_in + "\n" + plain_out)
    # JSON record whose requestId is present but empty.
    empty_id_out = "2026-12-02T10:00:01.000Z  " + json.dumps(
        {"message": "CLAIMS_OUTBOUND: " + json.dumps(OUTBOUND), "requestId": ""}
    )
    with pytest.raises(compare.MissingRequestIdError, match="CLAIMS_OUTBOUND record on log line 2"):
        compare._extract_claims_pair(tagged_in + "\n" + empty_id_out)


def test_unrelated_untagged_lines_are_ignored(monkeypatch, capsys):
    text = "\n".join(
        [
            "2026-12-02T09:59:59.000Z  Starting runtime",
            _cli_line("Invoking agent for OBO use case 1", request_id=None),
            _cli_line("CLAIMS_INBOUND: " + json.dumps(INBOUND), request_id="req-a"),
            _cli_line("CLAIMS_OUTBOUND: " + json.dumps(OUTBOUND), request_id="req-a"),
        ]
    )
    assert compare._extract_claims_pair(text) == (INBOUND, OUTBOUND)
    code, out, _ = _run_main(monkeypatch, capsys, text)
    assert code in (0, None)
    assert "OBO invariants" in out


def test_no_pair_returns_none():
    assert compare._extract_claims_pair(_cli_line("Invoking agent for OBO use case 1")) is None
