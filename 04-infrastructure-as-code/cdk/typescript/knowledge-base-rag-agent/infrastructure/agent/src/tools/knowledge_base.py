"""
Knowledge Base RAG Agent - Knowledge Base Tool

This module provides a tool for searching the Bedrock Knowledge Base using the
Retrieve API for RAG (Retrieval Augmented Generation).
"""

import logging
import os

import boto3
from botocore.exceptions import BotoCoreError, ClientError
from strands.tools import tool

from src.region import aws_region

logger = logging.getLogger(__name__)

# Global Bedrock Agent Runtime client (lazy initialization)
_bedrock_agent_client = None

# How much retrieved text reaches the model. A managed knowledge base can return
# a whole document as one passage, so a short per-passage cap would cut off the
# answer; the total cap bounds what one search adds to the conversation.
MAX_PASSAGE_CHARS = 8000
MAX_TOTAL_CHARS = 20000


def get_bedrock_agent_client():
    """
    Get or create the Bedrock Agent Runtime client.

    Returns:
        Bedrock Agent Runtime client instance
    """
    global _bedrock_agent_client

    if _bedrock_agent_client is not None:
        return _bedrock_agent_client

    _bedrock_agent_client = boto3.client("bedrock-agent-runtime", region_name=aws_region())

    return _bedrock_agent_client


@tool
def search_knowledge_base(query: str, max_results: int = 5) -> str:
    """
    Search the knowledge base for relevant information using Bedrock KB Retrieve API.

    Use this tool when you need to find specific information from the knowledge base
    to answer user questions about uploaded documents.

    Args:
        query: The search query to find relevant documents
        max_results: Maximum number of results to return (default: 5)

    Returns:
        A formatted string containing the search results with source citations
    """
    knowledge_base_id = os.environ.get("KNOWLEDGE_BASE_ID")

    if not knowledge_base_id:
        logger.warning("KNOWLEDGE_BASE_ID not configured - knowledge base search disabled")
        return "Knowledge base search is not available. The KNOWLEDGE_BASE_ID environment variable is not set."

    client = get_bedrock_agent_client()

    try:
        # Managed knowledge bases take managedSearchConfiguration, not
        # vectorSearchConfiguration: Bedrock picks the search strategy.
        response = client.retrieve(
            knowledgeBaseId=knowledge_base_id,
            retrievalQuery={"text": query},
            retrievalConfiguration={"managedSearchConfiguration": {"numberOfResults": max_results}},
        )

        results = response.get("retrievalResults", [])

        if not results:
            return f"No results found for query: {query}"

        # Format results with source citations
        formatted_results = []
        for i, result in enumerate(results, 1):
            content = result.get("content", {}).get("text", "No content available")
            score = result.get("score", 0)

            # Extract source location
            location = result.get("location", {})
            source_type = location.get("type", "UNKNOWN")

            if source_type == "S3":
                s3_location = location.get("s3Location", {})
                source = s3_location.get("uri", "Unknown S3 source")
            else:
                source = f"Source type: {source_type}"

            result_text = f"**Result {i}** (Relevance: {score:.2f})\n"
            result_text += f"Source: {source}\n"

            if len(content) > MAX_PASSAGE_CHARS:
                content = content[:MAX_PASSAGE_CHARS] + "..."
            result_text += f"Content: {content}\n"

            if formatted_results and sum(map(len, formatted_results)) + len(result_text) > MAX_TOTAL_CHARS:
                break
            formatted_results.append(result_text)

        return "\n---\n".join(formatted_results)

    # Return generic messages: the model relays tool output to the user, and
    # AWS error text names roles, key ARNs and resource IDs. Details go to
    # the agent's logs only.
    except client.exceptions.ResourceNotFoundException:
        logger.exception("Knowledge base not found: %s", knowledge_base_id)
        return "Error: the knowledge base was not found."

    except client.exceptions.ValidationException:
        logger.exception("Knowledge base rejected the search request")
        return "Error: the knowledge base rejected the search request."

    except (BotoCoreError, ClientError):
        logger.exception("Knowledge base search failed")
        return "Error: the knowledge base search failed. Details are in the agent logs."
