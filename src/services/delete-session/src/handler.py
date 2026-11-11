"""
Delete Session Lambda — GDPR Article 17 right-to-erasure endpoint.

DELETE /sessions/{sessionId}

Deletes all conversation turns stored in DynamoDB for the given session.
The sessionId is a 32-char SHA-256 hash of userId:useCaseId — it is
unguessable without knowing both values, so possessing it implies ownership.

When AgentCore Memory is on, it also deletes the caller's AgentCore Memory
events in the session and the memories extracted from them. Those are filed
under the caller's user ID, so a caller can only erase their own. AgentCore
extracts memories a few minutes after each turn; one still being extracted is
missed, and calling this again a few minutes later deletes it.

Audit records in accelerator-metrics are also not scrubbed here — they expire
via the 90-day TTL set in write_audit_record(). With enablePiiScrubbing on,
personal data is removed before they're written.
"""

import os
import sys

sys.path.insert(0, "/opt/python")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../shared/src"))

from aws_lambda_powertools.metrics import MetricUnit
from aws_lambda_powertools.utilities.typing import LambdaContext
from utils import AgentCoreMemoryStore, ConversationStore, caller_id, error, logger, metrics, success, tracer


@tracer.capture_lambda_handler
@logger.inject_lambda_context
@metrics.log_metrics(capture_cold_start_metric=True)
def handler(event: dict, context: LambdaContext) -> dict:
    session_id = (event.get("pathParameters") or {}).get("sessionId", "")
    user_id    = caller_id(event, default="unknown")

    if not session_id:
        return error("sessionId path parameter is required", 400)

    logger.append_keys(session_id=session_id, user_id=user_id)
    logger.info("delete_session_request")

    try:
        store = ConversationStore(session_id)
        store.clear()
        memory = {"events": 0, "memories": 0}
        if user_id != "unknown":
            memory = AgentCoreMemoryStore().erase_session(session_id, user_id)
        metrics.add_metric("SessionDeleted", MetricUnit.Count, 1)
        logger.info("session_deleted", extra=dict(memory_events=memory["events"],
                                                  memory_records=memory["memories"]))
        return success({
            "deleted": True,
            "sessionId": session_id,
            "memoryEventsDeleted": memory["events"],
            "memoriesDeleted": memory["memories"],
        }, status_code=200)
    except Exception:
        logger.exception("delete_session_error")
        return error("Failed to delete session", 500)
