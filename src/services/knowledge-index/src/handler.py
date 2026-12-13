"""
Knowledge Index Lambda — moves and re-ingests use cases' documents when their index changes, and finds orphaned indexes.

Five jobs, none behind an API route:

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

{"plan": {"change": "backend", "fromBackend"}} or {"plan": {"change": "embeddingModel"}}
    Invoked by src/scripts/reingest_knowledge.py after a deploy that changed the
    deployment's vectorStoreBackend or embeddingModelId. Changes nothing: returns
    the jobs that ingest every affected use case's documents and reviewed answers
    again, which the script starts asynchronously, one invocation each.
    A backend change moves each use case with no vectorStoreBackend of its own
    from the old backend to the deployment's new one, keeping its index name.
    An embedding model change reindexes every index not in a Knowledge Base, which
    embeds documents itself.

{"reindex": {"index", "backend"}}
    Deletes the index, so its first new document creates it again at the new
    embedding model's vector size, then sends the documents and replays the
    reviewed answers of every use case on it, as a move does.

{"checkOrphans": true}
    Run daily. Lists the indexes in the deployment's S3 Vectors bucket and
    OpenSearch Serverless collection, and reports any that no registered use case
    uses: left behind by an index change before moves existed, by documents
    uploaded to a folder no use case is registered for, or by a deletion that
    failed. The Knowledge Base's own index isn't reported.
    Publishes OrphanedIndexes and emails the alert topic, every day while any
    is left, naming each with the command to delete it. Returns every index it
    found in each store too, as an OpenSearch Serverless collection can't be
    listed from outside the VPC.

{"deleteIndex": {"index", "backend"}}
    Deletes an orphaned index, from inside the VPC: an OpenSearch Serverless
    collection accepts requests only through its VPC endpoint, so this is how an
    operator deletes one of its indexes. Refuses an index a registered use case
    uses, and the Knowledge Base's own.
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
    correction_document_id,
    get_dynamodb_resource,
    get_s3_client,
    get_sns_client,
    get_vector_store,
    kb_data_source_id,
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
    if backend not in _stores():
        # Switching the deployment to or from OpenSearch Serverless removes the old store with its indexes
        return {"oldIndex": "store removed"}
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
    kb_id, ds_id = os.environ.get("BEDROCK_KB_ID"), kb_data_source_id()
    synced = False
    if kb_id and ds_id:
        try:
            boto3.client("bedrock-agent").start_ingestion_job(knowledgeBaseId=kb_id, dataSourceId=ds_id)
            synced = True
        except ClientError as exc:
            # A sync already running may have started before the deletes; the next one finishes the job
            logger.warning("move_kb_sync_not_started", extra=dict(error=exc.response["Error"]["Code"]))
    return {"oldIndex": "left Knowledge Base", "filesDeleted": len(gone), "syncStarted": synced}


def _documents(use_case_id: str, backend: str) -> list[str]:
    """The keys of the use case's documents that ingestion indexes in this backend."""
    # Saved reviewed answers are Knowledge Base documents: only re-ingested when it stays the backend
    return [k for k in _objects(_folder(use_case_id)) if not k.endswith(BKB_METADATA_SUFFIX)
            and (backend == BKB or not _is_saved_correction(use_case_id, k))]


def _queue_documents(use_case_id: str, backend: str) -> int:
    """Send each of the use case's documents to ingestion; returns how many were sent."""
    bucket = os.environ["KNOWLEDGE_BUCKET"]
    return _send(os.environ["INGESTION_QUEUE_URL"], [
        _s3_event("ObjectCreated:Put", bucket, quote_plus(k, safe="/")) for k in _documents(use_case_id, backend)])


def _replay(reviews: list[str]) -> int:
    """Send each reviewed answer to the feedback loop, which indexes it; returns how many were sent."""
    return _send(os.environ["FEEDBACK_QUEUE_URL"], [
        _s3_event("ObjectCreated:Put", os.environ["FEEDBACK_BUCKET"], f"corrections/{r}.json") for r in reviews])


@tracer.capture_method
def move(job: dict) -> dict:
    use_case_id = job["useCaseId"]
    old_index, old_backend = job["fromIndex"], job["fromBackend"]
    new_backend = job["toBackend"]
    logger.append_keys(use_case_id=use_case_id)
    logger.info("move_start", extra=job)

    reviews = _reviewed_answers(use_case_id)
    result = clear_old_index(use_case_id, old_index, old_backend, new_backend, reviews)

    result["documentsQueued"] = _queue_documents(use_case_id, new_backend)
    # Within the Knowledge Base the saved answers moved with the documents above
    result["reviewedAnswersQueued"] = _replay([] if old_backend == BKB and new_backend == BKB else reviews)

    logger.info("move_queued", extra=result)
    metrics.add_metric("KnowledgeIndexMoved", MetricUnit.Count, 1)
    return {"useCaseId": use_case_id, **job, **result}


# ── Re-ingesting after a deployment change ───────────────────────────────────

