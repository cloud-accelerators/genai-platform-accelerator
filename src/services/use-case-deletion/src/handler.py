"""
Use Case Deletion Lambda — permanently deletes a deregistered use case and its data, for administrators.

POST /registry/{useCaseId}/deletion   start deleting it: 202 with the deletion's record
GET  /registry/{useCaseId}/deletion   its deletions, newest first, with their progress

Only administrators (adminGroups) may use these routes (ADR-023). A use case
must be deregistered first, and is refused while any of its reviews is still
waiting for a reviewer: a decision made afterwards would write the reviewed
answer back into an index. A deletion that failed can be started again.

The work runs in the background: the POST records the deletion and invokes this
Lambda again, asynchronously, with {"deletionId": ...}. Each step is recorded
on the deletion record as it finishes, so a run that's cut short carries on
where it stopped when it's invoked again. It deletes:

  1. the use case's index, in S3 Vectors or OpenSearch Serverless, unless
     another use case uses the same one; then only the use case's own reviewed
     answers are removed from it here, and its documents' chunks by step 2. A use
     case whose own deletion has started doesn't count as using it, so two use
     cases on one index deleted at once don't each keep it for the other
  2. its documents under documents/<useCaseId>/ in the knowledge bucket, with
     any Knowledge Base metadata files and reviewed answers saved there; the
     ingestion Lambda removes each one's chunks, or syncs the Knowledge Base,
     as it does for any deleted document
  3. its reviewed answers' correction files in the feedback bucket
  4. its golden dataset (eval/<useCaseId>/) and any Bedrock Model Evaluation
     inputs and results (bedrock-eval-input/<useCaseId>/,
     bedrock-eval-results/<useCaseId>/) in the knowledge bucket, so a use case
     registered later with the same ID isn't scored against its questions
  5. its cached answers
  6. its conversations (session records and turns) and the AgentCore Memory
     events and extracted memories of those sessions
  7. once ingestion has removed every document, their ingestion records
  8. its registry record, so its ID can be registered again, starting empty

It keeps the use case's reviews and their decisions, and its audit records until
they expire. Its evaluation scores stay in CloudWatch, which can't delete them,
until they expire after 15 months. Each deletion has its own record in the registry table, under the
key deletion#<useCaseId>#<startedAt>, kept indefinitely: who deleted the use
case and when, its settings at the time and how much of each kind of data went.
Re-registering the ID doesn't touch it.
"""

import json
import os
import sys
import time
from datetime import UTC, datetime
from decimal import Decimal

sys.path.insert(0, "/opt/python")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../shared/src"))

from aws_lambda_powertools.metrics import MetricUnit
from aws_lambda_powertools.utilities.typing import LambdaContext
from boto3.dynamodb.conditions import Attr
from botocore.exceptions import ClientError
from utils import (
    ADMIN,
    DELETION_PREFIX,
    AgentCoreMemoryStore,
    ConversationStore,
    caller_id,
    caller_name,
    correction_document_id,
    error,
    from_dynamodb,
    get_dynamodb_resource,
    get_lambda_client,
    get_s3_client,
    get_vector_store,
    internal_error,
    knowledge_index,
    logger,
    metrics,
    registered_use_cases,
    require_role,
    success,
    tracer,
    use_cases_on_index,
    vector_store_backend,
)

RUNNING, COMPLETE, FAILED = "RUNNING", "COMPLETE", "FAILED"
# The steps, in order; each is recorded on the deletion record once done
STEPS = ["index", "documents", "correctionFiles", "evaluation", "cache", "conversations", "ingestion", "registry"]
# Where the evaluation keeps each use case's files in the knowledge bucket
EVALUATION_PREFIXES = ("eval", "bedrock-eval-input", "bedrock-eval-results")
# Ingestion statuses that mean a document's chunks are gone
REMOVED = ("DELETED",)
# Stop waiting for ingestion with this much of the invocation left, then carry on in a new one
RESERVE_MS = 60_000
# A run that hasn't finished after this many invocations is marked failed
MAX_INVOCATIONS = 6


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _registry():
    return get_dynamodb_resource().Table(os.environ["USE_CASE_REGISTRY_TABLE"])


