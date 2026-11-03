"""
HITL Notifier Lambda — Step Functions task handler.

Called by the HITL Standard Workflow for two distinct steps:

  action=notify_expert
    Invoked with integrationPattern=WAIT_FOR_TASK_TOKEN. Stores the task token
    in the DynamoDB HITL table, emails the expert panel via SNS, then returns.
    The SFN pauses until hitl-review-api calls send_task_success/failure.

  action=notify_user
    Invoked after the expert decision has been received. Emails the original
    user their verified (or rejected) answer via SNS.

Legacy SQS Records path is preserved for backward compatibility / local testing.
"""

import os
import sys
from urllib.parse import urlencode

sys.path.insert(0, "/opt/python")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../shared/src"))

from aws_lambda_powertools.metrics import MetricUnit
from aws_lambda_powertools.utilities.typing import LambdaContext
from utils import get_dynamodb_resource, get_sns_client, logger, metrics, tracer

# Deployer's reviewer UI (config: hitlReviewUrl). Empty → emails carry the review ID only.
HITL_REVIEW_URL  = os.environ.get("HITL_REVIEW_URL", "")
EXPERT_TOPIC_ARN = os.environ.get("EXPERT_TOPIC_ARN", "")
USER_TOPIC_ARN   = os.environ.get("USER_TOPIC_ARN", "")
# How long the workflow waits for a decision (hitlTimeoutHours)
REVIEW_HOURS     = os.environ.get("HITL_TIMEOUT_HOURS", "24")


def _review_link(review_id: str) -> str:
    if not HITL_REVIEW_URL:
        return f"Review ID: {review_id}"
    separator = "&" if "?" in HITL_REVIEW_URL else "?"
    return f"Review URL: {HITL_REVIEW_URL}{separator}{urlencode({'reviewId': review_id})}"


def _format_expert_message(event: dict) -> str:
    return f"""A new question requires expert review.

Use Case:   {event.get('useCaseId', 'unknown')}
Question:   {event.get('query', '')}
Draft Answer (confidence {event.get('judgeScore', 0)}/5):
{event.get('draftAnswer', '')}

Judge reasoning: {event.get('judgeReasoning', '')}

{_review_link(event.get('reviewId', ''))}

Please approve it, with a corrected answer if the draft needs one, or reject it within {REVIEW_HOURS} hours.
"""


def _format_user_approved_message(review_id: str, use_case_id: str,
                                   corrected_answer: str, sources: list) -> str:
    sources_text = "\n".join(f"  - {s}" for s in sources) if sources else "  (none)"
    return f"""Your question has been reviewed by a subject matter expert.

Verified Answer:
{corrected_answer}

Sources:
{sources_text}

Reference: {review_id}
"""


def _format_user_rejected_message(review_id: str, reviewer_notes: str) -> str:
    return f"""Your question was reviewed by a subject matter expert.

Unfortunately the system was unable to provide a confident answer to your
question at this time. Please contact support or rephrase your question.

Reviewer notes: {reviewer_notes or 'No additional details provided.'}

Reference: {review_id}
"""


@tracer.capture_method
def _notify_expert(event: dict) -> dict:
    """Store task token in DDB and send expert SNS notification."""
    task_token = event["taskToken"]
    review_id  = event["reviewId"]

    # Persist the task token — hitl-review-api reads it to call send_task_success
    dynamodb = get_dynamodb_resource()
    table    = dynamodb.Table(os.environ["HITL_TABLE"])
    table.update_item(
        Key={"reviewId": review_id},
        UpdateExpression="SET taskToken = :token, useCaseId = :uc",
        ExpressionAttributeValues={
            ":token": task_token,
            ":uc":    event.get("useCaseId", "unknown"),
        },
    )

    if EXPERT_TOPIC_ARN:
        get_sns_client().publish(
            TopicArn=EXPERT_TOPIC_ARN,
            Subject=f"Expert review needed — {event.get('useCaseId', '?')}",
            Message=_format_expert_message(event),
        )
        logger.info("expert_notified", extra=dict(review_id=review_id))
        metrics.add_metric("ExpertNotificationsSent", MetricUnit.Count, 1)

    return {"status": "notified", "reviewId": review_id}


@tracer.capture_method
def _notify_user(event: dict) -> dict:
    """Send resolution notification to the original user."""
    review_id = event.get("reviewId", "")
    user_id   = event.get("userId", "")
    use_case  = event.get("useCaseId", "")
    decision  = event.get("decision", {})

    if not USER_TOPIC_ARN or not user_id:
        logger.info("user_notification_skipped",
                    extra=dict(reason="no topic or user_id", review_id=review_id))
        return {"status": "skipped"}

    sns     = get_sns_client()
    action  = decision.get("action", "rejected")

    if action == "approved":
        message = _format_user_approved_message(
            review_id=review_id,
            use_case_id=use_case,
            corrected_answer=decision.get("correctedAnswer", ""),
            sources=decision.get("sources", []),
        )
        subject = "Your question has been answered by an expert"
    else:
        message = _format_user_rejected_message(
            review_id=review_id,
            reviewer_notes=decision.get("reviewerNotes", ""),
        )
        subject = "Update on your question"

    sns.publish(
        TopicArn=USER_TOPIC_ARN,
        Subject=subject,
        Message=message,
        MessageAttributes={
            "userId": {"DataType": "String", "StringValue": user_id}
        },
    )
    logger.info("user_notified", extra=dict(review_id=review_id, action=action))
    metrics.add_metric("UserResolutionNotificationsSent", MetricUnit.Count, 1)
    return {"status": "user_notified"}


@tracer.capture_lambda_handler
@logger.inject_lambda_context
@metrics.log_metrics(capture_cold_start_metric=True)
def handler(event: dict, context: LambdaContext) -> dict:
    action = event.get("action")
    if action == "notify_expert":
        return _notify_expert(event)
    if action == "notify_user":
        return _notify_user(event)
    logger.warning("unknown_action", extra=dict(action=action))
    return {"status": "skipped", "reason": f"unknown action: {action}"}
