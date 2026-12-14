"""Offline tests for claude-agent-sdk/agent.py against the installed claude-agent-sdk.

The entrypoint runs with a fake client that implements only the methods the real
ClaudeSDKClient has (query, receive_response), so a call to a method the SDK does not
provide fails here instead of on the first invoke in AgentCore Runtime. No model is called.
"""

from __future__ import annotations

import asyncio
import dataclasses
import importlib.util
import inspect
import json
import sys
import types
from pathlib import Path
from typing import ClassVar

import pytest

sdk = pytest.importorskip("claude_agent_sdk")

_AGENT_PATH = Path(__file__).parents[1] / "claude-agent-sdk" / "agent.py"


def _load_agent():
    if importlib.util.find_spec("bedrock_agentcore") is None:
        # Minimal stand-in so the module imports without the AgentCore SDK installed.
        runtime = types.ModuleType("bedrock_agentcore.runtime")

        class _App:
            def entrypoint(self, fn):
                return fn

        runtime.BedrockAgentCoreApp = _App
        sys.modules.setdefault("bedrock_agentcore", types.ModuleType("bedrock_agentcore"))
        sys.modules["bedrock_agentcore.runtime"] = runtime
    spec = importlib.util.spec_from_file_location("claude_hr_agent", _AGENT_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _result(text: str | None, is_error: bool = False) -> sdk.ResultMessage:
    return sdk.ResultMessage(
        subtype="error_during_execution" if is_error else "success",
        duration_ms=1,
        duration_api_ms=1,
        is_error=is_error,
        num_turns=1,
        session_id="s1",
        result=text,
    )


class _FakeClient:
    """Implements only ClaudeSDKClient's async context manager, query() and receive_response()."""

    instances: ClassVar[list[_FakeClient]] = []
    messages: ClassVar[list] = []

    def __init__(self, options=None):
        self.options = options
        self.prompts: list[str] = []
        _FakeClient.instances.append(self)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def query(self, prompt, session_id="default"):
        self.prompts.append(prompt)

    async def receive_response(self):
        for message in _FakeClient.messages:
            yield message


def _invoke(agent, messages):
    _FakeClient.instances = []
    _FakeClient.messages = messages
    agent.ClaudeSDKClient = _FakeClient
    return asyncio.run(
        agent.invoke({"prompt": "How many PTO days does EMP-001 have?"}, types.SimpleNamespace(session_id="s1"))
    )


def test_sdk_has_the_methods_and_fields_agent_uses() -> None:
    client_methods = dict(inspect.getmembers(sdk.ClaudeSDKClient, inspect.isfunction))
    assert {"query", "receive_response"} <= client_methods.keys()
    assert not {"add_mcp_server", "send_message"} & client_methods.keys()
    assert "prompt" in inspect.signature(sdk.ClaudeSDKClient.query).parameters
    option_fields = {f.name for f in dataclasses.fields(sdk.ClaudeAgentOptions)}
    assert {"model", "system_prompt", "mcp_servers", "permission_mode", "max_turns"} <= option_fields
    assert "result" in {f.name for f in dataclasses.fields(sdk.ResultMessage)}
    assert "content" in {f.name for f in dataclasses.fields(sdk.AssistantMessage)}


def test_invoke_passes_mcp_server_in_options_and_returns_result_text() -> None:
    agent = _load_agent()
    assistant = sdk.AssistantMessage(content=[sdk.TextBlock(text="Checking.")], model="m")
    text = _invoke(agent, [assistant, _result("EMP-001 has 12 PTO days.")])

    assert text == "EMP-001 has 12 PTO days."
    (client,) = _FakeClient.instances
    assert client.prompts == ["How many PTO days does EMP-001 have?"]
    assert isinstance(client.options, sdk.ClaudeAgentOptions)
    assert client.options.mcp_servers == {"hr_tools": agent.hr_tools_server}
    assert client.options.mcp_servers["hr_tools"]["type"] == "sdk"


def test_invoke_returns_assistant_text_when_result_is_empty() -> None:
    agent = _load_agent()
    assistant = sdk.AssistantMessage(content=[sdk.TextBlock(text="EMP-001 has 12 PTO days.")], model="m")

    assert _invoke(agent, [assistant, _result(None)]) == "EMP-001 has 12 PTO days."


def test_tools_return_mcp_text_content() -> None:
    agent = _load_agent()
    result = asyncio.run(agent.get_pto_balance.handler({"employee_id": "EMP-001"}))

    (block,) = result["content"]
    assert block["type"] == "text"
    assert json.loads(block["text"])["employee_id"] == "EMP-001"
