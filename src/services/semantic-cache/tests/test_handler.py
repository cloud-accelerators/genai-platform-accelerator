"""Unit tests for semantic cache Lambda."""

import math
from unittest.mock import MagicMock

import pytest


def _ctx():
    return MagicMock()

def test_cosine_similarity_identical_vectors():
    from handler import _cosine_similarity
    v = [0.1, 0.2, 0.3, 0.4]
    assert _cosine_similarity(v, v) == pytest.approx(1.0, abs=1e-6)

def test_cosine_similarity_orthogonal_vectors():
    from handler import _cosine_similarity
    a = [1.0, 0.0]
    b = [0.0, 1.0]
    assert _cosine_similarity(a, b) == pytest.approx(0.0, abs=1e-6)

def test_cosine_similarity_zero_vector():
    from handler import _cosine_similarity
    assert _cosine_similarity([0.0, 0.0], [1.0, 0.0]) == 0.0

def test_cosine_similarity_known_angle():
    from handler import _cosine_similarity
    a = [1.0, 0.0]
    b = [1.0, 1.0]
    assert _cosine_similarity(a, b) == pytest.approx(1 / math.sqrt(2), abs=1e-4)

def test_cache_key_deterministic():
    from handler import _cache_key
    assert _cache_key("Hello World", "ns") == _cache_key("Hello World", "ns")

def test_cache_key_case_insensitive():
    from handler import _cache_key
    assert _cache_key("HELLO", "ns") == _cache_key("hello", "ns")

def test_cache_key_namespace_isolated():
    from handler import _cache_key
    assert _cache_key("same query", "ns1") != _cache_key("same query", "ns2")

def test_cache_key_length():
    from handler import _cache_key
    assert len(_cache_key("any query", "ns")) == 32

def test_handler_unknown_action():
    import handler
    result = handler.handler({"action": "explode", "query": "test"}, _ctx())
    assert "error" in result


# ── Namespace isolation (moto: the real FilterExpression runs) ───────────────

@pytest.fixture()
def cache_table(monkeypatch):
    import boto3
    from moto import mock_aws
    monkeypatch.setenv("CACHE_TABLE", "accelerator-semantic-cache")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "eu-west-2")
    with mock_aws():
        ddb = boto3.resource("dynamodb", region_name="eu-west-2")
        ddb.create_table(
            TableName="accelerator-semantic-cache",
            KeySchema=[{"AttributeName": "cacheKey", "KeyType": "HASH"}],
            AttributeDefinitions=[{"AttributeName": "cacheKey", "AttributeType": "S"}],
            BillingMode="PAY_PER_REQUEST",
        )
        import handler
        monkeypatch.setattr(handler, "get_dynamodb_resource", lambda: ddb)
        # Every question embeds to the same vector, so only the namespace decides
        monkeypatch.setattr(handler, "get_embedding", lambda text: [0.1, 0.2, 0.3])
        yield handler, ddb.Table("accelerator-semantic-cache")


def test_lookup_never_returns_another_use_cases_answer(cache_table):
    handler, _ = cache_table
    handler.store("How much notice do I need?", "HR: two weeks", ["hr.txt"], 5, "hr-assistant")
    assert handler.lookup("How much notice do I need?", "legal-assistant")["hit"] is False
    hit = handler.lookup("How much notice do I need?", "hr-assistant")
    assert hit["hit"] is True and hit["answer"] == "HR: two weeks"


def test_each_use_case_gets_its_own_answer_to_the_same_question(cache_table):
    handler, _ = cache_table
    handler.store("What is the policy?", "answer A", [], 5, "use-case-a")
    handler.store("What is the policy?", "answer B", [], 5, "use-case-b")
    assert handler.lookup("What is the policy?", "use-case-a")["answer"] == "answer A"
    assert handler.lookup("What is the policy?", "use-case-b")["answer"] == "answer B"