def _scan(table, **kwargs) -> list[dict]:
    items: list[dict] = []
    while True:
        page = table.scan(**kwargs)
        items += page.get("Items", [])
        if "LastEvaluatedKey" not in page:
            return items
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def deletion_key(use_case_id: str, started_at: str) -> str:
    return f"{DELETION_PREFIX}{use_case_id}#{started_at}"


def _deletions(use_case_id: str) -> list[dict]:
    """The use case's deletion records, newest first."""
    found = _scan(_registry(), FilterExpression=Attr("useCaseId").begins_with(f"{DELETION_PREFIX}{use_case_id}#"))
    return sorted((from_dynamodb(d) for d in found), key=lambda d: d["startedAt"], reverse=True)


def _pending_reviews(use_case_id: str) -> int:
    table = get_dynamodb_resource().Table(os.environ["HITL_TABLE"])
    return len(_scan(table, FilterExpression=Attr("useCaseId").eq(use_case_id) & Attr("status").eq("PENDING"),
                     ProjectionExpression="reviewId"))


# ── Starting a deletion ──────────────────────────────────────────────────────

@tracer.capture_method
def start_deletion(use_case_id: str, caller: str, name: str | None) -> dict:
    registry = _registry()
    use_case = registry.get_item(Key={"useCaseId": use_case_id}).get("Item")
    if not use_case:
        return error("Use case not found", 404)
    if use_case.get("active", False):
        return error("Deregister the use case before deleting it", 409)
    previous = use_case.get("deletionId")
    if previous:
        record = registry.get_item(Key={"useCaseId": previous}).get("Item") or {}
        if record.get("status") == RUNNING:
            return error("The use case is already being deleted", 409)
    pending = _pending_reviews(use_case_id)
    if pending:
        return error(f"{pending} of the use case's reviews {'is' if pending == 1 else 'are'} still waiting for "
                     "a reviewer; decide them first, or wait for them to time out", 409)

    started = _now()
    key = deletion_key(use_case_id, started)
    settings = {k: v for k, v in from_dynamodb(use_case).items() if k != "deletionId"}
    index, backend = knowledge_index(use_case, use_case_id), vector_store_backend(use_case)
    # They search this use case's documents too, and lose them with it
    shared_with = _other_use_cases_of_index(use_case_id, index, backend)
    record = {
        "useCaseId": key, "kind": "deletion", "deletedUseCaseId": use_case_id,
        "startedAt": started, "requestedBy": caller, "requestedByName": name or caller,
        "status": RUNNING, "done": [], "counts": {}, "invocations": 0,
        "index": index, "backend": backend,
        **({"indexSharedWith": shared_with} if shared_with else {}),
        "useCase": settings,
    }
    # Claimed on the use case first, so two deletions can't start at once and
    # the ID can't be registered again until this one finishes
    try:
        registry.update_item(
            Key={"useCaseId": use_case_id},
            UpdateExpression="SET deletionId = :d",
            ConditionExpression=("attribute_exists(useCaseId) AND active = :f AND "
                                 + ("deletionId = :prev" if previous else "attribute_not_exists(deletionId)")),
            ExpressionAttributeValues={":d": key, ":f": False, **({":prev": previous} if previous else {})},
        )
    except ClientError as exc:
        if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return error("The use case changed while the deletion was starting; try again", 409)
        raise
    registry.put_item(Item=_to_dynamodb(record))
    get_lambda_client().invoke(FunctionName=os.environ["AWS_LAMBDA_FUNCTION_NAME"], InvocationType="Event",
                               Payload=json.dumps({"deletionId": key}).encode())
    logger.info("use_case_deletion_started", extra=dict(use_case_id=use_case_id, deletion_id=key, caller=caller))
    metrics.add_metric("UseCaseDeletionStarted", MetricUnit.Count, 1)
    return success(_public(record), 202)


