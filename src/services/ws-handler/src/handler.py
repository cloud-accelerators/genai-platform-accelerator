"""
WebSocket Lifecycle Handler — Accelerator WebSocket API.

Manages WebSocket connection state in DynamoDB:
  $connect    — store connectionId + userId + connectedAt + TTL
  $disconnect — delete connectionId from table
  $default    — replies with the connection's ID, which the client sends as
                connectionId in POST /query; the route returns this Lambda's
                response to the client (returnResponse in orchestration.ts)

$connect is authorised before this runs (a JWT authorizer, or IAM), so userId is
the signed-in caller, the same ID the REST API sees. The router only pushes
results to a connection whose userId matches the caller of POST /query.
"""

import json
import os
import sys
import time
from datetime import UTC, datetime

sys.path.insert(0, "/opt/python")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../shared/src"))

from aws_lambda_powertools.metrics import MetricUnit
from aws_lambda_powertools.utilities.typing import LambdaContext
from utils import caller_id, get_dynamodb_resource, logger, metrics, require_platform_user, tracer

_WS_TABLE = os.environ["WS_CONNECTIONS_TABLE"]


@tracer.capture_lambda_handler
@logger.inject_lambda_context(log_event=False)
@metrics.log_metrics(capture_cold_start_metric=True)
def handler(event: dict, context: LambdaContext) -> dict:
    route_key    = event.get("requestContext", {}).get("routeKey", "$default")
    connection_id = event.get("requestContext", {}).get("connectionId", "")

    logger.append_keys(route_key=route_key, connection_id=connection_id)

    if route_key == "$connect":
        # userGroups: a caller outside it can't connect, as on the REST API.
        # Any status but 200 makes API Gateway refuse the connection.
        refused = require_platform_user(event)
        if refused:
            return refused
        user_id = caller_id(event)
        table = get_dynamodb_resource().Table(_WS_TABLE)
        table.put_item(Item={
            "connectionId": connection_id,
            "userId":       user_id,
            "connectedAt":  datetime.now(UTC).isoformat(),
            "ttl":          int(time.time()) + 86400,  # 24 h TTL
        })
        metrics.add_metric("WsConnected", MetricUnit.Count, 1)
        logger.info("ws_connected", extra=dict(user_id=user_id))

    elif route_key == "$disconnect":
        table = get_dynamodb_resource().Table(_WS_TABLE)
        table.delete_item(Key={"connectionId": connection_id})
        metrics.add_metric("WsDisconnected", MetricUnit.Count, 1)
        logger.info("ws_disconnected")

    else:
        # $default — any message asks for the connection's ID. The browser isn't
        # told it on connect, and needs it as connectionId in POST /query.
        logger.info("ws_default_route")
        return {"statusCode": 200,
                "body": json.dumps({"type": "connection", "connectionId": connection_id})}

    # WebSocket routes MUST return statusCode 200
    return {"statusCode": 200, "body": "connected"}
