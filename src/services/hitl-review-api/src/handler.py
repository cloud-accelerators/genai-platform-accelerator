"""
HITL Review API Lambda — REST endpoints for human reviewers.

  GET  /hitl              — list PENDING items
  GET  /hitl/{reviewId}   — get a single item
  PUT  /hitl/{reviewId}   — approve or reject

Only reviewers (reviewerGroups) and administrators may use these routes, and no
one, administrators included, may decide a review of their own question (ADR-023).

A decision is also shown in the asker's conversation: the answer that waited
for review becomes the approved answer, or says it couldn't be confirmed, with
the reviewer's notes, so a chat app can show it when the asker looks again.

An approved answer is added to the knowledge base only if the reviewer gives a
general version of the question (knowledgeQuestion). Other users can be shown
both, so neither the question nor the answer may hold the personal data below.
The asker's own question is never added.

The answer is saved for the feedback loop only once the approval has gone
through, so a decision that fails and is tried again never adds one. While the
review's workflow is waiting, the decision carries the correction and the
workflow saves it (SaveCorrection). After the review window, or for a review
with no workflow, this Lambda saves it once the decision is recorded.
"""

import json
import os
import sys
from datetime import UTC, datetime

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../shared/src"))
from aws_lambda_powertools.metrics import MetricUnit
from aws_lambda_powertools.utilities.typing import LambdaContext
from boto3.dynamodb.conditions import Attr
from botocore.exceptions import ClientError
from utils import (
    REVIEW_APPROVED,
    REVIEW_REJECTED,
    REVIEWER,
    ConversationStore,
    caller_id,
    error,
    find_pii,
    get_dynamodb_resource,
    get_s3_client,
    get_sfn_client,
    internal_error,
    json_body,
    logger,
    metrics,
    require_role,
    success,
    tracer,
)

# How long after a review is created its workflow may still be saving the task token
_TOKEN_WAIT_SECONDS = 300

# Far above any real answer or note; a corrected answer is indexed for later
# questions, so a much longer one is a mistake
MAX_CORRECTED_ANSWER_CHARS = 20_000
MAX_KNOWLEDGE_QUESTION_CHARS = 1_000

# Comprehend's types that general questions need: it calls even "nine" a date or time
ALLOWED_IN_QUESTION = {"DATE_TIME", "URL"}
# Never allowed in an answer that's added. Names, emails, phone numbers and
# addresses are, as answers often give contact details: the reviewer checks those
REFUSED_IN_ANSWER = {
    "AWS_ACCESS_KEY", "AWS_SECRET_KEY", "BANK_ACCOUNT_NUMBER", "BANK_ROUTING", "CA_HEALTH_NUMBER",
    "CA_SOCIAL_INSURANCE_NUMBER", "CREDIT_DEBIT_CVV", "CREDIT_DEBIT_EXPIRY", "CREDIT_DEBIT_NUMBER", "DRIVER_ID",
    "INTERNATIONAL_BANK_ACCOUNT_NUMBER", "IN_AADHAAR", "IN_NREGA", "IN_PERMANENT_ACCOUNT_NUMBER",
    "IN_VOTER_NUMBER", "PASSPORT_NUMBER", "PASSWORD", "PIN", "SSN", "UK_NATIONAL_HEALTH_SERVICE_NUMBER",
    "UK_NATIONAL_INSURANCE_NUMBER", "UK_UNIQUE_TAXPAYER_REFERENCE_NUMBER",
    "US_INDIVIDUAL_TAX_IDENTIFICATION_NUMBER",
}
# Comprehend's less certain matches are often ordinary words
MIN_PII_SCORE = 0.5
MAX_REVIEWER_NOTES_CHARS = 5_000


@tracer.capture_method
def _show_in_conversation(item: dict, status: str, answer: str, notes: str) -> None:
    """Show the decision in the asker's conversation.

    It never undoes the decision: a conversation that's gone (expired, erased,
    or a question asked without one) just has nothing to show it in.
    """
    session_id, request_id = item.get("sessionId"), item.get("requestId")
    if not session_id or not request_id:
        return
    try:
        shown = ConversationStore(session_id).record_review(request_id, status, answer, notes)
        logger.info("review_shown_in_conversation", extra=dict(shown=shown))
    except Exception:
        logger.exception("review_not_shown_in_conversation")
        metrics.add_metric("HITLConversationUpdateFailed", MetricUnit.Count, 1)


