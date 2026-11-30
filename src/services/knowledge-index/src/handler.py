"""
Knowledge Index Lambda — moves a use case's documents when its index changes, and finds orphaned indexes.

Two jobs, neither behind an API route:

{"move": {"useCaseId", "fromIndex", "fromBackend", "toIndex", "toBackend"}}
    Invoked asynchronously by the registry after a use case's knowledgeIndexName
    or vectorStoreBackend changes, so its documents and reviewed answers follow
    it rather than staying behind in an index nothing searches. It:

    1. clears the old index: deletes it when no other use case uses it, or else
       removes only this use case's documents' passages and reviewed answers from
       it. A Knowledge Base use case's old "index" is a label in each document's
       metadata file: moving within the Knowledge Base relabels them on
       re-ingestion; moving out of it deletes the metadata files (and the saved
       reviewed answers, which are replayed below) and starts a sync
    2. sends every document under documents/<useCaseId>/ back to ingestion,
       which indexes it where the use case now points
    3. replays the use case's reviewed answers (approved, and not taken out of
       use) through the feedback loop, which writes them to the new index

{"checkOrphans": true}
    Run daily. Lists the indexes in the deployment's S3 Vectors bucket and
    OpenSearch Serverless collection, and reports any that no registered use case
    uses: left behind by an index change before moves existed, by documents
    uploaded to a folder no use case is registered for, or by a deletion that
    failed. The default index and the Knowledge Base's own index aren't reported.
    Publishes OrphanedIndexes and emails the alert topic, every day while any
    is left, naming each with the command to delete it.
"""

import json
import os
import sys
from urllib.parse import quote_plus

import boto3
from botocore.exceptions import ClientError

sys.path.insert(0, "/opt/python")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../shared/src"))

from aws_lambda_powertools.metrics import MetricUnit, single_metric
from aws_lambda_powertools.utilities.typing import LambdaContext
from boto3.dynamodb.conditions import Attr
from utils import (
    DEFAULT_KNOWLEDGE_INDEX,
    correction_document_id,
    get_dynamodb_resource,
    get_s3_client,
    get_sns_client,
    get_vector_store,
    knowledge_index,
    logger,
    metrics,
    registered_use_cases,
    tracer,
    use_cases_on_index,
    use_cases_with_other_access,
    vector_store_backend,
)

BKB = "bedrock-kb"
BKB_METADATA_SUFFIX = ".metadata.json"
# SQS takes at most 10 messages per batch
SQS_BATCH = 10

_sqs = None


def _get_sqs():
    global _sqs
    if _sqs is None:
        _sqs = boto3.client("sqs")
    return _sqs


# ── Moving a use case's documents ────────────────────────────────────────────

def _folder(use_case_id: str) -> str:
    return f"documents/{use_case_id}/"


def _objects(prefix: str) -> list[str]:
    """Every object key under the prefix in the knowledge bucket."""
    keys: list[str] = []
    for page in get_s3_client().get_paginator("list_objects_v2").paginate(
            Bucket=os.environ["KNOWLEDGE_BUCKET"], Prefix=prefix):
        keys += [o["Key"] for o in page.get("Contents", [])]
    return keys


def _is_saved_correction(use_case_id: str, key: str) -> bool:
    """A reviewed answer the feedback loop saved as a document for a Knowledge Base."""
    return key.startswith(f"{_folder(use_case_id)}corrections/")


def _send(queue_url: str, bodies: list[dict]) -> int:
    """Send each body as its own SQS message, in batches; returns how many were sent."""
    sent = 0
    for start in range(0, len(bodies), SQS_BATCH):
        batch = bodies[start:start + SQS_BATCH]
        response = _get_sqs().send_message_batch(QueueUrl=queue_url, Entries=[
            {"Id": str(i), "MessageBody": json.dumps(body)} for i, body in enumerate(batch)])
        if response.get("Failed"):
            raise RuntimeError(f"SQS refused {len(response['Failed'])} messages: {response['Failed'][0]}")
        sent += len(batch)
    return sent