def _to_dynamodb(value):
    """The record with floats as Decimal, which DynamoDB needs (from_dynamodb made them floats)."""
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, dict):
        return {k: _to_dynamodb(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_to_dynamodb(v) for v in value]
    return value


def _public(record: dict) -> dict:
    """A deletion record as the API returns it: progress and who started it, not the stored settings."""
    keep = ("deletedUseCaseId", "startedAt", "requestedBy", "requestedByName", "status", "done", "counts",
            "completedAt", "error", "index", "backend", "indexShared", "indexSharedWith")
    out = {k: record[k] for k in keep if k in record}
    out["deletionId"] = record["useCaseId"]
    out["steps"] = STEPS
    return out


# ── The work ─────────────────────────────────────────────────────────────────

class _OutOfTime(Exception):
    """Ingestion hasn't finished removing documents before this invocation runs out."""


def _record_step(key: str, step: str, count: int | None = None, **fields) -> None:
    """Add the step to the deletion's done list, with its count and any other fields."""
    names = {"#done": "done"}
    values: dict = {":step": [step]}
    sets = ["#done = list_append(#done, :step)"]
    if count is not None:
        sets.append("#counts.#step = :count")
        names.update({"#counts": "counts", "#step": step})
        values[":count"] = count
    # Names for every field: some, such as status, are DynamoDB reserved words
    for k, v in fields.items():
        sets.append(f"#{k} = :{k}")
        names[f"#{k}"] = k
        values[f":{k}"] = v
    _registry().update_item(Key={"useCaseId": key}, UpdateExpression="SET " + ", ".join(sets),
                            ExpressionAttributeNames=names, ExpressionAttributeValues=values)


def _other_use_cases_of_index(use_case_id: str, index: str, backend: str) -> list[str]:
    """Other registered use cases whose documents are in the same index, read just before it's needed.

    Use cases being deleted for good don't count (use_cases_on_index).
    """
    return use_cases_on_index(registered_use_cases(), index, backend, exclude=use_case_id)


def _reviews(use_case_id: str) -> list[str]:
    table = get_dynamodb_resource().Table(os.environ["HITL_TABLE"])
    return [r["reviewId"] for r in _scan(table, FilterExpression=Attr("useCaseId").eq(use_case_id),
                                         ProjectionExpression="reviewId")]


@tracer.capture_method
def delete_index(use_case_id: str, index: str, backend: str) -> tuple[int, bool]:
    """Delete the index, or only the use case's reviewed answers in it when it's shared.

    Returns (1 if the index was deleted, else the reviewed answers removed; whether it's shared).
    A Knowledge Base use case's chunks leave it when its documents are deleted.
    """
    if backend == "bedrock-kb":
        return 0, False
    store = get_vector_store(backend)
    sharing = _other_use_cases_of_index(use_case_id, index, backend)
    if not sharing:
        return int(store.delete_index(index)), False
    logger.info("deletion_index_shared", extra=dict(index=index, shared_with=sharing))
    removed = sum(store.delete_by_document(index, correction_document_id(review_id))
                  for review_id in _reviews(use_case_id))
    return removed, True


def _delete_prefix(prefix: str) -> int:
    """Delete every object under the prefix in the knowledge bucket; returns how many."""
    s3, bucket = get_s3_client(), os.environ["KNOWLEDGE_BUCKET"]
    deleted = 0
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix):
        keys = [{"Key": o["Key"]} for o in page.get("Contents", [])]
        if keys:
            s3.delete_objects(Bucket=bucket, Delete={"Objects": keys, "Quiet": True})
            deleted += len(keys)
    return deleted