def _age_seconds(item: dict) -> float:
    """Seconds since the review was created; infinite if unknown, so it's never held."""
    try:
        return (datetime.now(UTC) - datetime.fromisoformat(item["createdAt"])).total_seconds()
    except (KeyError, ValueError):
        return float("inf")


def _release(table, review_id: str, claimed_status: str) -> bool:
    """Put a claimed review back to PENDING so the decision can be made again.

    Returns False if it couldn't: the review then stays claimed, with nothing
    sent to its workflow and no answer saved for the knowledge base.
    """
    try:
        _put_back(table, review_id, claimed_status)
        return True
    except Exception:
        logger.exception("hitl_review_not_released", extra=dict(review_id=review_id))
        metrics.add_metric("HITLReleaseFailed", MetricUnit.Count, 1)
        return False


def _not_released() -> dict:
    return error("The review could not be completed or put back, so no one can decide it now. Nothing was "
                 "sent to the user or added to the knowledge base. An administrator can put it back to PENDING.",
                 500)


def _put_back(table, review_id: str, claimed_status: str) -> None:
    table.update_item(
        Key={"reviewId": review_id},
        UpdateExpression=(
            "SET #s = :pending, updatedAt = :now "
            "REMOVE reviewedBy, reviewedAt, reviewerNotes, correctedAnswer, knowledgeQuestion"
        ),
        ExpressionAttributeNames={"#s": "status"},
        ExpressionAttributeValues={":pending": "PENDING", ":now": datetime.now(UTC).isoformat()},
        ConditionExpression=Attr("status").eq(claimed_status),
    )


@tracer.capture_method(capture_response=False)
def _save_correction(correction: dict) -> None:
    """Save an approved answer for the feedback loop, when no workflow will save it.

    Only once the decision is recorded and nothing can resume: if this fails the
    review is put back, and deciding again writes the same file.
    """
    get_s3_client().put_object(
        Bucket=os.environ["FEEDBACK_BUCKET"],
        Key=f"corrections/{correction['reviewId']}.json",
        Body=json.dumps(correction),
        ContentType="application/json",
    )
    logger.info("correction_written_to_s3", extra=dict(review_id=correction["reviewId"]))


@tracer.capture_method
def list_pending(table) -> dict:
    response = table.query(
        IndexName="byStatus",
        KeyConditionExpression="#s = :pending",
        ExpressionAttributeNames={"#s": "status"},
        ExpressionAttributeValues={":pending": "PENDING"},
        ScanIndexForward=False,
        Limit=50,
    )
    return success({"items": response.get("Items", []), "count": response.get("Count", 0)})


@tracer.capture_method
def get_item(table, review_id: str) -> dict:
    item = table.get_item(Key={"reviewId": review_id}).get("Item")
    return success(item) if item else error("Review item not found", 404)


@tracer.capture_method
@tracer.capture_method(capture_response=False)
def _knowledge_problem(question: str, answer: str) -> dict | None:
    """A refusal if the question or answer can't be added to the knowledge base, or None.

    Names only the types of personal data found, never the text. If Comprehend
    can't check them, nothing is added.
    """
    def types(text: str) -> set[str]:
        return {e["Type"] for e in find_pii(text) if e.get("Score", 1) >= MIN_PII_SCORE}

    try:
        in_question = types(question) - ALLOWED_IN_QUESTION
        in_answer   = types(answer) & REFUSED_IN_ANSWER
    except Exception as exc:
        # Only the error's type: its message can include the text
        logger.error("knowledge_check_failed", extra=dict(error_type=type(exc).__name__))
        metrics.add_metric("KnowledgeCheckFailed", MetricUnit.Count, 1)
        return error("The question and answer couldn't be checked for personal details, so nothing was decided. "
                     "Try again, or approve without adding the answer to the knowledge base.", 503)
    for name, found in (("knowledgeQuestion", in_question), ("The answer", in_answer)):
        if found:
            logger.info("knowledge_refused", extra=dict(field=name, types=sorted(found)))
            metrics.add_metric("KnowledgeRefused", MetricUnit.Count, 1)
            return error(f"{name} can't be added to the knowledge base because it may contain personal details "
                         f"({', '.join(sorted(found))}). Nothing was decided. Remove them, or approve without "
                         "adding the answer.", 400)
    return None