def _s3_event(event_name: str, bucket: str, key: str) -> dict:
    """An S3 event notification for one object, as S3 sends it through SQS."""
    return {"Records": [{"eventSource": "aws:s3", "eventName": event_name,
                         "s3": {"bucket": {"name": bucket}, "object": {"key": key}}}]}


def _reviewed_answers(use_case_id: str) -> list[str]:
    """Review IDs of the use case's approved answers that are still in use, by their saved correction."""
    table = get_dynamodb_resource().Table(os.environ["HITL_TABLE"])
    scan = {"FilterExpression": Attr("useCaseId").eq(use_case_id) & Attr("status").eq("RESOLVED")
            & Attr("correctionDeletedAt").not_exists(),
            "ProjectionExpression": "reviewId"}
    ids: list[str] = []
    while True:
        page = table.scan(**scan)
        ids += [i["reviewId"] for i in page.get("Items", [])]
        if "LastEvaluatedKey" not in page:
            break
        scan["ExclusiveStartKey"] = page["LastEvaluatedKey"]
    s3, bucket, saved = get_s3_client(), os.environ["FEEDBACK_BUCKET"], []
    for review_id in ids:
        try:
            s3.head_object(Bucket=bucket, Key=f"corrections/{review_id}.json")
            saved.append(review_id)
        except ClientError:
            continue
    return saved


def _ingested_here(use_case_id: str, index: str, backend: str) -> list[dict]:
    """The ingestion records of the use case's documents whose passages are in this index."""
    table = get_dynamodb_resource().Table(os.environ["INGESTION_TABLE"])
    scan = {"FilterExpression": Attr("s3Key").begins_with(_folder(use_case_id))
            & Attr("indexName").eq(index) & Attr("vectorBackend").eq(backend)}
    items: list[dict] = []
    while True:
        page = table.scan(**scan)
        items += page.get("Items", [])
        if "LastEvaluatedKey" not in page:
            return items
        scan["ExclusiveStartKey"] = page["LastEvaluatedKey"]


@tracer.capture_method
def clear_old_index(use_case_id: str, index: str, backend: str, new_backend: str,
                    reviews: list[str]) -> dict:
    """Take the use case's data out of the index it used to use."""
    if backend == BKB:
        if new_backend == BKB:
            # Re-ingestion rewrites each document's metadata file with the new label
            return {"oldIndex": "relabelled"}
        return _leave_knowledge_base(use_case_id)
    store = get_vector_store(backend)
    sharing = use_cases_on_index(registered_use_cases(), index, backend, exclude=use_case_id)
    if not sharing:
        return {"oldIndex": "deleted" if store.delete_index(index) else "not found"}
    removed = sum(store.delete_by_document(index, record["documentId"], chunk_keys=record.get("chunkKeys") or None)
                  for record in _ingested_here(use_case_id, index, backend))
    removed += sum(store.delete_by_document(index, correction_document_id(r)) for r in reviews)
    logger.info("move_old_index_shared", extra=dict(index=index, shared_with=sharing, removed=removed))
    return {"oldIndex": "kept", "sharedWith": sharing, "passagesRemoved": removed}


def _leave_knowledge_base(use_case_id: str) -> dict:
    """Delete the use case's metadata files and saved reviewed answers, then sync the Knowledge Base."""
    s3, bucket = get_s3_client(), os.environ["KNOWLEDGE_BUCKET"]
    gone = [k for k in _objects(_folder(use_case_id))
            if k.endswith(BKB_METADATA_SUFFIX) or _is_saved_correction(use_case_id, k)]
    for start in range(0, len(gone), 1000):
        s3.delete_objects(Bucket=bucket, Delete={"Objects": [{"Key": k} for k in gone[start:start + 1000]],
                                                 "Quiet": True})
    kb_id, ds_id = os.environ.get("BEDROCK_KB_ID"), os.environ.get("BEDROCK_KB_DATA_SOURCE_ID")
    synced = False
    if kb_id and ds_id:
        try:
            boto3.client("bedrock-agent").start_ingestion_job(knowledgeBaseId=kb_id, dataSourceId=ds_id)
            synced = True
        except ClientError as exc:
            # A sync already running may have started before the deletes; the next one finishes the job
            logger.warning("move_kb_sync_not_started", extra=dict(error=exc.response["Error"]["Code"]))
    return {"oldIndex": "left Knowledge Base", "filesDeleted": len(gone), "syncStarted": synced}


