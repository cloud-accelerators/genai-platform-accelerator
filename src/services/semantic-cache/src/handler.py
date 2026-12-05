"""Semantic Cache Lambda — embedding-based lookup and store against DynamoDB."""

import hashlib
import math
import os
import struct
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../shared/src"))
from aws_lambda_powertools.metrics import MetricUnit
from aws_lambda_powertools.utilities.typing import LambdaContext
from boto3.dynamodb.conditions import Attr, Key
from utils import embedding_model_id, get_dynamodb_resource, get_embedding, logger, metrics, tracer

SIMILARITY_THRESHOLD = float(os.environ.get("SIMILARITY_THRESHOLD", "0.92"))
CACHE_TTL_SECONDS    = int(os.environ.get("CACHE_TTL_SECONDS", "86400"))


def _unit(vector: list[float]) -> list[float]:
    """The vector scaled to length 1, so two vectors' dot product is their cosine similarity."""
    length = math.sqrt(math.sumprod(vector, vector))
    return [x / length for x in vector] if length else [0.0] * len(vector)


def _pack(unit_vector: list[float]) -> bytes:
    """The vector as 4-byte floats.

    Reading 5,000 entries stored this way takes a small fraction of the time
    that converting a thousand DynamoDB numbers for each one does.
    """
    return struct.pack(f"<{len(unit_vector)}f", *unit_vector)


def _cache_key(query: str, namespace: str = "default") -> str:
    raw = f"{namespace}:{query.strip().lower()}"
    return hashlib.sha256(raw.encode()).hexdigest()[:32]


# The table's index of each use case's entries, by expiry. It holds only what a
# comparison needs: a match's answer is read from the table
INDEX = "byNamespace"
# Entries compared per lookup, at most, for each use case. Beyond that, the ones
# that expire first are skipped (ADR-002)
MAX_COMPARED = 5000


@tracer.capture_method
def lookup(query: str, namespace: str = "default",
           similarity_threshold: float | None = None) -> dict:
    """Find the closest cached answer in this namespace (use case), if close enough.

    Reads only this namespace's entries that haven't expired, so one use case is
    never answered from another's documents. Expired entries are left out here
    because DynamoDB deletes them some time after their ttl, often days later.
    """
    threshold = similarity_threshold if similarity_threshold is not None else SIMILARITY_THRESHOLD
    table     = get_dynamodb_resource().Table(os.environ["CACHE_TABLE"])
    query_vec = _unit(get_embedding(query))
    vector    = struct.Struct(f"<{len(query_vec)}f")
    now       = int(time.time())

    best_score, best_key = 0.0, None
    kwargs: dict = {
        "IndexName": INDEX,
        "KeyConditionExpression": Key("namespace").eq(namespace) & Key("ttl").gt(now),
        # Only questions embedded by the same model can be compared
        "FilterExpression": Attr("embeddingModel").eq(embedding_model_id()),
        "ProjectionExpression": "cacheKey, vector",
        "ScanIndexForward": False,   # the latest to expire first
    }
    read = 0
    # One more than is compared: DynamoDB can say there's more to read when there isn't
    while read <= MAX_COMPARED:
        response = table.query(**kwargs, Limit=MAX_COMPARED + 1 - read)
        read += response["ScannedCount"]
        for item in response["Items"]:
            stored = bytes(item["vector"].value) if "vector" in item else b""
            # An entry from before vectors were packed, or with another number of dimensions
            if len(stored) != vector.size:
                continue
            score = math.sumprod(query_vec, vector.unpack(stored))
            if score > best_score:
                best_score, best_key = score, item["cacheKey"]
        if "LastEvaluatedKey" not in response:
            break
        kwargs["ExclusiveStartKey"] = response["LastEvaluatedKey"]
    if read > MAX_COMPARED:
        # Counts the lookup, not the entries: counting those would mean reading them
        logger.warning("cache_entries_skipped", extra=dict(namespace=namespace, compared=MAX_COMPARED))
        metrics.add_metric("CacheEntriesSkipped", MetricUnit.Count, 1)

    if best_key and best_score >= threshold:
        # The index can be slightly behind the table, so an answer that's just
        # been deleted can still be in it
        item = table.get_item(Key={"cacheKey": best_key}, ConsistentRead=True).get("Item")
        if item and item.get("namespace") == namespace and item.get("ttl", 0) > now:
            logger.info("cache_hit", extra=dict(similarity=round(best_score, 4),
                                                threshold=round(threshold, 4), namespace=namespace))
            metrics.add_metric("CacheHitCount", MetricUnit.Count, 1)
            return {"hit": True, "answer": item["answer"],
                    "sources": item.get("sources", []), "similarity": best_score}

    logger.info("cache_miss", extra=dict(best_similarity=round(best_score, 4),
                                         threshold=round(threshold, 4), namespace=namespace))
    metrics.add_metric("CacheMissCount", MetricUnit.Count, 1)
    return {"hit": False}


@tracer.capture_method
def store(query: str, answer: str, sources: list, judge_score: int | None, namespace: str = "default") -> dict:
    table     = get_dynamodb_resource().Table(os.environ["CACHE_TABLE"])
    embedding = get_embedding(query)
    key       = _cache_key(query, namespace)
    ttl       = int(time.time()) + CACHE_TTL_SECONDS

    table.put_item(Item={
        "cacheKey":   key,
        "namespace":  namespace,   # lookup only matches entries of the same use case
        "query":      query,
        "answer":     answer,
        "sources":    sources,
        "judgeScore": judge_score,
        "vector":     _pack(_unit(embedding)),
        "embeddingModel": embedding_model_id(),
        "ttl":        ttl,
    })
    logger.info("cache_stored", extra=dict(cache_key=key, namespace=namespace))
    metrics.add_metric("CacheStoreCount", MetricUnit.Count, 1)
    return {"stored": True, "cacheKey": key}


@tracer.capture_lambda_handler
@logger.inject_lambda_context
@metrics.log_metrics(capture_cold_start_metric=True)
def handler(event: dict, context: LambdaContext) -> dict:
    logger.append_keys(request_id=event.get("requestId", ""), use_case_id=event.get("useCaseId", ""))
    action = event.get("action", "lookup")
    query  = event.get("query", "")

    namespace = event.get("namespace", "default")
    if action == "lookup":
        threshold = event.get("similarityThreshold")
        if threshold is not None:
            threshold = float(threshold)
        return lookup(query, namespace, threshold)
    if action == "store":
        return store(query, event.get("answer", ""),
                     event.get("sources", []), event.get("judgeScore"), namespace)
    return {"error": f"Unknown action: {action}"}
