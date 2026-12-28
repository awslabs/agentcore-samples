"""Tests for reading AgentCore Memory back (src/memory.py).

The client is a stub that records each call, so the tests check which actor and
session a read is scoped to, not just the results.
"""

from datetime import UTC, datetime, timezone

import pytest
from botocore.exceptions import ClientError, EndpointConnectionError
from src.memory import LONG_TERM_NAMESPACES, MemoryManager, actor_namespaces

ALICE = "11111111-aaaa-4aaa-8aaa-111111111111"
BOB = "22222222-bbbb-4bbb-8bbb-222222222222"


class StubClient:
    def __init__(self, events=None, records=None, fail=None):
        self.calls = []
        self.events = events or {}
        self.records = records or {}
        self.fail = fail

    def list_events(self, **kw):
        self.calls.append(("list_events", kw))
        if self.fail:
            raise self.fail
        return {"events": self.events.get((kw["actorId"], kw["sessionId"]), [])}

    def retrieve_memory_records(self, **kw):
        self.calls.append(("retrieve_memory_records", kw))
        if self.fail:
            raise self.fail
        return {"memoryRecordSummaries": [{"content": {"text": t}} for t in self.records.get(kw["namespace"], [])]}


def manager(client):
    m = MemoryManager(memory_id="mem-1234567890")
    m._client = client
    return m


def event(ts, user, assistant):
    return {
        "eventTimestamp": datetime.fromtimestamp(ts, UTC),
        "payload": [
            {"conversational": {"content": {"text": user}, "role": "USER"}},
            {"conversational": {"content": {"text": assistant}, "role": "ASSISTANT"}},
        ],
    }


def test_history_is_scoped_to_the_callers_actor_and_session_and_ordered():
    client = StubClient(events={(ALICE, "s1"): [event(20, "second?", "B"), event(10, "first?", "A")]})
    turns = manager(client).get_conversation_history(ALICE, "s1", max_results=10)
    assert turns == [
        {"role": "user", "content": "first?"},
        {"role": "assistant", "content": "A"},
        {"role": "user", "content": "second?"},
        {"role": "assistant", "content": "B"},
    ]
    ((name, kw),) = client.calls
    assert (name, kw["actorId"], kw["sessionId"], kw["includePayloads"]) == ("list_events", ALICE, "s1", True)


def test_one_user_never_sees_another_users_history():
    client = StubClient(events={(ALICE, "s1"): [event(10, "alice secret", "ok")]})
    assert manager(client).get_conversation_history(BOB, "s1") == []
    assert client.calls[0][1]["actorId"] == BOB


def test_long_term_search_names_only_the_callers_namespaces():
    records = {ns.replace("{actorId}", ALICE): [f"alice {i}"] for i, ns in enumerate(LONG_TERM_NAMESPACES)}
    client = StubClient(records=records)
    assert manager(client).retrieve_memories(BOB, "anything") == []
    assert {kw["namespace"] for _, kw in client.calls} == set(actor_namespaces(BOB))
    assert all(ALICE not in kw["namespace"] for _, kw in client.calls)
    assert manager(StubClient(records=records)).retrieve_memories(ALICE, "anything") == ["alice 0", "alice 1"]


def test_namespaces_refuse_an_actor_id_that_could_escape_them():
    for bad in ("", "a/b", "../x"):
        with pytest.raises(ValueError):
            actor_namespaces(bad)


AWS_FAILURES = [
    ClientError({"Error": {"Code": "AccessDeniedException", "Message": "denied"}}, "RetrieveMemoryRecords"),
    EndpointConnectionError(endpoint_url="https://bedrock-agentcore.us-east-1.amazonaws.com"),
]


@pytest.mark.parametrize("failure", AWS_FAILURES, ids=["client-error", "connection-error"])
def test_aws_failures_return_nothing(failure):
    assert manager(StubClient(fail=failure)).get_conversation_history(ALICE, "s1") == []
    assert manager(StubClient(fail=failure)).retrieve_memories(ALICE, "q") == []


def test_a_bug_is_not_hidden_as_no_memory():
    with pytest.raises(TypeError):
        manager(StubClient(fail=TypeError("bug"))).retrieve_memories(ALICE, "q")


def test_disabled_memory_returns_nothing():
    off = MemoryManager(memory_id="")
    assert off.get_conversation_history(ALICE, "s1") == [] and off.retrieve_memories(ALICE, "q") == []


def test_namespaces_match_the_memory_stack():
    """The stack and the agent must agree, or long-term search finds nothing."""
    import pathlib

    stack = pathlib.Path(__file__).parents[2] / "lib" / "stacks" / "agentcore-memory-stack.ts"
    text = stack.read_text()
    for ns in LONG_TERM_NAMESPACES:
        assert f"'{ns}'" in text, ns


def test_many_facts_do_not_crowd_out_preferences():
    facts, preferences = actor_namespaces(ALICE)
    client = StubClient(records={facts: [f"fact {i}" for i in range(5)], preferences: ["likes short answers"]})
    got = manager(client).retrieve_memories(ALICE, "q", max_results=5)
    assert "likes short answers" in got
    assert len(got) == 5
