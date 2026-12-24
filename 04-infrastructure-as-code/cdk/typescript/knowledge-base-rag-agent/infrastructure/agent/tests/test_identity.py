"""Tests for the caller identity and session binding (src/identity.py, src/main.py)."""

import time
from types import SimpleNamespace
from unittest import mock

import jwt as pyjwt
import pytest
from conftest import CLIENT_ID, ISSUER, OTHER_KEY, SIGNING_KEY
from src import main
from src.identity import IdentityError, caller_from_context

ALICE = "11111111-aaaa-4aaa-8aaa-111111111111"
BOB = "22222222-bbbb-4bbb-8bbb-222222222222"


def jwt(claims: dict, key=SIGNING_KEY, alg="RS256") -> str:
    now = int(time.time())
    base = {"iss": ISSUER, "iat": now, "exp": now + 3600, "client_id": CLIENT_ID, "token_use": "access"}
    return pyjwt.encode({**base, **claims}, key, algorithm=alg)


def context(sub=ALICE, session=None, header="Authorization", scheme="Bearer", token=None, **claims):
    token = token or jwt({"sub": sub, **claims})
    return SimpleNamespace(
        request_headers={header: f"{scheme} {token}"},
        session_id=session if session is not None else f"{sub}-1766300000000-0123456789abcdef",
    )


def test_user_comes_from_the_token_and_session_from_the_runtime():
    caller = caller_from_context(context())
    assert caller.user_id == ALICE
    assert caller.session_id.startswith(f"{ALICE}-")


def test_header_name_is_case_insensitive():
    assert caller_from_context(context(header="authorization")).user_id == ALICE


@pytest.mark.parametrize(
    "ctx",
    [
        SimpleNamespace(request_headers=None, session_id=f"{ALICE}-1"),
        SimpleNamespace(request_headers={}, session_id=f"{ALICE}-1"),
        None,
        context(scheme="Basic"),
        context(token_use="id"),
        context(sub=""),
        context(client_id="another-client"),
        context(iss="https://cognito-idp.us-east-1.amazonaws.com/us-east-1_Other"),
        context(exp=int(time.time()) - 60),
        context(token=jwt({"sub": ALICE}, key=OTHER_KEY)),
        context(
            token=pyjwt.encode(
                {
                    "sub": ALICE,
                    "token_use": "access",
                    "client_id": CLIENT_ID,
                    "iss": ISSUER,
                    "iat": 1,
                    "exp": 4102444800,
                },
                None,
                algorithm="none",
            )
        ),
        SimpleNamespace(request_headers={"Authorization": "Bearer not-a-jwt"}, session_id=f"{ALICE}-1"),
    ],
    ids=[
        "no-headers",
        "empty-headers",
        "no-context",
        "not-bearer",
        "id-token",
        "no-sub",
        "other-client",
        "other-issuer",
        "expired",
        "forged-signature",
        "alg-none",
        "not-jwt",
    ],
)
def test_refuses_without_a_valid_access_token(ctx):
    with pytest.raises(IdentityError):
        caller_from_context(ctx)


def test_refuses_when_the_user_pool_is_not_configured(monkeypatch):
    monkeypatch.delenv("COGNITO_USER_POOL_ID")
    with pytest.raises(IdentityError):
        caller_from_context(context())


@pytest.mark.parametrize(
    "session",
    [f"{BOB}-1766300000000-0123456789abcdef", ALICE, "", f"x{ALICE}-1", "default"],
    ids=["other-users-session", "bare-sub", "empty", "prefix-not-at-start", "default"],
)
def test_refuses_a_session_the_caller_does_not_own(session):
    with pytest.raises(IdentityError):
        caller_from_context(context(session=session))


@pytest.fixture
def runtime():
    """main.invoke with the model and memory replaced by fakes."""
    memory = mock.Mock()
    memory.get_conversation_history.return_value = []
    memory.retrieve_memories.return_value = []
    agents = []

    def make_agent(**kwargs):
        agent = mock.Mock(return_value=SimpleNamespace(message={"content": [{"text": "answer"}]}))
        agents.append(agent)
        return agent

    with (
        mock.patch.object(main, "get_memory_manager", return_value=memory),
        mock.patch.object(main, "create_agent", side_effect=make_agent),
    ):
        yield SimpleNamespace(memory=memory, agents=agents)


def test_payload_user_and_session_are_ignored(runtime):
    result = main.invoke({"prompt": "hi", "user_id": BOB, "session_id": f"{BOB}-1"}, context())
    assert result["status"] == "success"
    for call in runtime.memory.method_calls:
        assert call.kwargs["actor_id"] == ALICE
        if "session_id" in call.kwargs:
            assert call.kwargs["session_id"].startswith(f"{ALICE}-")


def test_refused_invocation_touches_nothing(runtime):
    result = main.invoke({"prompt": "hi", "user_id": ALICE}, context(session=f"{BOB}-1"))
    assert result == {"response": "Not authorized.", "status": "error"}
    assert runtime.memory.method_calls == []
    assert runtime.agents == []


def test_each_invocation_gets_its_own_agent(runtime):
    main.invoke({"prompt": "first"}, context())
    main.invoke({"prompt": "second"}, context(sub=BOB))
    assert len(runtime.agents) == 2
    assert runtime.agents[0] is not runtime.agents[1]
    runtime.agents[1].assert_called_once_with("second")


def test_errors_do_not_reach_the_caller(runtime):
    runtime.memory.retrieve_memories.side_effect = RuntimeError("arn:aws:secret internal detail")
    result = main.invoke({"prompt": "hi"}, context())
    assert result["status"] == "error"
    assert "internal detail" not in result["response"]


@pytest.mark.parametrize(
    "prompt",
    [
        [{"guardContent": {"text": {"text": "hello"}}}, {"text": "unfiltered"}],
        {"text": "hi"},
        42,
        "",
        "   ",
        "x" * (main.MAX_PROMPT_LENGTH + 1),
    ],
    ids=["content-block-list", "dict", "number", "empty", "blank", "too-long"],
)
def test_refuses_a_prompt_the_chat_api_would_refuse(runtime, prompt):
    # The runtime is reachable directly, so it applies the chat API's checks itself
    result = main.invoke({"prompt": prompt}, context())
    assert result["status"] == "error"
    assert runtime.agents == []
    assert runtime.memory.method_calls == []


def test_accepts_a_prompt_at_the_length_limit(runtime):
    result = main.invoke({"prompt": "x" * main.MAX_PROMPT_LENGTH}, context())
    assert result["status"] == "success"
    runtime.agents[0].assert_called_once_with("x" * main.MAX_PROMPT_LENGTH)


def test_refuses_a_payload_that_is_not_an_object(runtime):
    assert main.invoke(["not", "a", "dict"], context())["status"] == "error"
    assert runtime.agents == []
