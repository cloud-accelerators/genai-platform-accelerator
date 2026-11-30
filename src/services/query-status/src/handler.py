"""
Query Status Lambda — GET /query/{requestId} for async agent results.

Polls accelerator-async-results DynamoDB for the result of an async agent
execution started by the runtime-router (strands or pipeline runtime).

Response shape:
  202  {"requestId": "...", "status": "RUNNING"}
  200  {"requestId": "...", "status": "COMPLETED", "answer": "...", "sources": [...], "judged": true,
        "judgeScore": 5, "guardrailIntervened": false}
       judged false and judgeScore null: the judge didn't score it (off for the use case, or the
       guardrail blocked it; guardrailIntervened true means the answer is the blocked message)
  200  {"requestId": "...", "status": "ESCALATED", "answer": "escalation message"}
  200  {"requestId": "...", "status": "FAILED",    "error":  "..."}
  404  if requestId not found, or it isn't the caller's own request
"""

import os
import sys

sys.path.insert(0, "/opt/python")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../../shared/src"))

from aws_lambda_powertools.metrics import MetricUnit
from aws_lambda_powertools.utilities.typing import LambdaContext
from utils import (
    caller_id,
    error,
    get_dynamodb_resource,
    internal_error,
    logger,
    metrics,
    require_platform_user,
    success,
    tracer,
)


@tracer.capture_lambda_handler
@logger.inject_lambda_context
@metrics.log_metrics(capture_cold_start_metric=True)
def handler(event: dict, context: LambdaContext) -> dict:
    path_params = event.get("pathParameters") or {}
    request_id  = path_params.get("requestId")

    if not request_id:
        return error("requestId path parameter is required", 400)

    refused = require_platform_user(event)
    if refused:
        return refused

    logger.append_keys(request_id=request_id)
    try:
        return _result(event, request_id)
    except Exception:
        logger.exception("query_status_error")
        return internal_error(event, "Failed to read the result", request_id)


def _result(event: dict, request_id: str) -> dict:
    table = get_dynamodb_resource().Table(os.environ["ASYNC_RESULTS_TABLE"])
    item  = table.get_item(Key={"requestId": request_id}).get("Item")

    # Only the caller who asked can read the answer. Someone else's request,
    # or a record without an owner (such as an idempotency entry), gets the same
    # 404 as one that doesn't exist, so request IDs can't be probed.
    if not item or not item.get("userId") or item["userId"] != caller_id(event):
        if item:
            logger.warning("query_status_not_owner")
            metrics.add_metric("AsyncPollNotOwner", MetricUnit.Count, 1)
        return error(f"Request '{request_id}' not found.", 404)

    status = item.get("status", "UNKNOWN")

    if status == "RUNNING":
        metrics.add_metric("AsyncPollRunning", MetricUnit.Count, 1)
        return success(
            {"requestId": request_id, "status": "RUNNING",
             "message": "Still processing — try again in a few seconds."},
            status_code=202,
        )

    metrics.add_metric("AsyncPollCompleted", MetricUnit.Count, 1)
    response = {
        "requestId":  request_id,
        "status":     status,
        "useCaseId":  item.get("useCaseId", ""),
        "sessionId":  item.get("sessionId", ""),
        "completedAt": item.get("completedAt", ""),
    }

    if status == "COMPLETED":
        response["answer"]     = item.get("answer", "")
        response["sources"]    = item.get("sources", [])
        # Results written before "judged" was recorded: judged when they have a score
        response["judgeScore"] = item.get("judgeScore")
        response["judged"]     = bool(item.get("judged", response["judgeScore"] is not None))
        response["cached"]     = False
        response["guardrailIntervened"] = bool(item.get("guardrailIntervened", False))
    elif status == "ESCALATED":
        response["answer"]    = item.get("answer", "")
        response["escalated"] = True
        response["estimatedResponseTime"] = "15 minutes"
    elif status == "FAILED":
        response["error"] = item.get("error", "Unknown error")

    return success(response)
