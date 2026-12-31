import logging
import os
from pathlib import Path

import uvicorn
from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.routes import create_agent_card_routes, create_jsonrpc_routes
from a2a.server.tasks import InMemoryTaskStore
from a2a.types import AgentCapabilities, AgentCard, AgentInterface, AgentSkill
from agent_executor import WebSearchAgentExecutor
from dotenv import load_dotenv
from openinference.instrumentation.openai_agents import OpenAIAgentsInstrumentor
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route

OpenAIAgentsInstrumentor().instrument()


# Load environment variables from .env file
env_path = Path(__file__).parent / ".env"
load_dotenv(dotenv_path=env_path)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

runtime_url = os.getenv("AGENTCORE_RUNTIME_URL", "http://127.0.0.1:9000/")
host, port = "0.0.0.0", 9000

agent_card = AgentCard(
    name="WebSearch Agent",
    description="Web search agent that provides AWS documentation and solutions by searching for relevant information",
    supported_interfaces=[
        AgentInterface(protocol_binding="JSONRPC", protocol_version="1.0", url=runtime_url),
        # Keeps A2A v0.3 clients working against the same endpoint
        AgentInterface(protocol_binding="JSONRPC", protocol_version="0.3", url=runtime_url),
    ],
    version="0.3.0",
    default_input_modes=["text/plain"],
    default_output_modes=["text/plain"],
    capabilities=AgentCapabilities(streaming=True, push_notifications=False),
    skills=[
        AgentSkill(
            id="websearch",
            name="Web Search",
            description="Search AWS documentation and provide solutions for operational issues",
            tags=["websearch", "aws", "documentation", "solutions"],
            examples=[
                "Find documentation for fixing high CPU usage in EC2",
                "Search for solutions to RDS connection timeout issues",
                "Get remediation steps for Lambda function errors",
            ],
        ),
        AgentSkill(
            id="aws-documentation",
            name="AWS Documentation Search",
            description="Search and retrieve AWS documentation and best practices",
            tags=["aws", "documentation", "search"],
            examples=[
                "Search for AWS CloudWatch best practices",
                "Find AWS troubleshooting guides",
            ],
        ),
    ],
)

# Create request handler with executor
request_handler = DefaultRequestHandler(
    agent_executor=WebSearchAgentExecutor(), task_store=InMemoryTaskStore(), agent_card=agent_card
)


async def ping(request):
    """Ping endpoint"""
    return JSONResponse({"status": "healthy"})


# Create A2A server with agent card, JSON-RPC and health routes
app = Starlette(
    routes=[
        *create_agent_card_routes(agent_card),
        *create_jsonrpc_routes(request_handler, rpc_url="/", enable_v0_3_compat=True),
        Route("/ping", ping, methods=["GET"]),
    ]
)

logger.info("✅ A2A Server configured")
logger.info(f"📍 Server URL: {runtime_url}")
logger.info(f"🏓 Ping: {runtime_url}/ping")

if __name__ == "__main__":
    uvicorn.run(app, host=host, port=port)
