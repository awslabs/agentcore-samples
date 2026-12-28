"""
Knowledge Base RAG Agent - Main Entry Point

This module provides the entry point for the AgentCore Runtime.
It wraps the Strands agent with BedrockAgentCoreApp for deployment.

Based on: https://strandsagents.com/latest/documentation/docs/user-guide/deploy/deploy_to_bedrock_agentcore/python/
"""

import logging
import os

from bedrock_agentcore.runtime import BedrockAgentCoreApp

from src.agent import MAX_HISTORY_MESSAGES, create_agent
from src.identity import IdentityError, caller_from_context
from src.memory import MemoryManager
from src.region import aws_region

# Configure logging
logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)

# Create the AgentCore app
app = BedrockAgentCoreApp()

# The chat API's limit (API Gateway request model and the chat Lambda)
MAX_PROMPT_LENGTH = 4000

# One memory client per process. The agent itself is built per invocation:
# a Strands Agent keeps its conversation in memory, and one runtime process
# can serve several users' sessions.
_memory_manager = None


def get_memory_manager():
    """Lazy initialization of the memory manager."""
    global _memory_manager
    if _memory_manager is None:
        _memory_manager = MemoryManager(
            memory_id=os.environ.get("MEMORY_ID"),
            region=aws_region(),
        )
    return _memory_manager


@app.entrypoint
def invoke(payload: dict, context=None) -> dict:
    """
    Handler for agent invocation.

    Args:
        payload: Request payload containing:
            - prompt: User message
        context: AgentCore request context. The user comes from the access
            token AgentCore validated, and the session from the runtime
            session header; payload user_id and session_id are ignored.

    Returns:
        Response containing the agent's reply
    """
    try:
        caller = caller_from_context(context)
    except IdentityError as e:
        logger.warning(f"Refused invocation: {e}")
        return {"response": "Not authorized.", "status": "error"}

    user_id = caller.user_id
    session_id = caller.session_id
    try:
        prompt = payload.get("prompt", "") if isinstance(payload, dict) else ""
        # The runtime is reachable directly, not only through the chat API, so
        # apply the API's checks here too: a string of 1 to MAX_PROMPT_LENGTH
        # characters. A list of content blocks would let the caller mark which
        # part the guardrail evaluates.
        if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > MAX_PROMPT_LENGTH:
            return {
                "response": f"Please provide a prompt of 1 to {MAX_PROMPT_LENGTH} characters.",
                "session_id": session_id,
                "status": "error",
            }

        logger.info(f"Processing request - session: {session_id[:8]}..., user: {user_id[:8]}...")

        memory_manager = get_memory_manager()

        # Earlier turns of this session, and long-term memories about the user
        conversation_history = memory_manager.get_conversation_history(
            actor_id=user_id, session_id=session_id, max_results=MAX_HISTORY_MESSAGES // 2
        )
        relevant_memories = memory_manager.retrieve_memories(actor_id=user_id, query=prompt)

        # Context goes in the system prompt and prior messages; the new message
        # holds only what the user typed, which is all the guardrail evaluates
        agent = create_agent(memories=relevant_memories, history=conversation_history)
        response = agent(prompt)

        # Extract response text from Strands agent response
        if hasattr(response, "message") and isinstance(response.message, dict):
            content = response.message.get("content", [])
            if content and isinstance(content, list) and len(content) > 0:
                response_text = content[0].get("text", str(response))
            else:
                response_text = str(response)
        else:
            response_text = str(response)

        # Store the turn, unless the guardrail intervened (blocked or masked
        # something; both report guardrail_intervened): a blocked prompt kept
        # in memory would come back unguarded as history on the next turn, and
        # long-term extraction could turn it into notes for later sessions.
        if getattr(response, "stop_reason", None) == "guardrail_intervened":
            logger.info(f"Guardrail intervened; turn not stored - session: {session_id[:8]}...")
        else:
            memory_manager.store_interaction(
                actor_id=user_id,
                session_id=session_id,
                user_message=prompt,
                assistant_message=response_text,
            )

        logger.info(f"Request completed - session: {session_id[:8]}...")

        return {
            "response": response_text,
            "session_id": session_id,
            "status": "success",
        }

    except Exception:
        # The detail goes to the log only; the caller gets a generic message.
        logger.exception("Error processing request")
        return {
            "response": "Sorry, something went wrong. Please try again.",
            "session_id": session_id,
            "status": "error",
        }


if __name__ == "__main__":
    # Run the AgentCore app
    app.run()
