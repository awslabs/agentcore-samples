"""AgentCore Runtime entrypoint for the Tutorial 01 OpenAI payment agent."""

from __future__ import annotations

import json
import os

from bedrock_agentcore.runtime import BedrockAgentCoreApp
from openai_payment_agent import (
    DEFAULT_MODEL_ID,
    DEFAULT_MODEL_REGION,
    build_agent,
    build_model,
    payment_region,
    run_agent,
)
from openai_x402_tool import build_x402_fetch

app = BedrockAgentCoreApp()


# Payment context this entrypoint reads from the payload. It must come from the app
# backend as structured top-level fields; prompt text never supplies or overrides it.
_PAYMENT_CONTEXT_KEYS = frozenset({"payment_manager_arn", "user_id", "payment_session_id", "payment_instrument_id"})


def _resolve_payload(payload: object) -> dict:
    """Return the structured request payload.

    AgentCore CLI v1 (`agentcore invoke --payload`) and boto3 `invoke_agent_runtime` send the
    JSON body as is. AgentCore CLI v0's positional invoke wrapped it as {"prompt": "<json>"}.
    That legacy wrapper is unwrapped only when "prompt" is the payload's sole key and decodes
    to a JSON object carrying payment context. Every other payload is returned unchanged, so a
    JSON-shaped prompt in a normal request stays plain prompt text and never replaces or
    overrides the caller's structured payment context.
    """
    if not isinstance(payload, dict):
        return {}
    raw_prompt = payload.get("prompt")
    if set(payload) != {"prompt"} or not isinstance(raw_prompt, str):
        return payload
    try:
        inner = json.loads(raw_prompt)
    except ValueError:  # json.JSONDecodeError is a ValueError
        return payload
    if isinstance(inner, dict) and _PAYMENT_CONTEXT_KEYS & inner.keys():
        return inner
    return payload


@app.entrypoint
def invoke(payload: dict) -> dict:
    """Run the OpenAI agent with a caller-created, budget-bounded session."""
    payload = _resolve_payload(payload)
    required_fields = (
        "prompt",
        "payment_manager_arn",
        "payment_session_id",
        "payment_instrument_id",
        "user_id",
    )
    missing_fields = [name for name in required_fields if not payload.get(name)]
    if missing_fields:
        return {"error": f"Missing required fields in payload: {', '.join(missing_fields)}"}

    payment_manager_arn = payload["payment_manager_arn"]
    x402_fetch = build_x402_fetch(
        payment_manager_arn=payment_manager_arn,
        payment_instrument_id=payload["payment_instrument_id"],
        payment_session_id=payload["payment_session_id"],
        user_id=payload["user_id"],
        region=payment_region(payment_manager_arn),
    )
    agent = build_agent(
        build_model(
            os.getenv("BEDROCK_OPENAI_MODEL_REGION", DEFAULT_MODEL_REGION),
            os.getenv("BEDROCK_OPENAI_MODEL_ID", DEFAULT_MODEL_ID),
        ),
        x402_fetch,
    )
    return {"result": run_agent(agent, payload["prompt"])}


if __name__ == "__main__":
    app.run()
