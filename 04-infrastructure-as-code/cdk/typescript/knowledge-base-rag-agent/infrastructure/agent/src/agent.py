"""
Knowledge Base RAG Agent - Agent Definition

This module defines the Strands agent with tools for RAG-based knowledge retrieval.
"""

import logging
import os

from strands import Agent
from strands.models import BedrockModel

from src.tools.knowledge_base import search_knowledge_base

logger = logging.getLogger(__name__)


def guardrail_settings() -> dict:
    """BedrockModel settings for the guardrail in GUARDRAIL_ID and GUARDRAIL_VERSION."""
    guardrail_id = os.environ.get("GUARDRAIL_ID")
    guardrail_version = os.environ.get("GUARDRAIL_VERSION")
    if not guardrail_id or not guardrail_version:
        # Fail closed: the template always sets both, so a missing value is a
        # broken deployment, not a reason to call the model unfiltered
        raise RuntimeError("GUARDRAIL_ID and GUARDRAIL_VERSION must be set")
    return {
        "guardrail_id": guardrail_id,
        "guardrail_version": guardrail_version,
        # Evaluate the whole conversation, including the knowledge base
        # passages the agent retrieves, not only the latest user message
        "guardrail_latest_message": False,
    }


def create_agent() -> Agent:
    """
    Create and configure the Strands agent.

    Returns:
        Configured Strands Agent instance
    """
    # Get model configuration from environment
    model_id = os.environ.get("MODEL_ID", "us.anthropic.claude-sonnet-5-5")
    region = os.environ.get("AWS_REGION", "us-east-1")

    logger.info(f"Creating agent with model: {model_id} in region: {region}")

    # Configure the Bedrock model, with the template's guardrail when set
    model = BedrockModel(model_id=model_id, region_name=region, **guardrail_settings())

    # Define the system prompt
    system_prompt = """You are a helpful AI assistant powered by Amazon Bedrock AgentCore.

You have access to a knowledge base containing documents uploaded by the user. ALWAYS use the search_knowledge_base tool first when:
- The user asks about specific topics, products, or documentation
- The user asks questions that might be answered by uploaded documents
- You're unsure if your general knowledge is sufficient

Your capabilities include:
1. Searching the knowledge base for relevant information
2. Providing helpful and accurate information with source citations
3. Maintaining context across conversations

When answering questions:
- Search the knowledge base first for any factual or domain-specific questions
- Be concise and accurate
- Cite sources when providing information from the knowledge base
- If the knowledge base doesn't have relevant information, say so and provide general guidance

Always be helpful, harmless, and honest."""

    # Create the agent with tools
    agent = Agent(
        model=model,
        system_prompt=system_prompt,
        tools=[search_knowledge_base],
        # No streaming to stdout: the default handler prints every reply,
        # which would copy chat content into the runtime's logs
        callback_handler=None,
    )

    logger.info("Agent created successfully")
    return agent
