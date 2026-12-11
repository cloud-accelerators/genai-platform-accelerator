"""Unit tests for inbound-rag — all three vector store backends."""

import os
from unittest.mock import MagicMock

os.environ.update({
    "VECTOR_STORE_BACKEND":     "s3vectors",
    "BEDROCK_KB_ID":            "",
    "RAG_TOP_K":                "5",
    "EMBEDDING_MODEL_ID":       "amazon.titan-embed-text-v2:0",
    "POWERTOOLS_SERVICE_NAME":  "accelerator-test",
    "POWERTOOLS_METRICS_NAMESPACE": "GenAIAccelerator",
})


def _ctx():
    ctx = MagicMock()
    ctx.function_name = "accelerator-inbound-rag"
    ctx.aws_request_id = "test-request-id"
    ctx.invoked_function_arn = "arn:aws:lambda:eu-west-1:123456789012:function:test"
    return ctx


_MOCK_CHUNKS = [
    {"text": "26 weeks paid parental leave.", "source": "s3://bucket/policy.pdf", "score": 0.95},
]
_MOCK_SOURCES = ["s3://bucket/policy.pdf"]


# ── Empty query ───────────────────────────────────────────────────────────────

def test_empty_query_returns_empty_results():
    import handler
    result = handler.handler({"query": ""}, _ctx())
    assert result == {"chunks": [], "sources": []}


def test_missing_query_returns_empty_results():
    import handler
    result = handler.handler({}, _ctx())
    assert result == {"chunks": [], "sources": []}


def test_a_request_without_an_index_finds_nothing(monkeypatch):
    import handler
    store = MagicMock()
    monkeypatch.setattr("handler.get_vector_store", lambda backend=None: store)
    result = handler.handler({"query": "parental leave"}, _ctx())
    assert result == {"chunks": [], "sources": [], "error": "indexName is required"}
    store.query.assert_not_called()


# ── s3vectors backend ─────────────────────────────────────────────────────────

def test_s3vectors_backend_returns_chunks(monkeypatch):
    import handler
    mock_store = MagicMock()
    mock_store.query.return_value = (_MOCK_CHUNKS, _MOCK_SOURCES)
    monkeypatch.setattr("handler.get_embedding", lambda q: [0.1] * 256)
    monkeypatch.setattr("handler.get_vector_store", lambda backend=None: mock_store)
    monkeypatch.setenv("VECTOR_STORE_BACKEND", "s3vectors")

    result = handler.handler({"query": "parental leave", "indexName": "hr-assistant"}, _ctx())
    assert result["chunks"] == _MOCK_CHUNKS
    assert result["sources"] == _MOCK_SOURCES
    mock_store.query.assert_called_once_with("hr-assistant", [0.1] * 256, 5)


def test_opensearch_backend_returns_chunks(monkeypatch):
    import handler
    mock_store = MagicMock()
    mock_store.query.return_value = (_MOCK_CHUNKS, _MOCK_SOURCES)
    monkeypatch.setattr("handler.get_embedding", lambda q: [0.2] * 256)
    monkeypatch.setattr("handler.get_vector_store", lambda backend=None: mock_store)
    monkeypatch.setenv("VECTOR_STORE_BACKEND", "opensearch")

    result = handler.handler({"query": "parental leave", "topK": 3, "indexName": "hr-assistant"}, _ctx())
    assert len(result["chunks"]) == len(_MOCK_CHUNKS)
    mock_store.query.assert_called_once_with("hr-assistant", [0.2] * 256, 3)


def test_custom_index_name_is_passed_through(monkeypatch):
    import handler
    mock_store = MagicMock()
    mock_store.query.return_value = ([], [])
    monkeypatch.setattr("handler.get_embedding", lambda q: [0.0] * 256)
    monkeypatch.setattr("handler.get_vector_store", lambda backend=None: mock_store)

    handler.handler({"query": "q", "indexName": "my-custom-index"}, _ctx())
    mock_store.query.assert_called_once_with("my-custom-index", [0.0] * 256, 5)


# ── bedrock-kb backend ────────────────────────────────────────────────────────

