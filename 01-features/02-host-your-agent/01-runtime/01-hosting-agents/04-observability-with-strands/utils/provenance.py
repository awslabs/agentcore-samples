"""Source URL provenance helpers for AgentCore Runtime observability samples.

Pure-stdlib utilities so they run identically inside the Runtime container,
in ``invoke.py``, and in offline unit tests with no AWS or LLM dependencies.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from typing import Any

URL_PATTERN = re.compile(r"https?://[^\s<>'\"\)\]]+")
TRAILING_PUNCTUATION = ".,;:!?"


def extract_response_text(message: dict[str, Any] | str) -> str:
    """Join every text content block returned by a Strands agent message.

    Reading only ``message["content"][0]["text"]`` drops URLs and citations that
    arrive in later content blocks (for example, after a tool summary block).
    """
    if message is None:
        return ""
    if isinstance(message, str):
        return message
    if not isinstance(message, dict):
        return str(message)

    content = message.get("content") or []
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


def extract_tool_result_urls(messages: Iterable[Mapping[str, Any]]) -> list[str]:
    """Extract unique HTTP/HTTPS URLs from Strands ``toolResult`` content blocks."""
    seen: set[str] = set()
    urls: list[str] = []

    def _collect(text: str) -> None:
        for url in extract_urls(text):
            if url not in seen:
                seen.add(url)
                urls.append(url)

    for message in messages or ():
        if not isinstance(message, Mapping):
            continue
        content = message.get("content")
        if not isinstance(content, list):
            continue
        for block in content:
            if not isinstance(block, Mapping) or "toolResult" not in block:
                continue
            tool_result = block["toolResult"]
            if not isinstance(tool_result, Mapping):
                continue
            for item in tool_result.get("content") or ():
                if not isinstance(item, Mapping):
                    continue
                if isinstance(item.get("text"), str):
                    _collect(item["text"])
                if "json" in item:
                    _collect(json.dumps(item["json"]))
    return urls


def _record_matches_correlation_id(record: str, correlation_id: str) -> bool:
    """Match ``correlation_id`` exactly for JSON log records, falling back to substring match."""
    try:
        parsed = json.loads(record)
    except json.JSONDecodeError:
        return correlation_id in record
    if isinstance(parsed, dict) and "correlation_id" in parsed:
        return parsed.get("correlation_id") == correlation_id
    return correlation_id in record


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
            if correlation_id and not _record_matches_correlation_id(record, correlation_id):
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
