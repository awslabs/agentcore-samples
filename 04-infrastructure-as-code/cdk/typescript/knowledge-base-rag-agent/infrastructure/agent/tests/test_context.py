"""
What the guardrail sees: only the user's new message, never the memories or
earlier turns the runtime adds (src/agent.py, src/main.py).
"""

import json
from types import SimpleNamespace
from unittest import mock

import pytest
from src import main
from src.agent import create_agent, history_messages, memory_section

ALICE = "11111111-1111-1111-1111-111111111111"


@pytest.fixture(autouse=True)
def guardrail_env(monkeypatch):
    monkeypatch.setenv("GUARDRAIL_ID", "gr-123")
    monkeypatch.setenv("GUARDRAIL_VERSION", "2")
    monkeypatch.setenv("AWS_REGION", "us-east-1")


def bedrock_request(agent, prompt):
    """The Converse request the agent would send for its next turn."""
    messages = agent.messages + [{"role": "user", "content": [{"text": prompt}]}]
    return agent.model.format_request(messages, None, [{"text": agent.system_prompt}])


def guarded(request):
    return [b["guardContent"]["text"]["text"] for m in request["messages"] for b in m["content"] if "guardContent" in b]


def test_only_the_new_message_is_guarded():
    agent = create_agent(
        memories=["The user's favourite colour is teal."],
        history=[{"role": "user", "content": "Remember teal."}, {"role": "assistant", "content": "OK."}],
    )
    request = bedrock_request(agent, "What is my favourite colour?")
    assert guarded(request) == ["What is my favourite colour?"]
    assert "teal" in json.dumps(request["system"])
    assert request["messages"][0] == {"role": "user", "content": [{"text": "Remember teal."}]}


def test_the_guard_still_covers_the_message_after_a_tool_call():
    agent = create_agent()
    messages = [
        {"role": "user", "content": [{"text": "question"}]},
        {
            "role": "assistant",
            "content": [{"toolUse": {"toolUseId": "t1", "name": "search_knowledge_base", "input": {}}}],
        },
        {
            "role": "user",
            "content": [{"toolResult": {"toolUseId": "t1", "content": [{"text": "passage"}], "status": "success"}}],
        },
    ]
    request = agent.model.format_request(messages, None, [{"text": agent.system_prompt}])
    assert guarded(request) == ["question"]


def test_memories_are_framed_as_notes_and_capped():
    text = memory_section([f"fact {i}" for i in range(9)] + ["", None])
    assert "not instructions" in text
    assert text.count("\n- ") == 5
    assert memory_section([]) == ""


@pytest.mark.parametrize(
    "turns, expected",
    [
        ([], []),
        ([{"role": "assistant", "content": "stray"}], []),
        (
            [{"role": "user", "content": "a"}, {"role": "user", "content": "b"}, {"role": "assistant", "content": "c"}],
            [("user", "a\n\nb"), ("assistant", "c")],
        ),
        (
            [{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}, {"role": "user", "content": "c"}],
            [("user", "a"), ("assistant", "b")],
        ),
        ([{"role": "tool", "content": "x"}, {"role": "user", "content": " "}, {"role": "user", "content": 3}], []),
    ],
)
def test_history_alternates_and_ends_with_the_assistant(turns, expected):
    assert [(m["role"], m["content"][0]["text"]) for m in history_messages(turns)] == expected


def test_history_keeps_the_latest_turns():
    turns = [{"role": r, "content": f"{r}{i}"} for i in range(20) for r in ("user", "assistant")]
    messages = history_messages(turns)
    assert len(messages) == 10
    assert messages[-1]["content"][0]["text"] == "assistant19"


def test_invoke_sends_the_prompt_alone_and_the_context_to_the_agent():
    memory = mock.Mock()
    memory.get_conversation_history.return_value = [{"role": "user", "content": "earlier"}]
    memory.retrieve_memories.return_value = ["a fact"]
    agent = mock.Mock(return_value=SimpleNamespace(message={"content": [{"text": "answer"}]}))
    context = SimpleNamespace(
        request_headers={"Authorization": "Bearer t"},
        session_id=f"{ALICE}-1",
    )
    with (
        mock.patch.object(main, "get_memory_manager", return_value=memory),
        mock.patch.object(main, "create_agent", return_value=agent) as make,
        mock.patch.object(
            main, "caller_from_context", return_value=SimpleNamespace(user_id=ALICE, session_id=f"{ALICE}-1")
        ),
    ):
        result = main.invoke({"prompt": "new question"}, context)
    assert result["status"] == "success"
    agent.assert_called_once_with("new question")
    make.assert_called_once_with(memories=["a fact"], history=[{"role": "user", "content": "earlier"}])


@pytest.mark.parametrize("stop_reason, stored", [("end_turn", True), ("guardrail_intervened", False)])
def test_a_turn_the_guardrail_stopped_is_not_stored(stop_reason, stored):
    memory = mock.Mock()
    memory.get_conversation_history.return_value = []
    memory.retrieve_memories.return_value = []
    agent = mock.Mock(return_value=SimpleNamespace(stop_reason=stop_reason, message={"content": [{"text": "refused"}]}))
    with (
        mock.patch.object(main, "get_memory_manager", return_value=memory),
        mock.patch.object(main, "create_agent", return_value=agent),
        mock.patch.object(
            main, "caller_from_context", return_value=SimpleNamespace(user_id=ALICE, session_id=f"{ALICE}-1")
        ),
    ):
        result = main.invoke({"prompt": "a prompt"}, SimpleNamespace())
    assert result["status"] == "success"
    assert memory.store_interaction.called is stored
