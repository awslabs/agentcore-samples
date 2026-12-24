"""Strands must leave chat text out of spans with the runtime's trace setting.

The runtime stack sets OTEL_SEMCONV_STABILITY_OPT_IN to TRACE_REDACTION_OPT_IN
(lib/stacks/agentcore-runtime-stack.ts). Keep the two values the same.
"""

import json

import pytest
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

TRACE_REDACTION_OPT_IN = "gen_ai_latest_experimental,gen_ai_unredacted_attributes="
TEXT = ["PROMPT-MARKER", "REPLY-MARKER", "SYSTEM-MARKER"]


# The global tracer provider can be set once per process; each test clears the exporter
EXPORTER = InMemorySpanExporter()
_provider = TracerProvider()
_provider.add_span_processor(SimpleSpanProcessor(EXPORTER))
trace.set_tracer_provider(_provider)


def recorded_text(monkeypatch, opt_in):
    """Run one agent and model span through Strands' tracer; return which markers the spans hold."""
    from strands.telemetry import tracer as strands_tracer

    monkeypatch.setenv("OTEL_SEMCONV_STABILITY_OPT_IN", opt_in)
    EXPORTER.clear()
    t = strands_tracer.Tracer()
    messages = [{"role": "user", "content": [{"text": "PROMPT-MARKER"}]}]
    agent = t.start_agent_span(
        messages=messages,
        agent_name="a",
        model_id="m",
        tools=[],
        custom_trace_attributes={},
        system_prompt="SYSTEM-MARKER",
    )
    model = t.start_model_invoke_span(messages=messages, parent_span=agent, model_id="m")
    t.end_model_invoke_span(
        model,
        {"role": "assistant", "content": [{"text": "REPLY-MARKER"}]},
        {"inputTokens": 1, "outputTokens": 1, "totalTokens": 2},
        {"latencyMs": 1},
        "end_turn",
    )
    t.end_agent_span(agent, None)
    spans = EXPORTER.get_finished_spans()
    assert spans, "no spans recorded"
    dump = json.dumps([json.loads(s.to_json()) for s in spans])
    return [m for m in TEXT if m in dump]


def test_default_setting_records_chat_text(monkeypatch):
    # Positive control: without the setting, Strands records the text
    assert recorded_text(monkeypatch, "") == TEXT


@pytest.mark.parametrize("opt_in", [TRACE_REDACTION_OPT_IN])
def test_runtime_setting_keeps_chat_text_out_of_spans(monkeypatch, opt_in):
    assert recorded_text(monkeypatch, opt_in) == []