@tracer.capture_method
def move(job: dict) -> dict:
    use_case_id = job["useCaseId"]
    old_index, old_backend = job["fromIndex"], job["fromBackend"]
    new_backend = job["toBackend"]
    logger.append_keys(use_case_id=use_case_id)
    logger.info("move_start", extra=job)

    reviews = _reviewed_answers(use_case_id)
    result = clear_old_index(use_case_id, old_index, old_backend, new_backend, reviews)

    # Saved reviewed answers are Knowledge Base documents: only re-ingested when it stays the backend
    keys = [k for k in _objects(_folder(use_case_id)) if not k.endswith(BKB_METADATA_SUFFIX)
            and (new_backend == BKB or not _is_saved_correction(use_case_id, k))]
    knowledge_bucket = os.environ["KNOWLEDGE_BUCKET"]
    result["documentsQueued"] = _send(os.environ["INGESTION_QUEUE_URL"], [
        _s3_event("ObjectCreated:Put", knowledge_bucket, quote_plus(k, safe="/")) for k in keys])

    # Within the Knowledge Base the saved answers moved with the documents above
    replay = [] if old_backend == BKB and new_backend == BKB else reviews
    result["reviewedAnswersQueued"] = _send(os.environ["FEEDBACK_QUEUE_URL"], [
        _s3_event("ObjectCreated:Put", os.environ["FEEDBACK_BUCKET"], f"corrections/{r}.json") for r in replay])

    logger.info("move_queued", extra=result)
    metrics.add_metric("KnowledgeIndexMoved", MetricUnit.Count, 1)
    return {"useCaseId": use_case_id, **job, **result}


# ── Orphaned indexes ─────────────────────────────────────────────────────────

def _stores() -> dict:
    """The deployment's vector stores that hold indexes: S3 Vectors and OpenSearch Serverless, when created."""
    stores = {}
    if os.environ.get("S3_VECTOR_BUCKET_NAME"):
        stores["s3vectors"] = get_vector_store("s3vectors")
    if os.environ.get("OPENSEARCH_ENDPOINT"):
        stores["opensearch"] = get_vector_store("opensearch")
    return stores


@tracer.capture_method
def find_orphans() -> list[dict]:
    """Indexes no registered use case uses, in each store, leaving out the default and Knowledge Base ones."""
    # Every registered use case's index counts, one being deleted included: its deletion removes it
    in_use = {(knowledge_index(u, u["useCaseId"]), vector_store_backend(u)) for u in registered_use_cases()}
    kept = {os.environ.get("DEFAULT_INDEX", DEFAULT_KNOWLEDGE_INDEX), f"{os.environ['RESOURCE_PREFIX']}-bedrock-kb"}
    orphans = []
    for backend, store in _stores().items():
        for index in store.list_indexes():
            if index not in kept and (index, backend) not in in_use:
                orphans.append({"index": index, "backend": backend})
    return orphans


def _how_to_delete(orphan: dict) -> str:
    if orphan["backend"] == "s3vectors":
        return (f"aws s3vectors delete-index --vector-bucket-name {os.environ['S3_VECTOR_BUCKET_NAME']} "
                f"--index-name {orphan['index']}")
    return f"DELETE /{orphan['index']} on the OpenSearch Serverless collection"


