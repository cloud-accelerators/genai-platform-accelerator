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


def test_existing_index_is_not_recreated():
    store, client = _store(index_exists=True)
    store.index_chunk("hr-policies", "chunk-1", {"embedding": [0.1] * 1024})

    client.create_index.assert_not_called()


def test_fallback_delete_queries_with_index_dimension():
    store, client = _store(index_exists=True, dimension=512)
    client.query_vectors.return_value = {"vectors": [{"key": "chunk-1"}]}

    assert store.delete_by_document("hr-policies", "doc-1") == 1
    assert len(client.query_vectors.call_args.kwargs["queryVector"]["float32"]) == 512
