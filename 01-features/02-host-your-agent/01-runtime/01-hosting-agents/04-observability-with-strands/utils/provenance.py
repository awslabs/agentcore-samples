"""Source URL provenance helpers for AgentCore Runtime observability samples.

Pure-stdlib utilities so they run identically inside the Runtime container,
in ``invoke.py``, and in offline unit tests with no AWS or LLM dependencies.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

URL_PATTERN = re.compile(r"https?://[^\s<>'\"\)\]]+")
TRAILING_PUNCTUATION = ".,;:!?"


def extract_response_text(message: dict[str, Any] | str) -> str:
    """Join every text content block returned by a Strands agent message.

    Reading only ``message["content"][0]["text"]`` drops URLs and citations that
    arrive in later content blocks (for example, after a tool summary block).
    """
    if isinstance(message, str):
        return message
    if not isinstance(message, dict):
        return str(message)

    content = message.get("content", [])
    if isinstance(content, str):
        return content

    parts: list[str] = []
    for block in content:
        if isinstance(block, dict):
            text = block.get("text")
            if isinstance(text, str) and text.strip():
                parts.append(text)
        elif isinstance(block, str) and block.strip():
            parts.append(block)
    return "\n\n".join(parts)


def extract_urls(text: str) -> list[str]:
    """Return unique HTTP/HTTPS URLs from ``text`` in first-seen order."""
    seen: set[str] = set()
    urls: list[str] = []
    for match in URL_PATTERN.findall(text or ""):
        cleaned = match.rstrip(TRAILING_PUNCTUATION)
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            urls.append(cleaned)
    return urls


def verify_source_urls(
    retrieved_urls: Iterable[str],
    response_text: str,
    log_records: Iterable[str] | None = None,
    correlation_id: str = "",
) -> dict[str, Any]:
    """Check whether retrieved source URLs survive unchanged into the response and logs."""
    unique_retrieved = extract_urls(" ".join(str(u) for u in retrieved_urls if u))
    response_urls = set(extract_urls(response_text))
    matched_in_response = [url for url in unique_retrieved if url in response_urls]

    matched_in_logs: list[str] | None = None
    if log_records is not None:
        log_urls: set[str] = set()
        for record in log_records:
            if correlation_id and correlation_id not in record:
                continue
            log_urls.update(extract_urls(record))
        matched_in_logs = [url for url in unique_retrieved if url in log_urls]

    passed = bool(matched_in_response) and (matched_in_logs is None or bool(matched_in_logs))
    return {
        "correlation_id": correlation_id,
        "retrieved_urls": unique_retrieved,
        "matched_in_response": matched_in_response,
        "matched_in_logs": matched_in_logs,
        "passed": passed,
    }
