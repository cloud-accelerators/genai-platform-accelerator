"""
Feedback Loop Lambda — indexes approved human corrections into the use case's vector index.

Triggered via SQS (accelerator-feedback-queue) by S3 PutObject on the feedback
bucket prefix corrections/. Each correction is embedded and written through the
use case's vector store (its vectorStoreBackend, or else the deployment's) into
the index it retrieves from, so later queries can find the verified answer. The
HITL record is then marked RESOLVED.

A correction is indexed with the reviewer's general version of the question
(knowledgeQuestion). One without it, which can hold the asker's own question, is
never indexed, including when a use case moves to another index.

A correction is only added while its review is approved (APPROVED, or RESOLVED
once added) with the same general question and answer, and hasn't been removed.
So a file left by a decision that didn't go through, or by an earlier decision,
is never added. The review is marked RESOLVED only if it's still APPROVED.

With the bedrock-kb backend there's no index to write to, so the correction is
saved as a text document under the use case's documents/ prefix in the knowledge
bucket. The ingestion Lambda picks it up and syncs it into the Knowledge Base
like any other upload.
"""

import json
import os
import sys
from datetime import UTC, datetime

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../shared/src"))
from aws_lambda_powertools.metrics import MetricUnit
from aws_lambda_powertools.utilities.typing import LambdaContext
from botocore.exceptions import ClientError
from utils import (
    DOCUMENT,
    correction_document_id,
    correction_key,
    correction_source,
    get_dynamodb_resource,
    get_embedding,
    get_s3_client,
    get_vector_store,
    knowledge_index,
    logger,
    metrics,
    tracer,
    vector_store_backend,
)

# A review whose answer may be added: approved, or already added once (when its
# use case moves to another index, or the file is written again)
_ADDABLE = {"APPROVED", "RESOLVED"}


def _s3_records(event: dict) -> list[dict]:
    """Flatten S3 event records, unwrapping SQS messages whose body is an S3 notification.

    Direct S3 records (tests/manual invocations) pass through unchanged; the
    s3:TestEvent S3 sends when a notification is first configured is skipped.
    """
    records = []
    for record in event.get("Records", []):
        if "body" in record:
            records.extend(json.loads(record["body"]).get("Records", []))
        else:
            records.append(record)
    return [r for r in records if r.get("Event") != "s3:TestEvent"]


def _use_case(use_case_id: str | None) -> dict:
    """Return the use case's registry entry, or {} so the defaults apply."""
    if not use_case_id:
        return {}
    try:
        table = get_dynamodb_resource().Table(os.environ["USE_CASE_REGISTRY_TABLE"])
        return table.get_item(Key={"useCaseId": use_case_id}).get("Item", {})
    except Exception:
        logger.exception("registry_lookup_failed")
        return {}


