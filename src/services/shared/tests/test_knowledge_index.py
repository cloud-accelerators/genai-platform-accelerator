"""Unit tests for choosing a use case's knowledge index and creating OpenSearch indexes."""

import io
import json
import os
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError

import pytest

os.environ.setdefault("POWERTOOLS_SERVICE_NAME",      "accelerator-test")
os.environ.setdefault("POWERTOOLS_METRICS_NAMESPACE", "GenAIAccelerator")
os.environ.setdefault("EMBEDDING_MODEL_ID",           "amazon.titan-embed-text-v2:0")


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


_MISSING = _http_error(404, b"")


def test_first_write_creates_the_index_with_a_knn_mapping(store):
    s, request = store
    request.side_effect = [_MISSING, {}, {}]

    s.index_chunk("hr-assistant", "doc-0", {"text": "t", "embedding": [0.1] * 1024})

    assert request.call_args_list[0].args[:2] == ("HEAD", "/hr-assistant")
    method, path, body = request.call_args_list[1].args
    assert (method, path) == ("PUT", "/hr-assistant")
    assert body["mappings"]["properties"]["embedding"]["type"] == "knn_vector"
    assert body["mappings"]["properties"]["embedding"]["dimension"] == 1024
    # Deletes use a term query on documentId, which needs a keyword field
    assert body["mappings"]["properties"]["documentId"]["type"] == "keyword"
    # A VECTORSEARCH collection chooses document IDs: the chunk's is kept as a field
    method, path, body = request.call_args_list[2].args
    assert (method, path) == ("POST", "/hr-assistant/_doc")
    assert body["chunkId"] == "doc-0"


def test_existing_index_is_written_to_without_creating_it(store):
    s, request = store

    s.index_chunk("hr-assistant", "doc-0", {"embedding": [0.1] * 4})

    assert [c.args[:2] for c in request.call_args_list] == [("HEAD", "/hr-assistant"), ("POST", "/hr-assistant/_doc")]


def test_an_index_deleted_since_the_last_write_is_created_again(store):
    # A rebuild or move in another Lambda deletes it; posting to a missing index
    # would create one without the kNN mapping
    s, request = store
    request.side_effect = [{}, {}, _MISSING, {}, {}]

    s.index_chunk("hr-assistant", "doc-0", {"embedding": [0.1] * 4})
    s.index_chunk("hr-assistant", "doc-1", {"embedding": [0.1] * 4})

    assert [c.args[:2] for c in request.call_args_list] == [
        ("HEAD", "/hr-assistant"), ("POST", "/hr-assistant/_doc"),
        ("HEAD", "/hr-assistant"), ("PUT", "/hr-assistant"), ("POST", "/hr-assistant/_doc")]


def test_an_index_another_writer_just_created_is_fine(store):
    s, request = store
    request.side_effect = [_MISSING, _http_error(400, b'{"error":{"type":"resource_already_exists_exception"}}'), {}]

    s.index_chunk("hr-assistant", "doc-0", {"embedding": [0.1] * 4})

    assert request.call_args_list[2].args[:2] == ("POST", "/hr-assistant/_doc")


_DENIED = _http_error(403, b'{"message":"denied"}')


@pytest.mark.parametrize("replies", [[_DENIED], [_MISSING, _DENIED]], ids=["check", "create"])
def test_other_check_and_create_errors_propagate(store, replies):
    s, request = store
    request.side_effect = replies

    with pytest.raises(HTTPError):
        s.index_chunk("hr-assistant", "doc-0", {"embedding": [0.1] * 4})


# ── OpenSearchVectorStore deletes ─────────────────────────────────────────────

def _hits(*ids):
    return {"hits": {"hits": [{"_id": i} for i in ids]}}


def _bulk(*statuses):
    return {"items": [{"delete": {"status": st}} for st in statuses]}


