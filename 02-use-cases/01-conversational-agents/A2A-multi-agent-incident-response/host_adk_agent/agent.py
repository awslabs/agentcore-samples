from a2a.client import ClientConfig, ClientFactory
from a2a.utils import TransportProtocol
from bedrock_agentcore.identity.auth import requires_access_token
from google.adk.agents.llm_agent import Agent
from google.adk.agents.remote_a2a_agent import RemoteA2aAgent
from google.protobuf.json_format import MessageToDict
from prompt import SYSTEM_PROMPT
from urllib.parse import quote
import httpx
import os
import uuid

IS_DOCKER = os.getenv("DOCKER_CONTAINER", "0") == "1"
GOOGLE_MODEL_ID = os.getenv("GOOGLE_MODEL_ID", "gemini-2.5-flash")

if IS_DOCKER:
    from utils import get_ssm_parameter, get_aws_info
else:
    from host_adk_agent.utils import get_ssm_parameter, get_aws_info


# AWS and agent configuration
account_id, region = get_aws_info()

MONITOR_AGENT_ID = get_ssm_parameter("/monitoragent/agentcore/runtime-id")
MONITOR_PROVIDER_NAME = get_ssm_parameter("/monitoragent/agentcore/provider-name")
MONITOR_AGENT_ARN = f"arn:aws:bedrock-agentcore:{region}:{account_id}:runtime/{MONITOR_AGENT_ID}"

WEBSEARCH_AGENT_ID = get_ssm_parameter("/websearchagent/agentcore/runtime-id")
WEBSEARCH_PROVIDER_NAME = get_ssm_parameter("/websearchagent/agentcore/provider-name")
WEBSEARCH_AGENT_ARN = f"arn:aws:bedrock-agentcore:{region}:{account_id}:runtime/{WEBSEARCH_AGENT_ID}"


def _create_client_factory(provider_name: str, session_id: str, actor_id: str):
    """Create a lazy client factory that creates fresh httpx clients on demand."""

    def _get_authenticated_client() -> httpx.AsyncClient:
        """Create a fresh httpx client with authentication in current event loop."""

        @requires_access_token(
            provider_name=provider_name,
            scopes=[],
            auth_flow="M2M",
            into="bearer_token",
            force_authentication=True,
        )
        def _create_client(bearer_token: str = str()) -> httpx.AsyncClient:
            headers = {
                "Authorization": f"Bearer {bearer_token}",
                "X-Amzn-Bedrock-AgentCore-Runtime-Session-Id": session_id,
                "X-Amzn-Bedrock-AgentCore-Runtime-Custom-Actorid": actor_id,
            }

            return httpx.AsyncClient(
                timeout=httpx.Timeout(timeout=300.0),
                headers=headers,
                limits=httpx.Limits(max_keepalive_connections=5, max_connections=10),
            )

        return _create_client()

    def _client_config(httpx_client: httpx.AsyncClient) -> ClientConfig:
        return ClientConfig(
            httpx_client=httpx_client,
            streaming=False,
            supported_protocol_bindings=[TransportProtocol.JSONRPC],
        )

    class LazyClientFactory(ClientFactory):
        """Factory that creates fresh httpx clients on each create() call."""

        def __init__(self):
            # Authenticated httpx client used by RemoteA2aAgent for agent card resolution
            super().__init__(config=_client_config(_get_authenticated_client()))

        def create(self, card, interceptors=None):
            """Create a fresh httpx client in current event loop and return A2A Client."""
            fresh_factory = ClientFactory(config=_client_config(_get_authenticated_client()))
            return fresh_factory.create(card, interceptors=interceptors)

    return LazyClientFactory()


def get_root_agent(session_id: str, actor_id: str):
    # Create monitor agent
    monitor_agent_card_url = (
        f"https://bedrock-agentcore.{region}.amazonaws.com/runtimes/"
        f"{quote(MONITOR_AGENT_ARN, safe='')}/invocations/.well-known/agent-card.json"
    )

    monitor_agent = RemoteA2aAgent(
        name="monitor_agent",
        description="Agent that handles monitoring tasks.",
        agent_card=monitor_agent_card_url,
        a2a_client_factory=_create_client_factory(
            provider_name=MONITOR_PROVIDER_NAME,
            session_id=session_id,
            actor_id=actor_id,
        ),
    )

    # Create websearch agent
    websearch_agent_card_url = (
        f"https://bedrock-agentcore.{region}.amazonaws.com/runtimes/"
        f"{quote(WEBSEARCH_AGENT_ARN, safe='')}/invocations/.well-known/agent-card.json"
    )

    websearch_agent = RemoteA2aAgent(
        name="websearch_agent",
        description="Web search agent for finding AWS solutions, documentation, and best practices.",
        agent_card=websearch_agent_card_url,
        a2a_client_factory=_create_client_factory(
            provider_name=WEBSEARCH_PROVIDER_NAME,
            session_id=session_id,
            actor_id=actor_id,
        ),
    )

    # Create root agent
    root_agent = Agent(
        model=GOOGLE_MODEL_ID,
        name="root_agent",
        instruction=SYSTEM_PROMPT,
        sub_agents=[monitor_agent, websearch_agent],
    )

    return root_agent


async def get_agent_and_card(session_id: str, actor_id: str):
    """
    Lazy initialization of the root agent.
    This is called inside the entrypoint where workload identity is available.
    """

    root_agent = get_root_agent(session_id=session_id, actor_id=actor_id)

    async def get_agents_cards():
        agents_info = {}
        sub_agents = root_agent.sub_agents

        for agent in sub_agents:
            agent_data = {}

            # Access the source URL before resolution
            if hasattr(agent, "_agent_card_source"):
                agent_data["agent_card_url"] = agent._agent_card_source

            # Ensure resolution and access full agent card
            if hasattr(agent, "_ensure_resolved"):
                await agent._ensure_resolved()

                if hasattr(agent, "_agent_card") and agent._agent_card:
                    card = agent._agent_card
                    agent_data["agent_card"] = MessageToDict(card)

            agents_info[agent.name] = agent_data

        return agents_info

    # Get agents cards info
    agents_cards = await get_agents_cards()

    return root_agent, agents_cards


if not IS_DOCKER:
    session_id = str(uuid.uuid4())
    actor_id = "webadk"
    root_agent = get_root_agent(session_id=session_id, actor_id=actor_id)
