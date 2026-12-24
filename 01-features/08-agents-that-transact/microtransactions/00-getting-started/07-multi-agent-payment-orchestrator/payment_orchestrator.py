"""
Multi-Agent Payment Orchestrator for AgentCore Runtime.

Three agents in one runtime:
- Research Agent: deep data gathering (Coinbase wallet, Session A)
- Discovery Agent: find cheap tools (Privy wallet, Session B)
- Orchestrator: routes tasks, monitors budgets, NO payment plugin

The app backend passes two session IDs and two instrument IDs via the
invocation payload. Each specialist gets its own plugin with its own
budget. The orchestrator cannot spend — structural enforcement.

Deployment (AgentCore CLI 1.3.0+, see README.md Step 3):
    agentcore create --name PaymentOrchestrator --template agent-python-minimal
    cp payment_orchestrator.py PaymentOrchestrator/app/agent/main.py
    agentcore deploy
"""

import json
import os

from bedrock_agentcore.payments import PaymentManager
from bedrock_agentcore.payments.integrations.strands import (
    AgentCorePaymentsPlugin,
    AgentCorePaymentsPluginConfig,
)
from bedrock_agentcore.runtime import BedrockAgentCoreApp
from strands import Agent
from strands.models import BedrockModel
from strands.tools import tool
from strands_tools import http_request

app = BedrockAgentCoreApp()

# Read at import time but do NOT hard-fail here — a missing var must not crash the
# runtime container on start. It is validated per-request in handle_request instead.
PAYMENT_MANAGER_ARN = os.environ.get("PAYMENT_MANAGER_ARN", "")
REGION = os.environ.get("AWS_REGION", "us-west-2")
MODEL_ID = os.environ.get("MODEL_ID", "us.anthropic.claude-sonnet-4-6")


# Payment context this entrypoint reads from the payload. It must come from the app
# backend as structured top-level fields; prompt text never supplies or overrides it.
_PAYMENT_CONTEXT_KEYS = frozenset(
    {"user_id", "research_session_id", "research_instrument_id", "discovery_session_id", "discovery_instrument_id"}
)


def _resolve_payload(payload):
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
def handle_request(payload, context=None):
    """Handle an invocation from the app backend.

    Args:
        payload: JSON dict with:
            - prompt: The user's request
            - user_id: User identifier
            - research_session_id: Session A (research agent budget)
            - research_instrument_id: Coinbase instrument
            - discovery_session_id: Session B (discovery agent budget)
            - discovery_instrument_id: Privy instrument
    """
    payload = _resolve_payload(payload)

    if not PAYMENT_MANAGER_ARN:
        return {"error": "PAYMENT_MANAGER_ARN is not set in the runtime environment."}

    prompt = payload.get("prompt", "Hello")
    # user_id is the payment isolation key: require it from the backend instead of
    # falling back to a shared default user.
    user_id = payload.get("user_id")

    research_session_id = payload.get("research_session_id")
    research_instrument_id = payload.get("research_instrument_id")
    discovery_session_id = payload.get("discovery_session_id")
    discovery_instrument_id = payload.get("discovery_instrument_id")

    if not all(
        [
            user_id,
            research_session_id,
            research_instrument_id,
            discovery_session_id,
            discovery_instrument_id,
        ]
    ):
        return {"error": "Missing user_id, session or instrument IDs in payload"}

    # --- Specialist plugins (each with own session + instrument) ---

    research_plugin = AgentCorePaymentsPlugin(
        config=AgentCorePaymentsPluginConfig(
            payment_manager_arn=PAYMENT_MANAGER_ARN,
            user_id=user_id,
            payment_instrument_id=research_instrument_id,
            payment_session_id=research_session_id,
            region=REGION,
            network_preferences_config=["eip155:84532", "base-sepolia"],
        )
    )

    discovery_plugin = AgentCorePaymentsPlugin(
        config=AgentCorePaymentsPluginConfig(
            payment_manager_arn=PAYMENT_MANAGER_ARN,
            user_id=user_id,
            payment_instrument_id=discovery_instrument_id,
            payment_session_id=discovery_session_id,
            region=REGION,
            network_preferences_config=["eip155:84532", "base-sepolia"],
        )
    )

    # --- Budget check tool (orchestrator only) ---

    manager = PaymentManager(payment_manager_arn=PAYMENT_MANAGER_ARN, region_name=REGION)

    @tool
    def check_budgets() -> str:
        """Check remaining budget for each specialist agent.

        Returns:
            JSON with per-agent spend and remaining budget.
        """
        results = {}
        for label, sid in [
            ("research_agent", research_session_id),
            ("discovery_agent", discovery_session_id),
        ]:
            sess = manager.get_payment_session(
                user_id=user_id,
                payment_session_id=sid,
            )
            results[label] = {
                "session_id": sid,
                "available": sess.get("availableLimits", {}).get("availableSpendAmount", "N/A"),
                "budget": sess.get("limits", {}).get("maxSpendAmount", "N/A"),
            }
        return json.dumps(results, indent=2)

    # --- Specialist agents ---

    model = BedrockModel(model_id=MODEL_ID, streaming=True)

    research_agent = Agent(
        model=model,
        tools=[http_request],
        plugins=[research_plugin],
        system_prompt=(
            "You are a research specialist. Use http_request to access paid endpoints "
            "on the Coinbase Bazaar (Base Sepolia testnet). "
            "IMPORTANT: Only use GET requests. Never use POST, PUT, or DELETE. "
            "When you discover endpoints, look for the URL in the 'resource' field. "
            "Payment is handled automatically via x402. "
            "Report what data you found and what it cost."
        ),
    )

    discovery_agent = Agent(
        model=model,
        tools=[http_request],
        plugins=[discovery_plugin],
        system_prompt=(
            "You are a data discovery specialist. Use http_request to access paid "
            "endpoints on the Coinbase Bazaar (Base Sepolia testnet). "
            "IMPORTANT: Only use GET requests. Never use POST, PUT, or DELETE. "
            "Payment is handled automatically via x402. "
            "Report what you found and the cost."
        ),
    )

    # --- Orchestrator (NO plugin — cannot spend) ---

    orchestrator = Agent(
        model=model,
        tools=[
            research_agent.as_tool(
                name="research_agent",
                description="Research specialist with Coinbase wallet and its own payment budget.",
            ),
            discovery_agent.as_tool(
                name="discovery_agent",
                description="Discovery specialist with Privy wallet and its own payment budget. Use as fallback.",
            ),
            check_budgets,
        ],
        system_prompt=(
            "You are an orchestrator that coordinates specialist agents.\n"
            "- research_agent: paid data lookups (own budget, Coinbase wallet)\n"
            "- discovery_agent: paid data lookups (own budget, Privy wallet)\n"
            "- check_budgets: monitor spend across both agents\n\n"
            "You cannot make payments yourself. Only the specialists can spend.\n"
            "If one agent's budget is exhausted, route remaining work to the other.\n"
            "After tasks complete, check budgets and report total spend."
        ),
    )

    result = orchestrator(prompt)
    return {"response": result.message.get("content", [{}])[0].get("text", str(result))}


if __name__ == "__main__":
    app.run()
