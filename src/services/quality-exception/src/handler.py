"""
Quality Exception Lambda — first state of the HITL Step Functions workflow.

Called by the HITL SFN (WriteHitlRecord step). Writes the review item to
DynamoDB and returns the reviewId. The SFN then notifies experts and waits
for a human decision via the WAIT_FOR_TASK_TOKEN pattern.

Previous design wrote to SQS directly (hand-rolled state machine).
Now the SFN owns the notification and state-transition logic.
"""

import os
import sys
import uuid
from datetime import UTC, datetime

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../shared/src"))
from aws_lambda_powertools.metrics import MetricUnit
from aws_lambda_powertools.utilities.typing import LambdaContext
from utils import get_dynamodb_resource, logger, metrics, tracer


@tracer.capture_lambda_handler
@logger.inject_lambda_context
@metrics.log_metrics(capture_cold_start_metric=True)
def handler(event: dict, context: LambdaContext) -> dict:
    logger.append_keys(request_id=event.get("requestId", ""), use_case_id=event.get("useCaseId", ""))
    dynamodb  = get_dynamodb_resource()
    table     = dynamodb.Table(os.environ["HITL_TABLE"])
    review_id = str(uuid.uuid4())
    now       = datetime.now(UTC).isoformat()

    item = {
        "reviewId":       review_id,
        "requestId":      event.get("requestId"),
        # The conversation the answer belongs to, so the decision can be shown there
        "sessionId":      event.get("sessionId") or "",
        "userId":         event.get("userId"),
        "useCaseId":      event.get("useCaseId"),
        "query":          event.get("query"),
        "draftAnswer":    event.get("draftAnswer"),
        "judgeScore":     event.get("judgeScore"),
        "judgeReasoning": event.get("judgeReasoning", ""),
        "sources":        event.get("sources", []),
        "status":         "PENDING",
        "createdAt":      now,
        "updatedAt":      now,
    }

    table.put_item(Item=item)

    logger.info("hitl_record_created",
                extra=dict(review_id=review_id, judge_score=event.get("judgeScore")))
    metrics.add_metric("HitlEscalationCount", MetricUnit.Count, 1)

    return {"reviewId": review_id, "status": "PENDING"}
