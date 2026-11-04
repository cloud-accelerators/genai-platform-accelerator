"""
Query Status Lambda — GET /query/{requestId} for async agent results.

Polls accelerator-async-results DynamoDB for the result of an async agent
execution started by the runtime-router (bedrock-agent, strands or pipeline runtime).

Response shape:
  202  {"requestId": "...", "status": "RUNNING"}
  200  {"requestId": "...", "status": "COMPLETED", "answer": "...", "sources": [...], "judgeScore": 5,
        "guardrailIntervened": false}   (true: answer is the guardrail's blocked message, judgeScore null)
  200  {"requestId": "...", "status": "ESCALATED", "answer": "escalation message"}
  200  {"requestId": "...", "status": "FAILED",    "error":  "..."}
  404  if requestId not found
"""

import os
import sys

sys.path.insert(0, "/opt/python")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../../shared/src"))

from aws_lambda_powertools.metrics import MetricUnit
from aws_lambda_powertools.utilities.typing import LambdaContext
from utils import error, get_dynamodb_resource, logger, metrics, success, tracer


@tracer.capture_lambda_handler
@logger.inject_lambda_context
@metrics.log_metrics(capture_cold_start_metric=True)
def handler(event: dict, context: LambdaContext) -> dict:
    path_params = event.get("pathParameters") or {}
    request_id  = path_params.get("requestId")

    if not request_id:
        return error("requestId path parameter is required", 400)

    logger.append_keys(request_id=request_id)

    table = get_dynamodb_resource().Table(os.environ["ASYNC_RESULTS_TABLE"])
    item  = table.get_item(Key={"requestId": request_id}).get("Item")

    if not item:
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
        response["judgeScore"] = item.get("judgeScore", 0)
        response["cached"]     = False
        response["guardrailIntervened"] = bool(item.get("guardrailIntervened", False))
    elif status == "ESCALATED":
        response["answer"]    = item.get("answer", "")
        response["escalated"] = True
        response["estimatedResponseTime"] = "15 minutes"
    elif status == "FAILED":
        response["error"] = item.get("error", "Unknown error")

    return success(response)