@tracer.capture_method
def delete_documents(use_case_id: str) -> int:
    """Delete everything under documents/<useCaseId>/; ingestion removes each one's chunks."""
    return _delete_prefix(f"documents/{use_case_id}/")


@tracer.capture_method
def delete_evaluation_files(use_case_id: str) -> int:
    """Delete the use case's golden dataset and Bedrock Model Evaluation files."""
    return sum(_delete_prefix(f"{prefix}/{use_case_id}/") for prefix in EVALUATION_PREFIXES)


@tracer.capture_method
def delete_correction_files(use_case_id: str) -> int:
    s3, bucket = get_s3_client(), os.environ["FEEDBACK_BUCKET"]
    deleted = 0
    for review_id in _reviews(use_case_id):
        key = f"corrections/{review_id}.json"
        try:
            s3.head_object(Bucket=bucket, Key=key)
        except ClientError:
            continue
        s3.delete_object(Bucket=bucket, Key=key)
        deleted += 1
    return deleted


@tracer.capture_method
def delete_cache(use_case_id: str) -> int:
    table = get_dynamodb_resource().Table(os.environ["CACHE_TABLE"])
    keys = [i["cacheKey"] for i in _scan(table, FilterExpression=Attr("namespace").eq(use_case_id),
                                         ProjectionExpression="cacheKey")]
    with table.batch_writer() as batch:
        for key in keys:
            batch.delete_item(Key={"cacheKey": key})
    return len(keys)


@tracer.capture_method
def delete_conversations(use_case_id: str) -> int:
    """Every session with the use case, with its AgentCore Memory; found by the session records and audit records."""
    conversations = get_dynamodb_resource().Table(os.environ["CONVERSATION_TABLE"])
    records = _scan(conversations, FilterExpression=Attr("turnIndex").eq(-1) & Attr("useCaseId").eq(use_case_id),
                    ProjectionExpression="sessionId, userId")
    audit = _scan(get_dynamodb_resource().Table(os.environ["METRICS_TABLE"]),
                  FilterExpression=Attr("useCaseId").eq(use_case_id) & Attr("sessionId").exists(),
                  ProjectionExpression="sessionId, userId")
    sessions = {(r["sessionId"], r.get("userId", "")) for r in [*records, *audit] if r.get("sessionId")}
    memory = AgentCoreMemoryStore()
    for session_id, user_id in sorted(sessions):
        ConversationStore(session_id).clear()
        if user_id:
            memory.erase_session(session_id, user_id)
    return len(sessions)


def _ingestion_records(use_case_id: str) -> list[dict]:
    table = get_dynamodb_resource().Table(os.environ["INGESTION_TABLE"])
    return _scan(table, FilterExpression=Attr("s3Key").begins_with(f"documents/{use_case_id}/"),
                 ProjectionExpression="documentId, #s", ExpressionAttributeNames={"#s": "status"})


@tracer.capture_method
def delete_ingestion_records(use_case_id: str, time_left_ms) -> int:
    """Wait for ingestion to remove every document, then delete their records.

    Raises _OutOfTime if it hasn't by the time this invocation is nearly over.
    """
    while True:
        records = _ingestion_records(use_case_id)
        waiting = [r for r in records if r.get("status") not in REMOVED]
        if not waiting:
            break
        if time_left_ms() < RESERVE_MS:
            raise _OutOfTime(f"{len(waiting)} documents still being removed")
        time.sleep(10)
    table = get_dynamodb_resource().Table(os.environ["INGESTION_TABLE"])
    with table.batch_writer() as batch:
        for record in records:
            batch.delete_item(Key={"documentId": record["documentId"]})
    return len(records)


