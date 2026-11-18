"""Semantic Cache Lambda — embedding-based lookup and store against DynamoDB."""

import hashlib
import math
import os
import sys
import time
from decimal import Decimal

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../shared/src"))
from aws_lambda_powertools.metrics import MetricUnit
from aws_lambda_powertools.utilities.typing import LambdaContext
from boto3.dynamodb.conditions import Attr
from utils import embedding_model_id, get_dynamodb_resource, get_embedding, logger, metrics, tracer

SIMILARITY_THRESHOLD = float(os.environ.get("SIMILARITY_THRESHOLD", "0.92"))
CACHE_TTL_SECONDS    = int(os.environ.get("CACHE_TTL_SECONDS", "86400"))


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    dot   = sum(x * y for x, y in zip(a, b, strict=True))
    mag_a = math.sqrt(sum(x ** 2 for x in a))
    mag_b = math.sqrt(sum(x ** 2 for x in b))
    return 0.0 if (mag_a == 0 or mag_b == 0) else dot / (mag_a * mag_b)


def _cache_key(query: str, namespace: str = "default") -> str:
    raw = f"{namespace}:{query.strip().lower()}"
    return hashlib.sha256(raw.encode()).hexdigest()[:32]


# Entries read per lookup, at most. A full scan is acceptable below about 5,000
# entries (ADR-002); migrate to vector kNN beyond that.
MAX_SCANNED = 5000


@tracer.capture_method
def lookup(query: str, namespace: str = "default",
           similarity_threshold: float | None = None) -> dict:
    """Find the closest cached answer in this namespace (use case), if close enough.

    Only entries stored for the same namespace are compared, so one use case is
    never answered from another's documents. Expired entries are skipped too:
    DynamoDB deletes them some time after their ttl, often days later.
    """
    threshold = similarity_threshold if similarity_threshold is not None else SIMILARITY_THRESHOLD
    table     = get_dynamodb_resource().Table(os.environ["CACHE_TABLE"])
    query_vec = get_embedding(query)

    best_score, best_item = 0.0, None
    kwargs: dict = {
        # Only questions embedded by the same model can be compared; entries stored
        # before they were tagged count as the current model's
        "FilterExpression": (Attr("namespace").eq(namespace) & Attr("embedding").exists()
                             & Attr("ttl").gt(int(time.time()))
                             & (Attr("embeddingModel").eq(embedding_model_id())
                                | Attr("embeddingModel").not_exists())),
        "ProjectionExpression": "cacheKey, embedding, answer, sources, judgeScore",
    }
    scanned = 0
    while scanned < MAX_SCANNED:
        response = table.scan(**kwargs)
        scanned += response.get("ScannedCount", 0)
        for item in response.get("Items", []):
            stored = [float(v) for v in item.get("embedding", [])]
            if not stored:
                continue
            score = _cosine_similarity(query_vec, stored)
            if score > best_score:
                best_score, best_item = score, item
        if "LastEvaluatedKey" not in response:
            break
        kwargs["ExclusiveStartKey"] = response["LastEvaluatedKey"]

    if best_item and best_score >= threshold:
        logger.info("cache_hit", extra=dict(similarity=round(best_score, 4),
                                            threshold=round(threshold, 4), namespace=namespace))
        metrics.add_metric("CacheHitCount", MetricUnit.Count, 1)
        return {"hit": True, "answer": best_item["answer"],
                "sources": best_item.get("sources", []), "similarity": best_score}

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
        "embedding":  [Decimal(str(round(v, 6))) for v in embedding],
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