def orphan_email(orphans: list[dict]) -> tuple[str, str]:
    prefix = os.environ["RESOURCE_PREFIX"]
    lines = "\n".join(f"- {o['index']} ({o['backend']})\n  {_how_to_delete(o)}" for o in orphans)
    body = "\n\n".join([
        "These knowledge indexes aren't used by any registered use case. Their passages are still stored, "
        "and any use case set to one of these index names would search them.",
        lines,
        "What to do: if a use case should use one, set it as that use case's index name (knowledgeIndexName). "
        "If documents were uploaded to a folder no use case is registered for, register the use case or delete "
        "the folder. Otherwise delete the index with the command shown. See docs/guides/building-use-cases.md "
        "(Knowledge indexes).",
    ])
    return f"[{prefix}] Knowledge indexes no use case uses"[:100], body


@tracer.capture_method
def find_index_access_problems() -> list[dict]:
    """Active use cases on the default index, or sharing one with a use case that different groups may ask.

    The registry API refuses both, but a use case a CDK stack registers doesn't
    go through it, and one registered before the rule keeps its settings.
    """
    use_cases = registered_use_cases()
    problems = []
    for use_case in sorted(use_cases, key=lambda u: u["useCaseId"]):
        if use_case.get("active") is not True or use_case.get("deletionId"):
            continue
        index = knowledge_index(use_case, use_case["useCaseId"])
        if index == knowledge_index():
            problems.append({"useCaseId": use_case["useCaseId"], "index": index, "reserved": True})
            continue
        others = use_cases_with_other_access(use_cases, use_case)
        if others:
            problems.append({"useCaseId": use_case["useCaseId"], "index": index, "differentGroups": others})
    return problems


def index_access_email(problems: list[dict]) -> tuple[str, str]:
    prefix = os.environ["RESOURCE_PREFIX"]
    lines = "\n".join(
        f"- {p['useCaseId']} uses {p['index']}, " + (
            "which is reserved for questions that name no use case" if p.get("reserved")
            else f"as {', '.join(p['differentGroups'])} does, which different groups may ask")
        for p in problems)
    body = "\n\n".join([
        "These use cases' index settings may let people read documents meant for others. The registry API "
        "refuses these settings, but these were made by a CDK stack, or before the rule.",
        lines,
        "What to do: give each use case an index of its own (knowledgeIndexName), which moves its documents, "
        "or give the ones that share an index the same allowedGroups. See docs/guides/building-use-cases.md "
        "(Knowledge indexes).",
    ])
    return f"[{prefix}] Use cases sharing documents with other groups"[:100], body


@tracer.capture_method
def check_index_access(notify: bool) -> list[dict]:
    problems = find_index_access_problems()
    if problems:
        logger.warning("index_access_problems", extra=dict(problems=problems))
        if notify:
            subject, body = index_access_email(problems)
            get_sns_client().publish(TopicArn=os.environ["ALERT_TOPIC_ARN"], Subject=subject, Message=body)
    return problems


@tracer.capture_method
def check_orphans(notify: bool) -> dict:
    # First, so a vector store that can't be listed doesn't stop it
    access_problems = check_index_access(notify)
    orphans = find_orphans()
    with single_metric("OrphanedIndexes", MetricUnit.Count, len(orphans),
                       namespace=os.environ.get("POWERTOOLS_METRICS_NAMESPACE", "GenAIAccelerator")):
        pass
    emailed = False
    if orphans and notify:
        subject, body = orphan_email(orphans)
        get_sns_client().publish(TopicArn=os.environ["ALERT_TOPIC_ARN"], Subject=subject, Message=body)
        emailed = True
    logger.info("orphan_check_done", extra=dict(orphans=orphans, emailed=emailed))
    return {"orphans": orphans, "emailed": emailed, "accessProblems": access_problems}


# ── Handler ──────────────────────────────────────────────────────────────────

@tracer.capture_lambda_handler
@logger.inject_lambda_context
@metrics.log_metrics(capture_cold_start_metric=True)
def handler(event: dict, context: LambdaContext) -> dict:
    if "move" in event:
        return move(event["move"])
    if event.get("checkOrphans"):
        return check_orphans(event.get("notify", True) is not False)
    raise ValueError("expected {\"move\": {...}} or {\"checkOrphans\": true}")