@tracer.capture_method
def run(deletion_id: str, time_left_ms) -> dict:
    registry = _registry()
    record = from_dynamodb(registry.get_item(Key={"useCaseId": deletion_id}).get("Item") or {})
    if record.get("status") != RUNNING:
        logger.info("deletion_not_running", extra=dict(deletion_id=deletion_id, status=record.get("status")))
        return {"status": record.get("status")}
    use_case_id, index, backend = record["deletedUseCaseId"], record["index"], record["backend"]
    logger.append_keys(use_case_id=use_case_id, deletion_id=deletion_id)
    registry.update_item(Key={"useCaseId": deletion_id}, UpdateExpression="ADD invocations :one",
                         ExpressionAttributeValues={":one": 1})
    if record.get("invocations", 0) >= MAX_INVOCATIONS:
        return _fail(deletion_id, "Gave up waiting for ingestion to remove the documents")
    done = set(record.get("done", []))
    try:
        if "index" not in done:
            removed, shared = delete_index(use_case_id, index, backend)
            _record_step(deletion_id, "index", removed, indexShared=shared)
        if "documents" not in done:
            _record_step(deletion_id, "documents", delete_documents(use_case_id))
        if "correctionFiles" not in done:
            _record_step(deletion_id, "correctionFiles", delete_correction_files(use_case_id))
        if "evaluation" not in done:
            _record_step(deletion_id, "evaluation", delete_evaluation_files(use_case_id))
        if "cache" not in done:
            _record_step(deletion_id, "cache", delete_cache(use_case_id))
        if "conversations" not in done:
            _record_step(deletion_id, "conversations", delete_conversations(use_case_id))
        if "ingestion" not in done:
            _record_step(deletion_id, "ingestion", delete_ingestion_records(use_case_id, time_left_ms))
        if "registry" not in done:
            registry.delete_item(Key={"useCaseId": use_case_id}, ConditionExpression="deletionId = :d",
                                 ExpressionAttributeValues={":d": deletion_id})
            _record_step(deletion_id, "registry", status=COMPLETE, completedAt=_now())
    except _OutOfTime as exc:
        logger.info("deletion_continues", extra=dict(reason=str(exc)))
        get_lambda_client().invoke(FunctionName=os.environ["AWS_LAMBDA_FUNCTION_NAME"], InvocationType="Event",
                                   Payload=json.dumps({"deletionId": deletion_id}).encode())
        return {"status": RUNNING}
    except Exception as exc:
        logger.exception("deletion_failed")
        return _fail(deletion_id, str(exc)[:500])
    logger.info("use_case_deleted")
    metrics.add_metric("UseCaseDeleted", MetricUnit.Count, 1)
    return {"status": COMPLETE}


def _fail(deletion_id: str, reason: str) -> dict:
    _registry().update_item(Key={"useCaseId": deletion_id}, UpdateExpression="SET #s = :s, #e = :e, completedAt = :t",
                            ExpressionAttributeNames={"#s": "status", "#e": "error"},
                            ExpressionAttributeValues={":s": FAILED, ":e": reason, ":t": _now()})
    metrics.add_metric("UseCaseDeletionFailed", MetricUnit.Count, 1)
    return {"status": FAILED, "error": reason}


# ── Handler ──────────────────────────────────────────────────────────────────

@tracer.capture_lambda_handler
@logger.inject_lambda_context
@metrics.log_metrics(capture_cold_start_metric=True)
def handler(event: dict, context: LambdaContext) -> dict:
    if "deletionId" in event:
        return run(event["deletionId"], context.get_remaining_time_in_millis)

    refused = require_role(event, ADMIN)
    if refused:
        return refused
    use_case_id = (event.get("pathParameters") or {}).get("useCaseId", "")
    logger.append_keys(use_case_id=use_case_id)
    try:
        if event.get("httpMethod") == "POST":
            return start_deletion(use_case_id, caller_id(event), caller_name(event))
        return success({"deletions": [_public(d) for d in _deletions(use_case_id)]})
    except Exception:
        logger.exception("deletion_request_error")
        return internal_error(event, "Failed to delete the use case")

