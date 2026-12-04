"""Unit tests for choosing a use case's knowledge index and creating OpenSearch indexes."""

import io
import os
from unittest.mock import MagicMock
from urllib.error import HTTPError

import pytest

os.environ.setdefault("POWERTOOLS_SERVICE_NAME",      "accelerator-test")
os.environ.setdefault("POWERTOOLS_METRICS_NAMESPACE", "GenAIAccelerator")


# ── knowledge_index ───────────────────────────────────────────────────────────

def test_named_index_wins():
    from utils import knowledge_index
    assert knowledge_index({"useCaseId": "hr-staging", "knowledgeIndexName": "hr"}) == "hr"


def test_defaults_to_the_use_case_id():
    from utils import knowledge_index
    assert knowledge_index({"useCaseId": "hr-assistant"}) == "hr-assistant"


def test_use_case_id_argument_covers_an_unregistered_use_case():
    from utils import knowledge_index
    assert knowledge_index({}, "hr-assistant") == "hr-assistant"
    assert knowledge_index(None, "hr-assistant") == "hr-assistant"


def test_default_is_an_index_like_any_other():
    from utils import knowledge_index
    assert knowledge_index({"useCaseId": "default"}) == "default"


@pytest.mark.parametrize(("use_case", "use_case_id"), [(None, None), ({}, ""), ({"knowledgeIndexName": ""}, None)])
def test_no_use_case_has_no_index(use_case, use_case_id):
    from utils import knowledge_index
    with pytest.raises(ValueError, match="needs a use case"):
        knowledge_index(use_case, use_case_id)


# ── OpenSearchVectorStore index creation ──────────────────────────────────────

def _http_error(code: int, body: bytes) -> HTTPError:
    return HTTPError("https://x", code, "error", {}, io.BytesIO(body))


@pytest.fixture
def store(monkeypatch):
    from utils import OpenSearchVectorStore
    s = OpenSearchVectorStore()
    request = MagicMock(return_value={})
    monkeypatch.setattr(s, "_request", request)
    return s, request


def test_first_write_creates_the_index_with_a_knn_mapping(store):
    s, request = store

    s.index_chunk("hr-assistant", "doc-0", {"text": "t", "embedding": [0.1] * 1024})

    method, path, body = request.call_args_list[0].args
    assert (method, path) == ("PUT", "/hr-assistant")
    assert body["mappings"]["properties"]["embedding"]["type"] == "knn_vector"
    assert body["mappings"]["properties"]["embedding"]["dimension"] == 1024
    # Deletes use a term query on documentId, which needs a keyword field
    assert body["mappings"]["properties"]["documentId"]["type"] == "keyword"
    assert request.call_args_list[1].args[:2] == ("PUT", "/hr-assistant/_doc/doc-0")


def test_index_is_checked_once_per_container(store):
    s, request = store

    s.index_chunk("hr-assistant", "doc-0", {"embedding": [0.1] * 4})
    s.index_chunk("hr-assistant", "doc-1", {"embedding": [0.1] * 4})

    paths = [c.args[1] for c in request.call_args_list]
    assert paths == ["/hr-assistant", "/hr-assistant/_doc/doc-0", "/hr-assistant/_doc/doc-1"]


def test_existing_index_is_fine(store):
    s, request = store
    request.side_effect = [_http_error(400, b'{"error":{"type":"resource_already_exists_exception"}}'), {}, {}]

    s.index_chunk("hr-assistant", "doc-0", {"embedding": [0.1] * 4})

    # An index created before chunks were tagged gets the tag's keyword mapping
    assert request.call_args_list[1].args[1:] == (
        "/hr-assistant/_mapping", {"properties": {"embeddingModel": {"type": "keyword"}}})
    assert request.call_args_list[2].args[1] == "/hr-assistant/_doc/doc-0"


def test_other_create_errors_propagate(store):
    s, request = store
    request.side_effect = _http_error(403, b'{"message":"denied"}')

    with pytest.raises(HTTPError):
        s.index_chunk("hr-assistant", "doc-0", {"embedding": [0.1] * 4})


# ── OpenSearchVectorStore deletes ─────────────────────────────────────────────

def test_delete_by_document_returns_the_count_deleted(store):
    s, request = store
    request.return_value = {"deleted": 4}

    assert s.delete_by_document("hr-assistant", "doc") == 4
    assert request.call_args.args == ("POST", "/hr-assistant/_delete_by_query",
                                       {"query": {"term": {"documentId": "doc"}}})


def test_delete_from_a_missing_index_returns_zero(store):
    s, request = store
    request.side_effect = _http_error(404, b'{"error":{"type":"index_not_found_exception"}}')

    assert s.delete_by_document("hr-assistant", "doc") == 0


def test_other_delete_errors_propagate(store):
    # A delete that silently did nothing would leave a removed document searchable
    s, request = store
    request.side_effect = _http_error(403, b'{"message":"denied"}')

    with pytest.raises(HTTPError):
        s.delete_by_document("hr-assistant", "doc")


# ── Tagging chunks with their embedding model ────────────────────────────────

def test_each_chunk_is_tagged_with_its_embedding_model(store, monkeypatch):
    monkeypatch.setenv("EMBEDDING_MODEL_ID", "amazon.titan-embed-text-v2:0")
    s, request = store
    s.index_chunk("hr-assistant", "doc-0", {"embedding": [0.1] * 4, "text": "x"})
    assert request.call_args.args[2]["embeddingModel"] == "amazon.titan-embed-text-v2:0"


def test_a_search_compares_only_with_the_same_models_chunks_or_untagged_ones(store, monkeypatch):
    monkeypatch.setenv("EMBEDDING_MODEL_ID", "amazon.titan-embed-text-v2:0")
    s, request = store
    request.return_value = {"hits": {"hits": []}}
    s.query("hr-assistant", [0.1] * 4, 5)
    knn = request.call_args.args[2]["query"]["knn"]["embedding"]
    assert knn["filter"] == {"bool": {"should": [
        {"term": {"embeddingModel": "amazon.titan-embed-text-v2:0"}},
        {"bool": {"must_not": {"exists": {"field": "embeddingModel"}}}},
    ]}}


def test_a_request_without_aws_credentials_says_so(monkeypatch):
    import utils
    session = MagicMock()
    session.get_credentials.return_value = None
    monkeypatch.setattr(utils.boto3, "Session", lambda: session)
    with pytest.raises(RuntimeError, match="No AWS credentials"):
        utils.OpenSearchVectorStore()._request("GET", "/hr-assistant")