def test_delete_by_document_finds_the_chunks_then_deletes_them_in_bulk(store):
    # OpenSearch Serverless has no _delete_by_query
    s, request = store
    request.side_effect = [_hits("a", "b", "c"), _bulk(200, 200, 404)]

    assert s.delete_by_document("hr-assistant", "doc") == 2

    search = request.call_args_list[0]
    assert search.args[:2] == ("POST", "/hr-assistant/_search")
    assert search.args[2]["query"] == {"term": {"documentId": "doc"}}
    bulk = request.call_args_list[1]
    assert bulk.args[:2] == ("POST", "/hr-assistant/_bulk")
    lines = bulk.kwargs["ndjson"].decode().splitlines()
    assert [json.loads(line) for line in lines] == [{"delete": {"_id": i}} for i in "abc"]


def test_delete_sends_large_documents_in_batches(store, monkeypatch):
    import utils
    monkeypatch.setattr(utils, "OPENSEARCH_BULK_SIZE", 2)
    s, request = store
    request.side_effect = [_hits("a", "b", "c"), _bulk(200, 200), _bulk(200)]

    assert s.delete_by_document("hr-assistant", "doc") == 3
    assert len(request.call_args_list) == 3


def test_a_document_with_no_chunks_sends_no_bulk_request(store):
    s, request = store
    request.return_value = _hits()

    assert s.delete_by_document("hr-assistant", "doc") == 0
    assert len(request.call_args_list) == 1


def test_a_chunk_that_wasnt_deleted_raises(store):
    # A delete that silently did nothing would leave a removed document searchable
    s, request = store
    request.side_effect = [_hits("a"), _bulk(429)]

    with pytest.raises(RuntimeError, match="didn't delete"):
        s.delete_by_document("hr-assistant", "doc")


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


# ── Signing ───────────────────────────────────────────────────────────────────

