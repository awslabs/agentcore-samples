"""
Knowledge Base RAG Agent - Memory Manager

This module provides memory management using AgentCore Memory service.
Based on: https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/memory-getting-started.html
"""

import logging
import os
from datetime import UTC, datetime, timezone

import boto3
from botocore.exceptions import BotoCoreError, ClientError

logger = logging.getLogger(__name__)


class MemoryManager:
    """
    Manages conversation memory using AgentCore Memory service.

    Supports short-term memory (conversation events) which AgentCore
    automatically processes into long-term memories based on configured
    extraction strategies (semantic, user preference, summarization).
    """

    def __init__(self, memory_id: str | None = None, region: str | None = None):
        """
        Initialize the memory manager.

        Args:
            memory_id: The AgentCore Memory ID
            region: AWS region
        """
        self.memory_id = memory_id or os.environ.get("MEMORY_ID")
        self.region = region
        self._client = None

        if self.memory_id:
            logger.info(f"Memory enabled with ID: {self.memory_id[:30]}...")
        else:
            logger.info("No memory ID provided - memory features disabled")

    @property
    def client(self):
        """Lazy initialization of the AgentCore data plane client."""
        if self._client is None:
            # Use bedrock-agentcore for data plane operations (create_event, etc.)
            self._client = boto3.client("bedrock-agentcore", region_name=self.region)
        return self._client

    def store_interaction(self, actor_id: str, session_id: str, user_message: str, assistant_message: str) -> bool:
        """
        Store a conversation interaction in memory.

        Args:
            actor_id: The user/actor identifier
            session_id: The session identifier
            user_message: The user's message
            assistant_message: The assistant's response

        Returns:
            True if successful, False otherwise
        """
        if not self.memory_id:
            return False

        try:
            timestamp = datetime.now(UTC)

            # Create event with both conversation turns
            # Based on: https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/aws-sdk-memory.html
            self.client.create_event(
                memoryId=self.memory_id,
                actorId=actor_id,
                sessionId=session_id,
                eventTimestamp=timestamp,
                payload=[
                    {
                        "conversational": {
                            "content": {"text": user_message},
                            "role": "USER",
                        }
                    },
                    {
                        "conversational": {
                            "content": {"text": assistant_message},
                            "role": "ASSISTANT",
                        }
                    },
                ],
            )

            logger.debug(f"Stored interaction for session {session_id}")
            return True

        except ClientError as e:
            logger.error(f"Error storing interaction: {e}")
            return False
        except BotoCoreError as e:
            logger.error(f"Unexpected error storing interaction: {e}")
            return False

    def get_conversation_history(self, actor_id: str, session_id: str, max_results: int = 10) -> list[dict]:
        """
        Return this session's recent turns from short-term memory, oldest first.

        Each stored event holds one user turn and one assistant turn
        (store_interaction). ListEvents is scoped to the actor and session in
        the request path, and both come from the verified caller (identity.py),
        so one user can never read another's events.

        Returns:
            A list of {"role": "user"|"assistant", "content": str}; empty when
            memory is off or the call fails.
        """
        if not self.memory_id:
            return []
        try:
            response = self.client.list_events(
                memoryId=self.memory_id,
                actorId=actor_id,
                sessionId=session_id,
                includePayloads=True,
                maxResults=max_results,
            )
        except (ClientError, BotoCoreError) as e:
            logger.error(f"Error listing events: {e}")
            return []

        events = sorted(response.get("events", []), key=lambda e: e.get("eventTimestamp") or 0)
        turns = []
        for event in events:
            for item in event.get("payload", []):
                conversational = item.get("conversational") or {}
                text = (conversational.get("content") or {}).get("text")
                role = (conversational.get("role") or "").lower()
                if text and role in ("user", "assistant"):
                    turns.append({"role": role, "content": text})
        return turns

    def retrieve_memories(self, actor_id: str, query: str, max_results: int = 5) -> list[str]:
        """
        Return long-term memories about this actor that are relevant to the query.

        The memory's strategies write to namespaces that start with the actor
        (see actor_namespaces and agentcore-memory-stack.ts), so the search is
        limited to the caller's own records. AgentCore extracts long-term
        records from stored events in the background, a minute or more after a
        turn, so a brand-new fact is not retrievable straight away.
        """
        if not self.memory_id or not query:
            return []
        # Search each namespace, then take records from them in turn, so a query
        # that matches many facts doesn't crowd out every preference
        per_namespace: list[list[str]] = []
        for namespace in actor_namespaces(actor_id):
            found: list[str] = []
            per_namespace.append(found)
            try:
                response = self.client.retrieve_memory_records(
                    memoryId=self.memory_id,
                    namespace=namespace,
                    searchCriteria={"searchQuery": query[:1000], "topK": max_results},
                    maxResults=max_results,
                )
            except (ClientError, BotoCoreError) as e:
                logger.error(f"Error retrieving memory records: {e}")
                continue
            for record in response.get("memoryRecordSummaries", []):
                text = (record.get("content") or {}).get("text")
                if text:
                    found.append(text)
        memories: list[str] = []
        for rank in range(max(map(len, per_namespace), default=0)):
            for found in per_namespace:
                if rank < len(found) and found[rank] not in memories:
                    memories.append(found[rank])
        return memories[:max_results]


# Long-term memory namespaces. They must match the strategies' namespaces in
# infrastructure/lib/stacks/agentcore-memory-stack.ts, with {actorId} filled in.
# Each starts with the actor, so a search names one user's records only.
LONG_TERM_NAMESPACES = ("/actors/{actorId}/facts", "/actors/{actorId}/preferences")


def actor_namespaces(actor_id: str) -> list[str]:
    """The long-term memory namespaces holding one actor's records."""
    if not actor_id or "/" in actor_id:
        raise ValueError("actor id must be non-empty and contain no '/'")
    return [ns.replace("{actorId}", actor_id) for ns in LONG_TERM_NAMESPACES]
