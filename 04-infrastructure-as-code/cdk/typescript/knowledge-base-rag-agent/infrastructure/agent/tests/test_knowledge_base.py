"""What the knowledge base search tool passes to the model (src/tools/knowledge_base.py)."""

from unittest import mock

import pytest
from src.tools import knowledge_base as kb


def passage(text, uri="s3://bucket/doc.md", score=0.5):
    return {"content": {"text": text}, "location": {"type": "S3", "s3Location": {"uri": uri}}, "score": score}


@pytest.fixture
def search(monkeypatch):
    monkeypatch.setenv("KNOWLEDGE_BASE_ID", "KB12345678")
    client = mock.Mock()
    monkeypatch.setattr(kb, "get_bedrock_agent_client", lambda: client)

    def run(results):
        client.retrieve.return_value = {"retrievalResults": results}
        return kb.search_knowledge_base("question")

    return run


def test_a_whole_document_passage_reaches_the_model(search):
    # A managed knowledge base can return a ~5,000-character document as one
    # passage; the answer may be anywhere in it
    text = "intro " * 600 + "ANSWER-MARKER"
    assert len(text) > 3000
    out = search([passage(text)])
    assert "ANSWER-MARKER" in out
    assert "s3://bucket/doc.md" in out


def test_one_search_adds_a_bounded_amount_of_text(search):
    out = search([passage("x" * 50000, uri=f"s3://b/{i}.md") for i in range(5)])
    assert "s3://b/0.md" in out
    assert len(out) <= kb.MAX_TOTAL_CHARS + 1000
