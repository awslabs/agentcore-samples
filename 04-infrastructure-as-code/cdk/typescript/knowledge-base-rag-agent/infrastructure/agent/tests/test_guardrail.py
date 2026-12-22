"""Tests for the guardrail settings (src/agent.py)."""

import pytest

from src.agent import guardrail_settings


def test_applies_the_configured_guardrail(monkeypatch):
    monkeypatch.setenv("GUARDRAIL_ID", "gr-123")
    monkeypatch.setenv("GUARDRAIL_VERSION", "2")
    s = guardrail_settings()
    assert s["guardrail_id"] == "gr-123"
    assert s["guardrail_version"] == "2"
    assert s["guardrail_latest_message"] is False


def test_refuses_to_run_without_a_guardrail(monkeypatch):
    monkeypatch.delenv("GUARDRAIL_ID", raising=False)
    monkeypatch.setenv("GUARDRAIL_VERSION", "2")
    with pytest.raises(RuntimeError):
        guardrail_settings()


def test_agent_does_not_print_replies(monkeypatch):
    monkeypatch.setenv("GUARDRAIL_ID", "gr-123")
    monkeypatch.setenv("GUARDRAIL_VERSION", "2")
    monkeypatch.setenv("AWS_REGION", "us-east-1")
    from strands.handlers.callback_handler import PrintingCallbackHandler

    from src.agent import create_agent

    assert not isinstance(create_agent().callback_handler, PrintingCallbackHandler)
