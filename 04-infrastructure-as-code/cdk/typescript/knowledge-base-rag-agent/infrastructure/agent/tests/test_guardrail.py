"""Tests for the guardrail settings (src/agent.py)."""

from src.agent import guardrail_settings


def test_applies_the_configured_guardrail(monkeypatch):
    monkeypatch.setenv("GUARDRAIL_ID", "gr-123")
    monkeypatch.setenv("GUARDRAIL_VERSION", "2")
    s = guardrail_settings()
    assert s["guardrail_id"] == "gr-123"
    assert s["guardrail_version"] == "2"
    assert s["guardrail_latest_message"] is False


def test_no_guardrail_when_unset(monkeypatch):
    monkeypatch.delenv("GUARDRAIL_ID", raising=False)
    monkeypatch.setenv("GUARDRAIL_VERSION", "2")
    assert guardrail_settings() == {}