def test_entries_without_a_namespace_never_match(cache_table):
    # Stored before the namespace was recorded; they expire within 24 hours
    handler, table = cache_table
    table.put_item(Item={"cacheKey": "old", "query": "q", "answer": "old answer",
                         "embedding": [handler.Decimal("0.1"), handler.Decimal("0.2"), handler.Decimal("0.3")]})
    assert handler.lookup("q", "hr-assistant")["hit"] is False


def test_store_records_the_namespace(cache_table):
    handler, table = cache_table
    key = handler.store("q", "a", [], 5, "hr-assistant")["cacheKey"]
    assert table.get_item(Key={"cacheKey": key})["Item"]["namespace"] == "hr-assistant"


def test_store_records_the_embedding_model(cache_table, monkeypatch):
    monkeypatch.setenv("EMBEDDING_MODEL_ID", "amazon.titan-embed-text-v2:0")
    handler, table = cache_table
    key = handler.store("q", "a", [], 5, "hr-assistant")["cacheKey"]
    assert table.get_item(Key={"cacheKey": key})["Item"]["embeddingModel"] == "amazon.titan-embed-text-v2:0"


def test_an_answer_cached_with_another_embedding_model_never_matches(cache_table, monkeypatch):
    # Its vector means nothing next to this model's, even at the same size
    handler, table = cache_table
    monkeypatch.setenv("EMBEDDING_MODEL_ID", "cohere.embed-english-v3")
    handler.store("q", "cached with Cohere", [], 5, "hr-assistant")
    monkeypatch.setenv("EMBEDDING_MODEL_ID", "amazon.titan-embed-text-v2:0")
    assert handler.lookup("q", "hr-assistant")["hit"] is False


def test_an_answer_cached_before_tagging_counts_as_the_current_models(cache_table):
    handler, table = cache_table
    _put(handler, table, "untagged", "old answer", ttl=int(handler.time.time()) + 3600)
    assert handler.lookup("q", "hr-assistant")["answer"] == "old answer"


# ── Expiry (moto: the real FilterExpression runs) ─────────────────────────────

def _put(handler, table, key: str, answer: str, ttl: int | None) -> None:
    item = {"cacheKey": key, "query": "q", "answer": answer, "namespace": "hr-assistant",
            "embedding": [handler.Decimal("0.1"), handler.Decimal("0.2"), handler.Decimal("0.3")]}
    if ttl is not None:
        item["ttl"] = ttl
    table.put_item(Item=item)


def test_an_expired_answer_is_never_served(cache_table):
    # DynamoDB deletes expired items some time after their ttl, often days later
    handler, table = cache_table
    _put(handler, table, "expired", "stale answer", int(handler.time.time()) - 60)
    assert handler.lookup("q", "hr-assistant")["hit"] is False


def test_an_unexpired_answer_is_served(cache_table):
    handler, table = cache_table
    _put(handler, table, "fresh", "fresh answer", int(handler.time.time()) + 3600)
    assert handler.lookup("q", "hr-assistant")["answer"] == "fresh answer"


def test_the_fresh_answer_wins_over_an_expired_copy(cache_table):
    handler, table = cache_table
    _put(handler, table, "expired", "stale answer", int(handler.time.time()) - 60)
    _put(handler, table, "fresh", "fresh answer", int(handler.time.time()) + 3600)
    assert handler.lookup("q", "hr-assistant")["answer"] == "fresh answer"


def test_an_entry_without_a_ttl_never_matches(cache_table):
    handler, table = cache_table
    _put(handler, table, "no-ttl", "answer with no expiry", None)
    assert handler.lookup("q", "hr-assistant")["hit"] is False


def test_store_sets_a_ttl_the_lookup_accepts(cache_table):
    handler, table = cache_table
    key = handler.store("q", "a", [], 5, "hr-assistant")["cacheKey"]
    ttl = int(table.get_item(Key={"cacheKey": key})["Item"]["ttl"])
    assert ttl > handler.time.time()
    assert handler.lookup("q", "hr-assistant")["hit"] is True