@pytest.fixture
def sent(monkeypatch):
    """The store's requests, signed with fake credentials and caught before they leave."""
    import utils
    from botocore.credentials import Credentials
    session = MagicMock()
    session.get_credentials.return_value = Credentials("AKIDEXAMPLE", "secret", "token")
    monkeypatch.setattr(utils.boto3, "Session", lambda: session)
    requests = []

    class _Response(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def urlopen(req, timeout):
        requests.append(req)
        return _Response(b"{}")

    monkeypatch.setattr(utils, "urlopen", urlopen)
    monkeypatch.setenv("OPENSEARCH_ENDPOINT", "https://abc123.eu-west-1.aoss.amazonaws.com")
    return requests


@pytest.mark.parametrize(("body", "ndjson", "payload", "content_type"), [
    ({"a": 1}, None, b'{"a": 1}', "application/json"),
    (None, None, b"", "application/json"),
    (None, b'{"delete":{}}\n', b'{"delete":{}}\n', "application/x-ndjson"),
])
def test_each_request_carries_its_payload_hash(sent, body, ndjson, payload, content_type):
    # OpenSearch Serverless refuses a signed request without x-amz-content-sha256
    import hashlib

    import utils
    utils.OpenSearchVectorStore()._request("POST", "/hr-assistant/_bulk", body, ndjson=ndjson)

    req = sent[0]
    assert req.get_header("X-amz-content-sha256") == hashlib.sha256(payload).hexdigest()
    assert req.get_header("Content-type") == content_type
    assert req.data == payload
    assert "x-amz-content-sha256" in req.get_header("Authorization")


def test_the_endpoint_cloudformation_gives_as_a_url_is_used_as_is(sent):
    import utils
    utils.OpenSearchVectorStore()._request("GET", "/_cat/indices?format=json")
    assert sent[0].full_url == "https://abc123.eu-west-1.aoss.amazonaws.com/_cat/indices?format=json"


def test_a_reply_without_a_body_is_empty(sent, monkeypatch):
    # A HEAD request's reply, such as the index check before each write
    import utils

    class _Empty(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(utils, "urlopen", lambda req, timeout: _Empty(b""))
    assert utils.OpenSearchVectorStore()._request("HEAD", "/hr-assistant") == {}


# ── Errors from the collection ───────────────────────────────────────────────

@pytest.fixture
def replies(sent, monkeypatch):
    """Make the collection answer with these, in order: an HTTPError or a JSON body."""
    import utils
    queue: list = []
    sleeps: list = []
    monkeypatch.setattr(utils._time, "sleep", sleeps.append)

    class _Response(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def urlopen(req, timeout):
        sent.append(req)
        reply = queue.pop(0)
        if isinstance(reply, HTTPError):
            raise reply
        return _Response(json.dumps(reply).encode())

    monkeypatch.setattr(utils, "urlopen", urlopen)
    return queue, sleeps


def test_a_transient_error_is_tried_again(sent, replies):
    import utils
    queue, sleeps = replies
    queue += [_http_error(500, b'{"error":"busy"}'), _http_error(503, b""), {"result": "created"}]
    assert utils.OpenSearchVectorStore()._request("POST", "/hr/_doc", {"a": 1}) == {"result": "created"}
    assert len(sleeps) == 2
    assert len(sent) == 3


def test_an_error_that_lasts_says_what_opensearch_replied(sent, replies):
    import utils
    queue, _ = replies
    queue += [_http_error(500, b'{"error":"index not ready"}') for _ in range(utils.OPENSEARCH_ATTEMPTS)]
    with pytest.raises(HTTPError, match="index not ready") as raised:
        utils.OpenSearchVectorStore()._request("POST", "/hr/_doc", {"a": 1})
    assert raised.value.code == 500
    assert len(sent) == utils.OPENSEARCH_ATTEMPTS


def test_a_refusal_isnt_tried_again_and_stays_readable(sent, replies):
    import utils
    queue, sleeps = replies
    queue += [_http_error(403, b'{"message":"denied by data access policy"}')]
    with pytest.raises(HTTPError, match="denied by data access policy") as raised:
        utils.OpenSearchVectorStore()._request("GET", "/hr")
    assert raised.value.code == 403 and sleeps == []
    # Callers that read the reply, such as index creation, still can
    assert b"denied" in raised.value.read()


# ── Waiting for searches to see a change ─────────────────────────────────────

@pytest.fixture
def clock(monkeypatch):
    """A clock that moves on by each sleep, so waits take no real time."""
    import utils
    now = [0.0]
    monkeypatch.setattr(utils._time, "monotonic", lambda: now[0])
    monkeypatch.setattr(utils._time, "sleep", lambda s: now.__setitem__(0, now[0] + s))
    return now


def test_waits_until_searches_see_every_passage(store, clock):
    s, request = store
    request.side_effect = [{"count": 0}, {"count": 1}, {"count": 2}]
    assert s.wait_until_counted("hr", "doc", 2) is True
    method, path, body = request.call_args.args
    assert (method, path, body) == ("POST", "/hr/_count", {"query": {"term": {"documentId": "doc"}}})
    assert request.call_count == 3


def test_a_change_searches_never_see_is_logged_not_raised(store, clock):
    # The write is stored; searches will see it later, so ingestion still completes
    import utils
    s, request = store
    request.return_value = {"count": 1}
    with patch.object(utils.logger, "warning") as warning:
        assert s.wait_until_counted("hr", "doc", 0) is False
    assert warning.call_args.args[0] == "opensearch_not_yet_searchable"
    assert clock[0] >= utils.OPENSEARCH_SETTLE_SECONDS


def test_passages_slow_to_show_in_an_index_still_there_are_logged_not_raised(store, clock):
    s, request = store
    request.side_effect = lambda method, path, body=None: {} if method == "HEAD" else {"count": 0}
    assert s.wait_until_counted("hr", "doc", 1) is False
    assert request.call_args.args[:2] == ("HEAD", "/hr")


def test_an_index_gone_since_the_write_raises_so_it_is_written_again(store, clock):
    # An earlier delete of the same name finished late and took the new index with it
    s, request = store

    def reply(method, path, body=None):
        if method == "HEAD":
            raise _http_error(404, b"")
        return {"count": 0}

    request.side_effect = reply
    with pytest.raises(RuntimeError, match="disappeared"):
        s.wait_until_counted("hr", "doc", 1)


def test_a_rebuild_waits_for_the_delete_to_settle(store, clock):
    import utils
    s, _ = store
    s.wait_until_deleted("hr")
    assert clock[0] == utils.OPENSEARCH_DELETE_SETTLE_SECONDS


def test_a_missing_index_counts_as_none(store, clock):
    s, request = store
    request.side_effect = _http_error(404, b'{"error":{"type":"index_not_found_exception"}}')
    assert s.wait_until_counted("hr", "doc", 0) is True


def test_other_stores_have_nothing_to_wait_for():
    from utils import S3VectorStore
    assert S3VectorStore.wait_until_counted is __import__("utils").VectorStore.wait_until_counted
    assert S3VectorStore.wait_until_deleted is __import__("utils").VectorStore.wait_until_deleted


# ── OpenSearchVectorStore searches ────────────────────────────────────────────

def _found(*hits):
    """A _search reply: (id, text) pairs, best first."""
    return {"hits": {"hits": [{"_id": i, "_score": 1.0, "_source": {"text": t, "source": f"documents/hr/{i}.txt"}}
                              for i, t in hits]}}


def test_query_searches_by_meaning_only(store):
    s, request = store
    request.return_value = _found(("a", "Leave is 25 days."))

    chunks, sources = s.query("hr", [0.1, 0.2], 3)

    body = request.call_args.args[2]
    assert set(body["query"]) == {"knn"} and body["size"] == 3
    assert chunks[0]["text"] == "Leave is 25 days." and sources == ["documents/hr/a.txt"]


def test_hybrid_query_merges_the_meaning_and_keyword_searches(store):
    s, request = store
    request.side_effect = [_found(("a", "A"), ("b", "B"), ("c", "C")),   # by meaning
                           _found(("x", "X"), ("b", "B"))]               # by keyword

    chunks, sources = s.hybrid_query("hr", "policy PX-48213", [0.1, 0.2], 3)

    meaning, keyword = (c.args[2] for c in request.call_args_list)
    assert set(meaning["query"]) == {"knn"}
    assert keyword["query"]["bool"]["must"] == {"match": {"text": "policy PX-48213"}}
    # The same embedding model filter as the vector search, so a keyword never
    # finds a passage of another model's
    assert keyword["query"]["bool"]["filter"] == meaning["query"]["knn"]["embedding"]["filter"]
    # b is in both lists, so it comes first; a beats x on the tie, as the meaning list comes first
    assert [c["text"] for c in chunks] == ["B", "A", "X"]
    assert sources == ["documents/hr/b.txt", "documents/hr/a.txt", "documents/hr/x.txt"]


def test_a_keyword_search_that_finds_nothing_leaves_the_meaning_order(store):
    s, request = store
    request.side_effect = [_found(("a", "A"), ("b", "B")), _found()]

    chunks, _ = s.hybrid_query("hr", "nothing matches", [0.1], 2)

    assert [c["text"] for c in chunks] == ["A", "B"]


def test_reciprocal_rank_fusion_scores_by_rank_alone():
    from utils import RRF_K, reciprocal_rank_fusion
    by_meaning = [("a", {"text": "A", "score": 0.99}), ("b", {"text": "B", "score": 0.98})]
    by_keyword = [("b", {"text": "B", "score": 42.0}), ("c", {"text": "C", "score": 7.0})]

    fused = reciprocal_rank_fusion([by_meaning, by_keyword], 2)

    assert [c["text"] for c in fused] == ["B", "A"]
    assert fused[0]["score"] == pytest.approx(1 / (RRF_K + 2) + 1 / (RRF_K + 1))
    assert fused[1]["score"] == pytest.approx(1 / (RRF_K + 1))


def test_a_store_without_keyword_search_says_so():
    from utils import OpenSearchVectorStore, S3VectorStore
    assert OpenSearchVectorStore.supports_keyword_search is True
    assert S3VectorStore.supports_keyword_search is False
