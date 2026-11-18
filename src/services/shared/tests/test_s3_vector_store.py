"""Unit tests for S3VectorStore index creation in shared utils."""

import os
from unittest.mock import MagicMock, patch

from botocore.exceptions import ClientError

os.environ.setdefault("POWERTOOLS_SERVICE_NAME",      "accelerator-test")
os.environ.setdefault("POWERTOOLS_METRICS_NAMESPACE", "GenAIAccelerator")
os.environ.setdefault("S3_VECTOR_BUCKET_NAME",        "accelerator-vectors-test")


def _store(index_exists: bool, dimension: int = 1024, error_code: str = "NotFoundException"):
    from utils import S3VectorStore
    client = MagicMock()
    if index_exists:
        client.get_index.return_value = {"index": {"dimension": dimension}}
    else:
        # NotFoundException is what S3 Vectors returns for a missing index
        client.get_index.side_effect = ClientError(
            {"Error": {"Code": error_code}}, "GetIndex")
    with patch("utils.get_s3vectors_client", return_value=client):
        store = S3VectorStore()
    return store, client


def test_new_index_takes_dimension_from_embedding():
    store, client = _store(index_exists=False)
    store.index_chunk("hr-policies", "chunk-1", {"embedding": [0.1] * 1024, "text": "x"})

    assert client.create_index.call_args.kwargs["dimension"] == 1024
    client.put_vectors.assert_called_once()


def test_other_get_index_errors_are_raised():
    import pytest
    store, client = _store(index_exists=False, error_code="AccessDeniedException")
    with pytest.raises(ClientError):
        store.index_chunk("hr-policies", "chunk-1", {"embedding": [0.1] * 1024})
    client.create_index.assert_not_called()


def test_an_index_another_lambda_just_created_is_used():
    # Documents uploaded together into a new index are ingested at once
    store, client = _store(index_exists=False)
    client.create_index.side_effect = ClientError({"Error": {"Code": "ConflictException"}}, "CreateIndex")
    store.index_chunk("hr-policies", "chunk-1", {"embedding": [0.1] * 1024, "text": "x"})

    client.put_vectors.assert_called_once()


def test_other_create_index_errors_are_raised():
    import pytest
    store, client = _store(index_exists=False)
    client.create_index.side_effect = ClientError({"Error": {"Code": "ValidationException"}}, "CreateIndex")
    with pytest.raises(ClientError):
        store.index_chunk("hr-policies", "chunk-1", {"embedding": [0.1] * 1024})
    client.put_vectors.assert_not_called()


def test_existing_index_is_not_recreated():
    store, client = _store(index_exists=True)
    store.index_chunk("hr-policies", "chunk-1", {"embedding": [0.1] * 1024})

    client.create_index.assert_not_called()


def test_fallback_delete_queries_with_a_valid_vector_of_the_index_dimension():
    store, client = _store(index_exists=True, dimension=512)
    client.query_vectors.side_effect = [{"vectors": [{"key": "chunk-1"}]}, {"vectors": []}]

    assert store.delete_by_document("hr-policies", "doc-1") == 1
    vector = client.query_vectors.call_args.kwargs["queryVector"]["float32"]
    assert len(vector) == 512
    # S3 Vectors rejects an all-zero query vector for a cosine index
    assert any(vector)
    assert client.query_vectors.call_args.kwargs["filter"] == {"documentId": {"$eq": "doc-1"}}


def test_fallback_delete_repeats_until_no_chunks_are_left():
    store, client = _store(index_exists=True)
    pages = [[f"doc-1-{i}" for i in range(100)], [f"doc-1-{i}" for i in range(100, 130)], []]
    client.query_vectors.side_effect = [{"vectors": [{"key": k} for k in p]} for p in pages]

    assert store.delete_by_document("hr-policies", "doc-1") == 130
    assert client.delete_vectors.call_count == 2