BACKEND_CHANGE = "backend"
EMBEDDING_MODEL_CHANGE = "embeddingModel"


def _reingested(use_cases: list[dict]) -> list[dict]:
    """The use cases whose documents are re-ingested: not those whose deletion for good has started."""
    return sorted((u for u in use_cases if not u.get("deletionId")), key=lambda u: str(u["useCaseId"]))


@tracer.capture_method
def plan(request: dict) -> dict:
    """The move or reindex jobs that ingest everything a deployment change affects again."""
    change = request.get("change")
    use_cases = _reingested(registered_use_cases())
    jobs: list[dict] = []
    if change == BACKEND_CHANGE:
        old, new = request.get("fromBackend"), vector_store_backend()
        if not old or old == new:
            raise ValueError(f"fromBackend must name the deployment's backend before the change, not {new}")
        for use_case in use_cases:
            if use_case.get("vectorStoreBackend"):
                continue
            use_case_id, index = str(use_case["useCaseId"]), knowledge_index(use_case, use_case["useCaseId"])
            jobs.append({"move": {"useCaseId": use_case_id, "fromIndex": index, "fromBackend": old,
                                  "toIndex": index, "toBackend": new},
                         "useCaseIds": [use_case_id],
                         "documents": len(_documents(use_case_id, new))})
    elif change == EMBEDDING_MODEL_CHANGE:
        indexes: dict[tuple[str, str], list[str]] = {}
        for use_case in use_cases:
            backend = vector_store_backend(use_case)
            if backend != BKB:
                key = (knowledge_index(use_case, use_case["useCaseId"]), backend)
                indexes.setdefault(key, []).append(str(use_case["useCaseId"]))
        for (index, backend), ids in sorted(indexes.items()):
            jobs.append({"reindex": {"index": index, "backend": backend},
                         "useCaseIds": ids,
                         "documents": sum(len(_documents(i, backend)) for i in ids)})
    else:
        raise ValueError(f"change must be {BACKEND_CHANGE!r} or {EMBEDDING_MODEL_CHANGE!r}")
    logger.info("reingestion_planned", extra=dict(change=change, jobs=len(jobs)))
    return {"change": change, "jobs": jobs}


@tracer.capture_method
def reindex(job: dict) -> dict:
    """Delete the index, then ingest the documents and reviewed answers of every use case on it again."""
    index, backend = job["index"], job["backend"]
    if backend == BKB:
        raise ValueError("A Knowledge Base embeds its documents itself: it has no index to rebuild here")
    logger.info("reindex_start", extra=job)
    use_case_ids = use_cases_on_index(registered_use_cases(), index, backend)
    store = get_vector_store(backend)
    deleted = store.delete_index(index)
    if deleted:
        store.wait_until_deleted(index)
    documents = sum(_queue_documents(i, backend) for i in use_case_ids)
    answers = sum(_replay(_reviewed_answers(i)) for i in use_case_ids)
    result = {**job, "useCaseIds": use_case_ids, "oldIndex": "deleted" if deleted else "not found",
              "documentsQueued": documents, "reviewedAnswersQueued": answers}
    logger.info("reindex_queued", extra=result)
    metrics.add_metric("KnowledgeIndexRebuilt", MetricUnit.Count, 1)
    return result


# ── Orphaned indexes ─────────────────────────────────────────────────────────

def _stores() -> dict:
    """The deployment's vector stores that hold indexes: S3 Vectors and OpenSearch Serverless, when created."""
    stores = {}
    if os.environ.get("S3_VECTOR_BUCKET_NAME"):
        stores["s3vectors"] = get_vector_store("s3vectors")
    if os.environ.get("OPENSEARCH_ENDPOINT"):
        stores["opensearch"] = get_vector_store("opensearch")
    return stores


def _kept_indexes() -> set[tuple[str, str]]:
    """(index, backend) of every registered use case, and the Knowledge Base's own index in each store."""
    # Every registered use case's index counts, one being deleted included: its deletion removes it
    in_use = {(knowledge_index(u, u["useCaseId"]), vector_store_backend(u)) for u in registered_use_cases()}
    kb_index = f"{os.environ['RESOURCE_PREFIX']}-bedrock-kb"
    return in_use | {(kb_index, backend) for backend in ("s3vectors", "opensearch")}


@tracer.capture_method
def list_indexes() -> dict[str, list[str]]:
    """Every index in each of the deployment's stores, by backend."""
    return {backend: sorted(store.list_indexes()) for backend, store in _stores().items()}


def find_orphans(indexes: dict[str, list[str]]) -> list[dict]:
    """Indexes no registered use case uses, in each store, leaving out the Knowledge Base's own."""
    kept = _kept_indexes()
    return [{"index": index, "backend": backend}
            for backend, names in indexes.items() for index in names if (index, backend) not in kept]


