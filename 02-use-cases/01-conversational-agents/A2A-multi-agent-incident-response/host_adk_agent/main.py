import logging
from dotenv import load_dotenv
from google.adk.sessions import InMemorySessionService
from google.adk.runners import Runner
from google.genai import types
from bedrock_agentcore import BedrockAgentCoreApp

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Load environment variables from .env file
load_dotenv()

APP_NAME = "HostAgentA2A"

app = BedrockAgentCoreApp()

session_service = InMemorySessionService()

# One root agent per (actor, session) so A2A calls carry that session's headers
root_agents = {}


@app.entrypoint
async def call_agent(payload: dict, context):
    session_id = context.session_id
    logger.info(f"Received request with session_id: {session_id}")

    actor_id = context.request_headers["x-amzn-bedrock-agentcore-runtime-custom-actorid"]

    if not actor_id:
        raise Exception("Actor id is not is not set")

    if not session_id:
        raise Exception("Context session_id is not set")

    agent_key = (actor_id, session_id)
    if agent_key not in root_agents:
        # Import agent creation inside entrypoint so workload identity is available
        from agent import get_agent_and_card

        logger.info("Initializing root agent and resolving agent cards...")
        # Create root agent once per session - LazyClientFactory creates fresh httpx
        # clients on each A2A invocation in the current event loop context
        try:
            root_agents[agent_key], agents_cards = await get_agent_and_card(session_id=session_id, actor_id=actor_id)
            logger.info(f"Successfully initialized root agent. Agent cards: {list(agents_cards.keys())}")
        except Exception as e:
            logger.error(f"Failed to initialize root agent: {e}", exc_info=True)
            raise

        yield agents_cards

    root_agent = root_agents[agent_key]

    query = payload.get("prompt")
    logger.info(f"Processing query: {query}")

    if not query:
        raise KeyError("'prompt' field is required in payload")

    in_memory_session = await session_service.get_session(app_name=APP_NAME, user_id=actor_id, session_id=session_id)

    if not in_memory_session:
        # Session doesn't exist, create it
        _ = await session_service.create_session(app_name=APP_NAME, user_id=actor_id, session_id=session_id)

    runner = Runner(agent=root_agent, app_name=APP_NAME, session_service=session_service)

    content = types.Content(role="user", parts=[types.Part(text=query)])

    # Use async run to properly maintain event loop across invocations
    async for event in runner.run_async(user_id=actor_id, session_id=session_id, new_message=content):
        yield event


if __name__ == "__main__":
    app.run()  # Ready to run on Bedrock AgentCore
