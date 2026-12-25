"""
Agent Failure Handler Lambda — Step Functions catch state for failed agent runs.

Writes a FAILED result to accelerator-async-results so clients polling
GET /query/{requestId} get an error instead of waiting on RUNNING until the
record expires. When the request came over WebSocket, the failure is also
pushed to that connection.
"""

import json
import os
import sys
import time

sys.path.insert(0, "/opt/python")

import boto3
from aws_lambda_powertools.metrics import MetricUnit
from utils import get_dynamodb_resource, logger, metrics, tracer

# What the user is told. The run may have failed after the agent called a tool
# that made a change (a booking, a ticket), so asking again straight away could
# make it twice
FAILED_ERROR = ("The answer couldn't be finished, and an action may already have been made. "
                "Check whether it was before asking again.")


@tracer.capture_lambda_handler
@logger.inject_lambda_context
@metrics.log_metrics
def handler(event: dict, context) -> dict:
    request_id = event.get("requestId", "unknown")
    connection_id = event.get("connectionId")
    error_detail = (
        event.get("dispatchError") or
        event.get("postProcessError") or {}
    )

    logger.append_keys(request_id=request_id)
    logger.warning("agent_execution_failed", extra={"sfn_error": str(error_detail)})
    metrics.add_metric("AgentExecutionFailed", MetricUnit.Count, 1)

    table = get_dynamodb_resource().Table(os.environ["ASYNC_RESULTS_TABLE"])
    table.put_item(Item={
        "requestId": request_id,
        "userId": event.get("userId", ""),   # only who asked can poll for it
        "status": "FAILED",
        "error": FAILED_ERROR,
        "ttl": int(time.time()) + 86400,
    })

    ws_url = os.environ.get("WS_CALLBACK_URL")
    if connection_id and ws_url:
        try:
            ws_client = boto3.client("apigatewaymanagementapi", endpoint_url=ws_url)
            ws_client.post_to_connection(
                ConnectionId=connection_id,
                Data=json.dumps({
                    "requestId": request_id,
                    "status": "FAILED",
                    "error": FAILED_ERROR,
                }).encode(),
            )
        except Exception:
            logger.exception("ws_failure_push_failed")

    return event