def test_bedrock_kb_backend_calls_retrieve_api(monkeypatch):
    import handler
    monkeypatch.setenv("VECTOR_STORE_BACKEND", "bedrock-kb")
    monkeypatch.setenv("BEDROCK_KB_ID", "kb-abc123")
    monkeypatch.setattr(handler, "BEDROCK_KB_ID", "kb-abc123")  # module constant set at import time

    mock_client = MagicMock()
    mock_client.retrieve.return_value = {
        "retrievalResults": [
            {
                "content":  {"text": "26 weeks paid leave."},
                "location": {"s3Location": {"uri": "s3://bucket/documents/hr/policy.pdf"}},
                "score":    0.9,
            }
        ]
    }
    monkeypatch.setattr("handler._get_bedrock_agent_runtime", lambda: mock_client)

    result = handler.handler({"query": "parental leave", "indexName": "hr-index"}, _ctx())
    assert len(result["chunks"]) == 1
    assert result["chunks"][0]["text"] == "26 weeks paid leave."
    # Named by its key, as the other backends name a document, without the bucket
    assert result["sources"] == ["documents/hr/policy.pdf"]
    # One KB serves every use case; the indexName metadata keeps them apart
    search = mock_client.retrieve.call_args.kwargs["retrievalConfiguration"]["vectorSearchConfiguration"]
    assert search["filter"] == {"equals": {"key": "indexName", "value": "hr-index"}}


def test_event_backend_overrides_the_deployment_default(monkeypatch):
    # simple-rag sends the use case's vectorStoreBackend; the deployment is s3vectors
    import handler
    monkeypatch.setenv("VECTOR_STORE_BACKEND", "s3vectors")
    monkeypatch.setattr(handler, "BEDROCK_KB_ID", "kb-abc123")
    mock_client = MagicMock()
    mock_client.retrieve.return_value = {"retrievalResults": []}
    monkeypatch.setattr("handler._get_bedrock_agent_runtime", lambda: mock_client)
    store = MagicMock()
    monkeypatch.setattr("handler.get_vector_store", store)

    handler.handler({"query": "q", "indexName": "hr-index", "vectorStoreBackend": "bedrock-kb"}, _ctx())

    mock_client.retrieve.assert_called_once()
    store.assert_not_called()


def test_bedrock_kb_backend_raises_without_kb_id(monkeypatch):
    import handler
    monkeypatch.setenv("VECTOR_STORE_BACKEND", "bedrock-kb")
    monkeypatch.setenv("BEDROCK_KB_ID", "")

    result = handler.handler({"query": "parental leave"}, _ctx())
    assert result["chunks"] == []
    assert "error" in result


# ── Error handling ────────────────────────────────────────────────────────────

def test_retrieval_error_returns_empty_with_error_flag(monkeypatch):
    import handler
    monkeypatch.setenv("VECTOR_STORE_BACKEND", "s3vectors")
    monkeypatch.setattr("handler.get_embedding", MagicMock(side_effect=RuntimeError("embed failed")))
    monkeypatch.setattr("handler.get_vector_store", MagicMock())

    result = handler.handler({"query": "parental leave"}, _ctx())
    assert result["chunks"] == []
    assert result["sources"] == []
    assert "error" in result


def test_a_reviewed_answer_from_the_knowledge_base_is_named_as_one(monkeypatch):
    import handler
    monkeypatch.setattr(handler, "BEDROCK_KB_ID", "KB123")
    mock_client = MagicMock()
    mock_client.retrieve.return_value = {"retrievalResults": [
        {"content": {"text": "Q: Do they make good pets?\nA: Yes, with training."}, "score": 0.9,
         "location": {"s3Location": {"uri": "s3://k/documents/dogs/corrections/correction-rev-1.txt"}}},
        {"content": {"text": "Breed standard"}, "score": 0.8,
         "location": {"s3Location": {"uri": "s3://k/documents/dogs/standard.pdf"}}},
    ]}
    monkeypatch.setattr(handler, "_get_bedrock_agent_runtime", lambda: mock_client)
    result = handler.handler({"query": "pets?", "indexName": "dogs", "vectorStoreBackend": "bedrock-kb"}, MagicMock())
    assert [c["source"] for c in result["chunks"]] == ["Reviewed answer", "documents/dogs/standard.pdf"]