@tracer.capture_method
def delete_orphan(job: dict) -> dict:
    """Delete an index no registered use case uses."""
    index, backend = job["index"], job["backend"]
    stores = _stores()
    if backend not in stores:
        raise ValueError(f"This deployment has no {backend} store to delete {index} from")
    if (index, backend) in _kept_indexes():
        raise ValueError(f"{index} ({backend}) is used by a registered use case or the Knowledge Base: not deleted")
    result = {**job, "deleted": stores[backend].delete_index(index)}
    logger.info("orphaned_index_deleted", extra=result)
    return result


def _how_to_delete(orphan: dict) -> str:
    if orphan["backend"] == "s3vectors":
        return (f"aws s3vectors delete-index --vector-bucket-name {os.environ['S3_VECTOR_BUCKET_NAME']} "
                f"--index-name {orphan['index']}")
    # The collection accepts requests only through its VPC endpoint: this Lambda deletes it
    payload = json.dumps({"deleteIndex": orphan})
    return (f"aws lambda invoke --function-name {os.environ['AWS_LAMBDA_FUNCTION_NAME']} "
            f"--cli-binary-format raw-in-base64-out --payload '{payload}' deleted.json")


def orphan_email(orphans: list[dict]) -> tuple[str, str]:
    prefix = os.environ["RESOURCE_PREFIX"]
    lines = "\n".join(f"- {o['index']} ({o['backend']})\n  {_how_to_delete(o)}" for o in orphans)
    body = "\n\n".join([
        "These knowledge indexes aren't used by any registered use case. Their passages are still stored, "
        "and any use case set to one of these index names would search them.",
        lines,
        "What to do: if a use case should use one, set it as that use case's index name (knowledgeIndexName). "
        "If documents were uploaded to a folder no use case is registered for, register the use case or delete "
        "the folder. Otherwise delete the index with the command shown. See docs/guides/documents-and-knowledge-indexes.md "
        "(Knowledge indexes).",
    ])
    return f"[{prefix}] Knowledge indexes no use case uses"[:100], body


@tracer.capture_method
def find_index_access_problems() -> list[dict]:
    """Active use cases sharing an index with a use case that different groups may ask.

    The registry API refuses this, but a use case a CDK stack registers doesn't
    go through it, and one registered before the rule keeps its settings.
    """
    use_cases = registered_use_cases()
    problems = []
    for use_case in sorted(use_cases, key=lambda u: u["useCaseId"]):
        if use_case.get("active") is not True or use_case.get("deletionId"):
            continue
        index = knowledge_index(use_case, use_case["useCaseId"])
        others = use_cases_with_other_access(use_cases, use_case)
        if others:
            problems.append({"useCaseId": use_case["useCaseId"], "index": index, "differentGroups": others})
    return problems


def index_access_email(problems: list[dict]) -> tuple[str, str]:
    prefix = os.environ["RESOURCE_PREFIX"]
    lines = "\n".join(
        f"- {p['useCaseId']} uses {p['index']}, as {', '.join(p['differentGroups'])} does, "
        "which different groups may ask"
        for p in problems)
    body = "\n\n".join([
        "These use cases' index settings may let people read documents meant for others. The registry API "
        "refuses these settings, but these were made by a CDK stack, or before the rule.",
        lines,
        "What to do: give each use case an index of its own (knowledgeIndexName), which moves its documents, "
        "or give the ones that share an index the same allowedGroups. See docs/guides/documents-and-knowledge-indexes.md "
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
    indexes = list_indexes()
    orphans = find_orphans(indexes)
    with single_metric("OrphanedIndexes", MetricUnit.Count, len(orphans),
                       namespace=os.environ.get("POWERTOOLS_METRICS_NAMESPACE", "GenAIAccelerator")):
        pass
    emailed = False
    if orphans and notify:
        subject, body = orphan_email(orphans)
        get_sns_client().publish(TopicArn=os.environ["ALERT_TOPIC_ARN"], Subject=subject, Message=body)
        emailed = True
    logger.info("orphan_check_done", extra=dict(orphans=orphans, emailed=emailed))
    # Every index found too: an OpenSearch Serverless collection can't be listed from outside the VPC
    return {"orphans": orphans, "emailed": emailed, "accessProblems": access_problems, "indexes": indexes}


# ── Handler ──────────────────────────────────────────────────────────────────

@tracer.capture_lambda_handler
@logger.inject_lambda_context
@metrics.log_metrics(capture_cold_start_metric=True)
def handler(event: dict, context: LambdaContext) -> dict:
    if "move" in event:
        return move(event["move"])
    if "plan" in event:
        return plan(event["plan"])
    if "reindex" in event:
        return reindex(event["reindex"])
    if event.get("checkOrphans"):
        return check_orphans(event.get("notify", True) is not False)
    if "deleteIndex" in event:
        return delete_orphan(event["deleteIndex"])
    raise ValueError("expected {\"move\": {...}}, {\"plan\": {...}}, {\"reindex\": {...}}, "
                     "{\"checkOrphans\": true} or {\"deleteIndex\": {...}}")
