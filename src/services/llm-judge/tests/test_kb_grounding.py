"""Unit tests for choosing the judge's grounding: one test per row of the decision
table in docs/configuration.md (Judge grounding source)."""

import os
from unittest.mock import MagicMock

import pytest

os.environ.setdefault("JUDGE_MODEL_ID",               "eu.anthropic.claude-haiku-4-5-20251001-v1:0")
os.environ.setdefault("POWERTOOLS_SERVICE_NAME",      "accelerator-test")
os.environ.setdefault("POWERTOOLS_METRICS_NAMESPACE", "GenAIAccelerator")

PIPELINE_CHUNKS = [{"source": "documents/hr/leave.txt", "text": "from retrieval"}]
KB_RESULT = {"retrievalResults": [{"content": {"text": "from the Knowledge Base"},
                                   "location": {"s3Location": {"uri": "s3://b/documents/hr/leave.txt"}},
                                   "score": 0.8}]}


def _event(backend: str | None = "bedrock-kb") -> dict:
    return {"query": "How much leave?", "contextChunks": PIPELINE_CHUNKS,
            "knowledgeIndexName": "hr-index", "vectorStoreBackend": backend}


@pytest.fixture
def judge(monkeypatch):
    """The handler module with Knowledge Base grounding on against the shared KB."""
    import handler
    monkeypatch.setenv("VECTOR_STORE_BACKEND", "s3vectors")
    monkeypatch.setattr(handler, "JUDGE_GROUNDING_SOURCE", "bedrock-kb")
    monkeypatch.setattr(handler, "JUDGE_KB_ID", "KB123")
    monkeypatch.setattr(handler, "BEDROCK_KB_ID", "KB123")
    client = MagicMock()
    client.retrieve.return_value = KB_RESULT
    monkeypatch.setattr(handler, "_get_bedrock_agent_runtime", lambda: client)
    return handler, client


def _filter(client: MagicMock) -> dict | None:
    return client.retrieve.call_args.kwargs["retrievalConfiguration"]["vectorSearchConfiguration"].get("filter")


def test_grounding_off_uses_pipeline_chunks(judge, monkeypatch):
    handler, client = judge
    monkeypatch.setattr(handler, "JUDGE_GROUNDING_SOURCE", "retrieved-chunks")

    assert handler.grounding_chunks(_event()) == (PIPELINE_CHUNKS, False)
    client.retrieve.assert_not_called()


def test_separate_knowledge_base_is_searched_unfiltered(judge, monkeypatch):
    handler, client = judge
    monkeypatch.setattr(handler, "JUDGE_KB_ID", "AUTHORITATIVE")

    chunks, from_kb = handler.grounding_chunks(_event(backend="s3vectors"))

    assert from_kb and chunks[0]["text"] == "from the Knowledge Base"
    assert client.retrieve.call_args.kwargs["knowledgeBaseId"] == "AUTHORITATIVE"
    assert _filter(client) is None


def test_shared_knowledge_base_is_filtered_to_the_use_case(judge):
    handler, client = judge

    chunks, from_kb = handler.grounding_chunks(_event())

    assert from_kb and chunks[0]["text"] == "from the Knowledge Base"
    assert _filter(client) == {"equals": {"key": "indexName", "value": "hr-index"}}


def test_shared_knowledge_base_follows_the_deployment_default_backend(judge, monkeypatch):
    # No vectorStoreBackend on the use case: a bedrock-kb deployment's default applies
    handler, client = judge
    monkeypatch.setenv("VECTOR_STORE_BACKEND", "bedrock-kb")

    _, from_kb = handler.grounding_chunks(_event(backend=None))

    assert from_kb
    assert _filter(client) == {"equals": {"key": "indexName", "value": "hr-index"}}


def test_use_case_not_on_the_knowledge_base_falls_back(judge):
    handler, client = judge

    assert handler.grounding_chunks(_event(backend="s3vectors")) == (PIPELINE_CHUNKS, False)
    client.retrieve.assert_not_called()


def test_nothing_found_for_the_use_case_falls_back(judge):
    handler, client = judge
    client.retrieve.return_value = {"retrievalResults": []}

    assert handler.grounding_chunks(_event()) == (PIPELINE_CHUNKS, False)


def test_retrieve_error_falls_back(judge):
    handler, client = judge
    client.retrieve.side_effect = Exception("ThrottlingException")

    assert handler.grounding_chunks(_event()) == (PIPELINE_CHUNKS, False)


def test_handler_judges_against_the_chosen_chunks(judge, monkeypatch):
    handler, _ = judge
    seen = {}
    monkeypatch.setattr(handler, "judge_response",
                        lambda **kw: seen.update(kw) or {"score": 5})

    handler.handler({**_event(), "answer": "25 days", "judgeGroundingMode": "coherence"}, MagicMock())

    assert seen["context_chunks"][0]["text"] == "from the Knowledge Base"
    assert seen["grounding_mode"] == "grounded"