def test_fallback_delete_with_no_index_yet_returns_zero_without_an_error():
    store, client = _store(index_exists=False)
    with patch("utils.logger") as logger:
        assert store.delete_by_document("hr-policies", "doc-1") == 0
    client.query_vectors.assert_not_called()
    logger.exception.assert_not_called()


def test_fallback_delete_raises_other_get_index_errors():
    # A delete that silently did nothing would leave a removed document searchable
    import pytest
    store, client = _store(index_exists=False, error_code="AccessDeniedException")
    with pytest.raises(ClientError):
        store.delete_by_document("hr-policies", "doc-1")


def test_fallback_delete_failure_raises():
    import pytest
    store, client = _store(index_exists=True)
    client.query_vectors.side_effect = ClientError(
        {"Error": {"Code": "ValidationException"}}, "QueryVectors")

    with pytest.raises(ClientError):
        store.delete_by_document("hr-policies", "doc-1")
    client.delete_vectors.assert_not_called()


def test_delete_by_keys_in_batches_of_500():
    store, client = _store(index_exists=True)
    keys = [f"doc-1-{i}" for i in range(501)]

    assert store.delete_by_document("hr-policies", "doc-1", chunk_keys=keys) == 501
    assert [len(c.kwargs["keys"]) for c in client.delete_vectors.call_args_list] == [500, 1]


def test_delete_by_keys_from_an_index_that_is_gone_returns_zero():
    store, client = _store(index_exists=True)
    client.delete_vectors.side_effect = ClientError(
        {"Error": {"Code": "NotFoundException"}}, "DeleteVectors")

    assert store.delete_by_document("hr-policies", "doc-1", chunk_keys=["doc-1-0"]) == 0


def test_query_with_no_index_yet_returns_nothing_without_an_error():
    store, client = _store(index_exists=True)
    client.query_vectors.side_effect = ClientError(
        {"Error": {"Code": "NotFoundException"}}, "QueryVectors")
    with patch("utils.logger") as logger:
        assert store.query("hr-summarizer", [0.1] * 1024, 5) == ([], [])
    logger.exception.assert_not_called()
    logger.info.assert_called_once_with("s3vectors_query_no_index", extra={"index": "hr-summarizer"})


def test_query_logs_other_errors_with_the_index():
    store, client = _store(index_exists=True)
    client.query_vectors.side_effect = ClientError(
        {"Error": {"Code": "AccessDeniedException"}}, "QueryVectors")
    with patch("utils.logger") as logger:
        assert store.query("hr-assistant", [0.1] * 1024, 5) == ([], [])
    logger.exception.assert_called_once_with("s3vectors_query_error", extra={"index": "hr-assistant"})


# ── Tagging vectors with their embedding model ───────────────────────────────

def test_each_vector_is_tagged_with_its_embedding_model(monkeypatch):
    monkeypatch.setenv("EMBEDDING_MODEL_ID", "amazon.titan-embed-text-v2:0")
    store, client = _store(index_exists=True)
    store.index_chunk("hr-policies", "chunk-1", {"embedding": [0.1] * 1024, "text": "x"})
    metadata = client.put_vectors.call_args.kwargs["vectors"][0]["metadata"]
    assert metadata["embeddingModel"] == "amazon.titan-embed-text-v2:0"


def test_a_search_compares_only_with_the_same_models_vectors_or_untagged_ones(monkeypatch):
    monkeypatch.setenv("EMBEDDING_MODEL_ID", "amazon.titan-embed-text-v2:0")
    store, client = _store(index_exists=True)
    client.query_vectors.return_value = {"vectors": []}
    store.query("hr-policies", [0.1] * 1024, 5)
    assert client.query_vectors.call_args.kwargs["filter"] == {"$or": [
        {"embeddingModel": {"$eq": "amazon.titan-embed-text-v2:0"}},
        {"embeddingModel": {"$exists": False}},
    ]}
