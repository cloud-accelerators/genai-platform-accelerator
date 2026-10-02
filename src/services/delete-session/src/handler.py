"""
Delete Session Lambda — GDPR Article 17 right-to-erasure endpoint.

DELETE /sessions/{sessionId}

Deletes all conversation turns stored in DynamoDB for the given session.
The sessionId is a 32-char SHA-256 hash of userId:useCaseId — it is
unguessable without knowing both values, so possessing it implies ownership.

Note: AgentCore long-term memory (extracted summaries/preferences) is NOT
deleted here because the AgentCore Memory API does not yet expose a per-session
delete operation. Track this gap at roadmap item 21.

Audit records in accelerator-metrics are also not scrubbed here — they expire
via the 90-day TTL set in write_audit_record(). See roadmap item 10 for PII
scrubbing before the audit write.
"""

import os
import sys

sys.path.insert(0, "/opt/python")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../shared/src"))

from aws_lambda_powertools.metrics import MetricUnit
from aws_lambda_powertools.utilities.typing import LambdaContext
from utils import ConversationStore, error, logger, metrics, success, tracer


@tracer.capture_lambda_handler
@logger.inject_lambda_context
@metrics.log_metrics(capture_cold_start_metric=True)
def handler(event: dict, context: LambdaContext) -> dict:
    session_id = (event.get("pathParameters") or {}).get("sessionId", "")
    user_id    = (
        event.get("requestContext", {})
             .get("authorizer", {})
             .get("claims", {})
             .get("sub", "unknown")
    )

    if not session_id:
        return error("sessionId path parameter is required", 400)

    logger.append_keys(session_id=session_id, user_id=user_id)
    logger.info("delete_session_request")

    try:
        store = ConversationStore(session_id)
        store.clear()
        metrics.add_metric("SessionDeleted", MetricUnit.Count, 1)
        logger.info("session_deleted")
        return success({"deleted": True, "sessionId": session_id}, status_code=200)
    except Exception:
        logger.exception("delete_session_error")
        return error("Failed to delete session", 500)