def submit_correction(table, review_id: str, body: dict, reviewer_id: str) -> dict:
    action = body.get("action")
    if action not in ("approve", "reject"):
        return error("action must be 'approve' or 'reject'", 400)
    for name, most in (("correctedAnswer", MAX_CORRECTED_ANSWER_CHARS), ("reviewerNotes", MAX_REVIEWER_NOTES_CHARS),
                       ("knowledgeQuestion", MAX_KNOWLEDGE_QUESTION_CHARS)):
        if body.get(name) is not None and not isinstance(body[name], str):
            return error(f"{name} must be a string", 400)
        if len(body.get(name) or "") > most:
            return error(f"{name} must be at most {most:,} characters", 400)

    # Blank is refused, not treated as "don't add": the reviewer meant to add it
    knowledge_question = (body.get("knowledgeQuestion") or "").strip()
    if body.get("knowledgeQuestion") is not None and not knowledge_question:
        return error("knowledgeQuestion can't be blank. Leave it out to approve without adding the answer to "
                     "the knowledge base.", 400)
    if action == "reject":
        knowledge_question = ""

    # The asker can't decide their own review. A review with no userId never matches.
    review = table.get_item(Key={"reviewId": review_id}).get("Item", {})
    asker  = review.get("userId")
    if asker and asker == reviewer_id:
        logger.warning("hitl_self_review_refused", extra=dict(review_id=review_id, reviewer=reviewer_id))
        metrics.add_metric("HITLSelfReviewRefused", MetricUnit.Count, 1)
        return error("You can't decide a review of your own question. Another reviewer must decide it.", 403)

    # Checked before anything is decided, so a refused reviewer can try again
    if knowledge_question and review.get("status") == "PENDING":
        refused = _knowledge_problem(
            knowledge_question, (body.get("correctedAnswer") or "").strip() or review.get("draftAnswer") or "")
        if refused:
            return refused

    now        = datetime.now(UTC).isoformat()
    new_status = "APPROVED" if action == "approve" else "REJECTED"
    conversation_status = REVIEW_APPROVED if action == "approve" else REVIEW_REJECTED
    notes = body.get("reviewerNotes", "") or ""

    table.update_item(
        Key={"reviewId": review_id},
        UpdateExpression=(
            "SET #s = :status, reviewedBy = :reviewer, reviewedAt = :now, "
            "reviewerNotes = :notes, correctedAnswer = :answer, updatedAt = :now"
            + (", knowledgeQuestion = :question" if knowledge_question else "")
        ),
        ExpressionAttributeNames={"#s": "status"},
        ExpressionAttributeValues={
            ":status":   new_status,
            ":reviewer": reviewer_id,
            ":now":      now,
            ":notes":    body.get("reviewerNotes", ""),
            ":answer":   body.get("correctedAnswer", ""),
            **({":question": knowledge_question} if knowledge_question else {}),
        },
        ConditionExpression=Attr("status").eq("PENDING"),
    )

    # The conditional update above claims the review, so two reviewers can't both
    # decide it. If anything after it fails, put the review back to PENDING so the
    # decision can be retried, rather than leaving it APPROVED with the workflow
    # waiting for a task token that never comes. Nothing is saved for the
    # knowledge base until the decision has gone through.
    try:
        item = table.get_item(Key={"reviewId": review_id}).get("Item", {})

        # The workflow saves its task token a moment after creating the review.
        # A decision made before then couldn't be delivered, so the workflow
        # would wait and time out: release the review and ask for a retry.
        # Long after creation there's no workflow to wait for (a review created
        # without one), so the decision is recorded without resuming anything.
        if not item.get("taskToken") and _age_seconds(item) < _TOKEN_WAIT_SECONDS:
            logger.warning("hitl_review_not_ready", extra=dict(review_id=review_id))
            if not _release(table, review_id, new_status):
                return _not_released()
            return error("This review isn't ready for a decision yet. Try again in a few seconds.", 409)

        # Approving without a corrected answer approves the draft as it is
        approved_answer = ""
        correction: dict | None = None
        if action == "approve":
            approved_answer = (body.get("correctedAnswer") or "").strip() or item.get("draftAnswer", "")
            if not approved_answer:
                if not _release(table, review_id, new_status):
                    return _not_released()
                return error("The draft answer is empty, so enter a corrected answer to approve.", 400)
            if approved_answer != body.get("correctedAnswer"):
                table.update_item(Key={"reviewId": review_id},
                                  UpdateExpression="SET correctedAnswer = :answer",
                                  ExpressionAttributeValues={":answer": approved_answer})
            if knowledge_question:
                # Only what indexing needs: never the asker's question or the reviewer's notes
                correction = {
                    "reviewId":          review_id,
                    "useCaseId":         item.get("useCaseId", ""),
                    "knowledgeQuestion": knowledge_question,
                    "correctedAnswer":   approved_answer,
                    "sources":           item.get("sources", []),
                }
            metrics.add_metric("HITLApprovals", MetricUnit.Count, 1)
        else:
            metrics.add_metric("HITLRejections", MetricUnit.Count, 1)

        # Resume the HITL SFN via the task token stored by the notifier step
        task_token = item.get("taskToken")
        if task_token:
            sfn = get_sfn_client()
            try:
                sfn.send_task_success(
                    taskToken=task_token,
                    output=json.dumps({
                        "action":          "approved" if action == "approve" else "rejected",
                        "correctedAnswer": approved_answer,
                        "sources":         item.get("sources", []),
                        "reviewerNotes":   body.get("reviewerNotes", ""),
                        # The workflow saves it once it has the decision
                        **({"correction": correction} if correction else {}),
                    }),
                )
                logger.info("sfn_task_token_sent",
                            extra=dict(review_id=review_id, action=action))
            except ClientError as exc:
                if exc.response["Error"]["Code"] not in ("TaskTimedOut", "TaskDoesNotExist"):
                    raise
                # The review window passed, so the workflow ended and the user
                # won't be told. The decision and any correction still stand.
                logger.warning("hitl_review_window_expired", extra=dict(review_id=review_id))
                if correction:
                    _save_correction(correction)
                metrics.add_metric("HITLDecidedAfterTimeout", MetricUnit.Count, 1)
                _show_in_conversation(item, conversation_status, approved_answer, notes)
                return success({"reviewId": review_id, "status": new_status,
                                "userNotified": False,
                                "note": "The review window had expired, so the user wasn't notified."})
        else:
            logger.warning("no_task_token_found",
                           extra=dict(review_id=review_id,
                                      hint="HITL SFN may not have been started for this item"))
            if correction:
                _save_correction(correction)

    except Exception:
        logger.exception("hitl_review_not_applied", extra=dict(review_id=review_id, action=action))
        if not _release(table, review_id, new_status):
            return _not_released()
        return error("The review could not be completed and nothing was applied. Try again.", 500)

    _show_in_conversation(item, conversation_status, approved_answer, notes)
    logger.info("hitl_review_submitted",
                extra=dict(review_id=review_id, action=action, reviewer=reviewer_id))
    return success({"reviewId": review_id, "status": new_status})


@tracer.capture_lambda_handler
@logger.inject_lambda_context
@metrics.log_metrics(capture_cold_start_metric=True)
def handler(event: dict, context: LambdaContext) -> dict:
    dynamodb    = get_dynamodb_resource()
    table       = dynamodb.Table(os.environ["HITL_TABLE"])
    http_method = event.get("httpMethod", "GET")
    path_params = event.get("pathParameters") or {}
    review_id   = path_params.get("reviewId")
    reviewer_id = caller_id(event, default="unknown")

    try:
        refused = require_role(event, REVIEWER)
        if refused:
            return refused
        if http_method == "GET" and not review_id:
            return list_pending(table)
        if http_method == "GET" and review_id:
            return get_item(table, review_id)
        if http_method == "PUT" and review_id:
            body, refused = json_body(event)
            if refused:
                return refused
            return submit_correction(table, review_id, body, reviewer_id)
        return error("Not found", 404)

    except ClientError as e:
        if e.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return error("This review item has already been processed.", 409)
        raise
    except Exception:
        logger.exception("hitl_api_unhandled_error")
        return internal_error(event)
