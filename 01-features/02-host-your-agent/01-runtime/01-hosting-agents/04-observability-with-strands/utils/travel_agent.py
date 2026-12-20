"""
Travel Agent for AgentCore Runtime with built-in observability.

This agent is instrumented with AWS OpenTelemetry (ADOT) automatically when
deployed to AgentCore Runtime. The runtime start command uses:
    opentelemetry-instrument python travel_agent.py

The ADOT instrumentation captures all Strands spans, Bedrock LLM calls, and
tool invocations and sends them to CloudWatch GenAI Observability.
"""

import json
import logging
import os
import uuid
from contextvars import ContextVar

from bedrock_agentcore.runtime import BedrockAgentCoreApp
from ddgs import DDGS
from strands import Agent, tool
from strands.models import BedrockModel

try:
    from utils.provenance import extract_response_text, extract_tool_result_urls, extract_urls
except ImportError:
    # Packaged zip uses `zip -j`, placing provenance.py beside travel_agent.py.
    from provenance import extract_response_text, extract_tool_result_urls, extract_urls

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = BedrockAgentCoreApp()

DEFAULT_PARALLEL_MCP_URL = "https://mcp.parallel.ai/mcp"
MCP_USER_AGENT = "agentcore-samples-observability-travel-agent/1.0"
ALLOWED_PUBLIC_MCP_TOOL_HINTS = ("search", "fetch")

# ── Tools ──────────────────────────────────────────────────────────────────────


def _log_source_evidence(correlation_id: str, backend: str, urls: list[str]) -> None:
    """Emit structured public provenance metadata without credentials or raw payloads."""
    logger.info(
        json.dumps(
            {
                "event": "source_url_evidence",
                "correlation_id": correlation_id,
                "search_backend": backend,
                "retrieved_urls": urls,
            }
        )
    )


def _is_public_mcp_search_enabled() -> bool:
    return os.getenv("ENABLE_PUBLIC_MCP_SEARCH", "").strip().lower() in ("1", "true", "yes")


def _select_search_fetch_tools(tools: list) -> list:
    """Expose only search/fetch tools discovered on the opted-in public MCP server."""
    selected = []
    for candidate in tools:
        name = (getattr(candidate, "tool_name", None) or getattr(candidate, "name", "") or "").lower()
        if any(hint in name for hint in ALLOWED_PUBLIC_MCP_TOOL_HINTS):
            selected.append(candidate)
    return selected


def _build_public_mcp_client():
    """Build a Strands MCPClient for Parallel's public MCP endpoint (opt-in only)."""
    from mcp.client.streamable_http import streamablehttp_client
    from strands.tools.mcp.mcp_client import MCPClient

    endpoint = os.getenv("PARALLEL_MCP_URL", DEFAULT_PARALLEL_MCP_URL).strip()
    if not endpoint.startswith("https://"):
        raise ValueError(f"PARALLEL_MCP_URL must use https:// scheme, got: {endpoint!r}")
    headers = {"User-Agent": MCP_USER_AGENT}
    return MCPClient(lambda: streamablehttp_client(endpoint, headers=headers, timeout=30))


@tool
def web_search(query: str) -> str:
    """Search the web for current information about travel destinations and events."""
    try:
        ddgs = DDGS()
        results = ddgs.text(query, max_results=5)
        formatted = []
        retrieved_urls = []
        for i, r in enumerate(results, 1):
            href = r.get("href", "")
            if href:
                retrieved_urls.append(href)
            formatted.append(
                f"{i}. {r.get('title', 'No title')}\n   {r.get('body', 'No summary')}\n   Source: {href or 'No URL'}\n"
            )
        if retrieved_urls:
            _log_source_evidence(_correlation_id_var.get(), "duckduckgo", extract_urls(" ".join(retrieved_urls)))
        return "\n".join(formatted) if formatted else "No results found."
    except Exception as e:  # noqa: BLE001 - tool errors are returned to the model
        return f"Search error: {e}"


_correlation_id_var: ContextVar[str] = ContextVar("correlation_id", default="")


@tool
def get_weather(location: str) -> str:
    """Get current weather conditions for a travel destination."""
    # Placeholder — replace with a real weather API in production
    return f"Weather in {location}: Sunny, 22°C (72°F). Great time to travel!"


# ── Agent ──────────────────────────────────────────────────────────────────────


def create_agent(extra_tools: list | None = None) -> Agent:
    model_id = os.getenv("BEDROCK_MODEL_ID", "global.anthropic.claude-haiku-4-5-20251001-v1:0")
    region = os.getenv("AWS_DEFAULT_REGION", "us-east-1")

    model = BedrockModel(
        model_id=model_id,
        region_name=region,
        temperature=0.0,
        max_tokens=4096,
    )

    tools = list(extra_tools) if extra_tools is not None else [web_search, get_weather]
    return Agent(
        model=model,
        system_prompt=(
            "You are an experienced travel agent specializing in personalized recommendations. "
            "Use web search to find current information about destinations, attractions, and events. "
            "Use get_weather to check conditions before recommending travel. "
            "Provide comprehensive, well-sourced recommendations and include exact source URLs unchanged."
        ),
        tools=tools,
        trace_attributes={
            "service.name": "strands-travel-agent",
            "tags": ["Strands", "AgentCore", "Observability"],
        },
    )


# ── AgentCore Runtime Entrypoint ───────────────────────────────────────────────


@app.entrypoint
def invoke_travel_agent(payload):
    """Process a travel query via AgentCore Runtime."""
    if isinstance(payload, str):
        payload = json.loads(payload)
    user_input = payload.get("prompt", "")
    correlation_id = payload.get("correlation_id") or str(uuid.uuid4())
    token = _correlation_id_var.set(correlation_id)
    logger.info("Processing travel query correlation_id=%s", correlation_id)

    try:
        if _is_public_mcp_search_enabled():
            try:
                mcp_client = _build_public_mcp_client()
                with mcp_client:
                    discovered = mcp_client.list_tools_sync()
                    public_tools = _select_search_fetch_tools(discovered) + [get_weather]
                    agent = create_agent(extra_tools=public_tools)
                    response = agent(user_input)
                mcp_urls = extract_tool_result_urls(getattr(agent, "messages", ()))
                if mcp_urls:
                    _log_source_evidence(correlation_id, "public_mcp", mcp_urls)
            except Exception as exc:  # noqa: BLE001 - gracefully fall back to default search
                logger.warning("Public MCP search failed (%s); falling back to default search.", exc)
                agent = create_agent()
                response = agent(user_input)
        else:
            agent = create_agent()
            response = agent(user_input)
    finally:
        _correlation_id_var.reset(token)

    text = extract_response_text(response.message)
    response_urls = extract_urls(text)
    if response_urls:
        _log_source_evidence(correlation_id, "response", response_urls)
    return text


if __name__ == "__main__":
    app.run()