@tracer.capture_lambda_handler
@logger.inject_lambda_context
@metrics.log_metrics(capture_cold_start_metric=True)
def handler(event: dict, context: LambdaContext) -> dict:
    s3       = get_s3_client()
    dynamodb = get_dynamodb_resource()
    processed = 0

    for record in _s3_records(event):
        bucket = record["s3"]["bucket"]["name"]
        key    = record["s3"]["object"]["key"]

        obj         = s3.get_object(Bucket=bucket, Key=key)
        correction  = json.loads(obj["Body"].read())
        review_id   = correction.get("reviewId")
        use_case_id = correction.get("useCaseId")
        if not use_case_id:
            # Every review comes from a use case; without one there's no index to add it to
            logger.warning("feedback_loop_skipped_no_use_case", extra={"review_id": review_id, "key": key})
            continue
        use_case    = _use_case(use_case_id)
        index_name  = knowledge_index(use_case, use_case_id)
        backend     = vector_store_backend(use_case)

        logger.append_keys(review_id=review_id, use_case_id=use_case_id)
        logger.info("feedback_loop_processing", extra={"index": index_name, "backend": backend})

        question = correction.get("knowledgeQuestion")
        if not question:
            logger.warning("correction_skipped_no_general_question")
            metrics.add_metric("CorrectionsSkipped", MetricUnit.Count, 1)
            continue
        corrected_answer = correction.get("correctedAnswer", "")
        refused = _not_addable(dynamodb, review_id, question, corrected_answer)
        if refused:
            # The reason only: the review's text never goes in the log
            logger.warning("correction_skipped_review_not_approved", extra={"reason": refused})
            metrics.add_metric("CorrectionsSkipped", MetricUnit.Count, 1)
            continue
        combined_text    = f"Q: {question}\nA: {corrected_answer}"
        doc_id           = correction_document_id(review_id)

        if backend == "bedrock-kb":
            # Outside a try: an S3 failure fails the message so SQS retries it
            _save_correction_document(s3, use_case_id, review_id, combined_text)
            metrics.add_metric("CorrectionsIndexed", MetricUnit.Count, 1)
            if not _mark_resolved(dynamodb, review_id):
                # Ingestion removes it from the Knowledge Base when S3 tells it about the deletion
                s3.delete_object(Bucket=os.environ["KNOWLEDGE_BUCKET"], Key=correction_key(use_case_id, review_id))
            processed += 1
            continue

        # Outside the try: a Bedrock failure fails the message so SQS retries it
        embedding = get_embedding(combined_text, DOCUMENT)

        try:
            store = get_vector_store(backend)
            # Writing it again (a retry, or the runbook's rename) replaces it: OpenSearch
            # Serverless chooses document IDs, so a second write would add a copy
            if store.delete_by_document(index_name, doc_id, chunk_keys=[doc_id]):
                store.wait_until_counted(index_name, doc_id, 0)
            store.index_chunk(index_name, doc_id, {
                "documentId":      doc_id,
                "useCaseId":       use_case_id or "",
                "text":            combined_text,
                "correctedAnswer": corrected_answer,
                "question":        question,
                # Named so an answer's sources say what it is; documentId ties it to the
                # review (S3 Vectors keeps only some fields, not reviewId)
                "source":          correction_source(question),
                "reviewId":        review_id or "",
                "title":           "Human-verified correction",
                "embedding":       embedding,
                "isCorrected":     True,
                "sources":         correction.get("sources", []),
                "ingestedAt":      datetime.now(UTC).isoformat(),
            })
            # Searchable before the review is resolved, so a later removal finds it
            store.wait_until_counted(index_name, doc_id, 1)
            logger.info("correction_indexed")
            metrics.add_metric("CorrectionsIndexed", MetricUnit.Count, 1)
        except Exception:
            logger.exception("correction_index_error")
            metrics.add_metric("CorrectionIndexErrors", MetricUnit.Count, 1)

        if not _mark_resolved(dynamodb, review_id):
            store = get_vector_store(backend)
            store.delete_by_document(index_name, doc_id, chunk_keys=[doc_id])
            store.wait_until_counted(index_name, doc_id, 0)
        processed += 1

    return {"processed": processed}


def _save_correction_document(s3, use_case_id: str, review_id: str, text: str) -> None:
    """Save a correction where ingestion syncs it into the Knowledge Base (bedrock-kb)."""
    key = correction_key(use_case_id, review_id)
    s3.put_object(Bucket=os.environ["KNOWLEDGE_BUCKET"], Key=key,
                  Body=text.encode(), ContentType="text/plain")
    logger.info("correction_saved_for_kb_sync", extra={"key": key})


def _not_addable(dynamodb, review_id: str | None, question: str, answer: str) -> str | None:
    """Why the correction mustn't be added, or None if its review approves it.

    A strongly consistent read, so a decision recorded a moment ago is seen.
    """
    if not review_id:
        return "no_review_id"
    review = dynamodb.Table(os.environ["HITL_TABLE"]).get_item(
        Key={"reviewId": review_id}, ConsistentRead=True).get("Item")
    if not review:
        return "review_not_found"
    if review.get("status") not in _ADDABLE:
        return "review_not_approved"
    if review.get("correctionDeletedAt"):
        return "correction_removed"
    if review.get("knowledgeQuestion") != question or review.get("correctedAnswer") != answer:
        return "review_decided_differently"
    return None


def _mark_resolved(dynamodb, review_id: str) -> bool:
    """Mark the review RESOLVED, or return False if it's no longer approved.

    It can change after the check only if a decision was put back to PENDING
    after all, and the caller then takes the answer out again.
    """
    try:
        dynamodb.Table(os.environ["HITL_TABLE"]).update_item(
            Key={"reviewId": review_id},
            UpdateExpression="SET #s = :resolved, updatedAt = :now",
            ConditionExpression="#s IN (:approved, :resolved)",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={
                ":approved": "APPROVED",
                ":resolved": "RESOLVED",
                ":now":      datetime.now(UTC).isoformat(),
            },
        )
    except ClientError as exc:
        if exc.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise
        logger.warning("correction_review_changed_after_check")
        metrics.add_metric("CorrectionReviewChanged", MetricUnit.Count, 1)
        return False
    return True
