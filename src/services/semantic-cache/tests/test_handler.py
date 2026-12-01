"""Unit tests for semantic cache Lambda."""

import math
import struct
from unittest.mock import MagicMock

import pytest

# The vector every question embeds to in the moto tests, as it's stored
VECTOR = struct.pack("<3f", *(x / math.sqrt(0.14) for x in (0.1, 0.2, 0.3)))


def _ctx():
    return MagicMock()

def _similarity(a: list[float], b: list[float]) -> float:
    """The similarity of a question's vector and a stored one, packed and unpacked as the Lambda does."""
    from handler import _pack, _unit
    return math.sumprod(_unit(a), struct.unpack(f"<{len(b)}f", _pack(_unit(b))))

@pytest.mark.parametrize(("a", "b", "similarity"), [
    ([0.1, 0.2, 0.3, 0.4], [0.1, 0.2, 0.3, 0.4], 1.0),
    ([0.1, 0.2], [10.0, 20.0], 1.0),   # only the direction counts
    ([1.0, 0.0], [0.0, 1.0], 0.0),
    ([1.0, 0.0], [1.0, 1.0], 1 / math.sqrt(2)),
    ([1.0, 0.0], [-1.0, 0.0], -1.0),
    ([0.0, 0.0], [1.0, 0.0], 0.0),
])
def test_similarity_survives_packing(a, b, similarity):
    assert _similarity(a, b) == pytest.approx(similarity, abs=1e-6)

def test_a_packed_vector_takes_four_bytes_a_number():
    from handler import _pack
    assert len(_pack([0.5] * 1024)) == 4096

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


# ── Namespace isolation (moto: the real query on the real index runs) ────────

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
            AttributeDefinitions=[{"AttributeName": "cacheKey", "AttributeType": "S"},
                                  {"AttributeName": "namespace", "AttributeType": "S"},
                                  {"AttributeName": "ttl", "AttributeType": "N"}],
            # As Foundation creates it, so a lookup that needs anything else fails here
            GlobalSecondaryIndexes=[{
                "IndexName": "byNamespace",
                "KeySchema": [{"AttributeName": "namespace", "KeyType": "HASH"},
                              {"AttributeName": "ttl", "KeyType": "RANGE"}],
                "Projection": {"ProjectionType": "INCLUDE", "NonKeyAttributes": ["vector", "embeddingModel"]},
            }],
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
    # They aren't in the index at all
    handler, table = cache_table
    table.put_item(Item={"cacheKey": "old", "query": "q", "answer": "old answer",
                         "vector": VECTOR, "embeddingModel": handler.embedding_model_id(),
                         "ttl": int(handler.time.time()) + 3600})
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


@pytest.mark.parametrize("stored", [
    {"embedding": [1, 2, 3]},                       # from before vectors were packed
    {"vector": struct.pack("<2f", 0.6, 0.8)},       # from a model set to fewer dimensions
])
def test_an_entry_that_cant_be_compared_is_skipped(cache_table, stored):
    handler, table = cache_table
    ttl = int(handler.time.time()) + 3600
    table.put_item(Item={"cacheKey": "other", "query": "q", "answer": "wrong", "namespace": "hr-assistant",
                         "embeddingModel": handler.embedding_model_id(), "ttl": ttl + 60, **stored})
    assert handler.lookup("q", "hr-assistant")["hit"] is False
    _put(handler, table, "good", "right", ttl)
    assert handler.lookup("q", "hr-assistant")["answer"] == "right"


# ── Expiry (moto: the real query runs) ────────────────────────────────────────

def _put(handler, table, key: str, answer: str, ttl: int | None) -> None:
    item = {"cacheKey": key, "query": "q", "answer": answer, "namespace": "hr-assistant",
            "vector": VECTOR, "embeddingModel": handler.embedding_model_id()}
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


# ── The index ─────────────────────────────────────────────────────────────────

def _metric_names(handler, monkeypatch) -> list[str]:
    names: list[str] = []
    monkeypatch.setattr(handler.metrics, "add_metric", lambda name, unit, value: names.append(name))
    return names


@pytest.mark.parametrize(("entries", "skipped"), [(2, False), (3, False), (4, True), (9, True)])
def test_lookups_that_skip_entries_are_counted_once_and_only_then(cache_table, monkeypatch, entries, skipped):
    handler, table = cache_table
    monkeypatch.setattr(handler, "MAX_COMPARED", 3)
    names = _metric_names(handler, monkeypatch)
    ttl = int(handler.time.time()) + 3600
    for n in range(entries):
        _put(handler, table, f"entry-{n}", "a", ttl + n)
    assert handler.lookup("q", "hr-assistant")["hit"] is True
    assert names.count("CacheEntriesSkipped") == int(skipped)


def test_other_use_cases_and_expired_entries_dont_use_up_the_limit(cache_table, monkeypatch):
    handler, table = cache_table
    monkeypatch.setattr(handler, "MAX_COMPARED", 1)
    names = _metric_names(handler, monkeypatch)
    now = int(handler.time.time())
    for n in range(5):
        handler.store(f"question {n}", "another use case's", [], 5, "legal-assistant")
        _put(handler, table, f"expired-{n}", "expired", now - 60 - n)
    _put(handler, table, "mine", "mine", now + 60)
    assert handler.lookup("q", "hr-assistant")["answer"] == "mine"
    assert "CacheEntriesSkipped" not in names


def test_a_lookup_reads_every_page(cache_table, monkeypatch):
    handler, table = cache_table
    now = int(handler.time.time())
    for n in range(5):
        # Only the last to be read matches
        vector = VECTOR if n == 0 else struct.pack("<3f", 1.0, 0.0, 0.0)
        _put(handler, table, f"entry-{n}", f"answer {n}", now + 60 + n)
        table.update_item(Key={"cacheKey": f"entry-{n}"}, UpdateExpression="SET #v = :v",
                          ExpressionAttributeNames={"#v": "vector"}, ExpressionAttributeValues={":v": vector})
    pages = []

    class OnePerPage:
        def query(self, **kwargs):
            pages.append(kwargs["Limit"])
            return table.query(**{**kwargs, "Limit": 1})

        def get_item(self, **kwargs):
            return table.get_item(**kwargs)
    monkeypatch.setattr(handler, "get_dynamodb_resource", lambda: MagicMock(Table=lambda name: OnePerPage()))
    assert handler.lookup("q", "hr-assistant")["answer"] == "answer 0"
    assert pages[:3] == [handler.MAX_COMPARED + 1, handler.MAX_COMPARED, handler.MAX_COMPARED - 1]


@pytest.mark.parametrize("now_in_table", [
    {}, {"Item": {"answer": "old", "namespace": "legal-assistant", "ttl": 9999999999}},
    {"Item": {"answer": "old", "namespace": "hr-assistant", "ttl": 1}},
])
def test_an_answer_the_table_no_longer_has_is_never_served(cache_table, monkeypatch, now_in_table):
    # The index can be slightly behind the table
    handler, table = cache_table
    _put(handler, table, "deleted", "deleted answer", int(handler.time.time()) + 3600)
    get_item = MagicMock(return_value=now_in_table)
    monkeypatch.setattr(handler, "get_dynamodb_resource", lambda: MagicMock(
        Table=lambda name: MagicMock(query=table.query, get_item=get_item)))
    assert handler.lookup("q", "hr-assistant")["hit"] is False
    assert get_item.call_args.kwargs["ConsistentRead"] is True
