"""
Sessions Lambda — the caller's own conversations: list, read and erase them.

GET    /sessions               the caller's conversations, most recently used first
GET    /sessions/{sessionId}   one conversation's turns
DELETE /sessions/{sessionId}   erase it (GDPR Article 17 right to erasure)

Each session has a record saying whose it is (ConversationStore), and a caller
only sees and erases their own: someone else's session is 404, as if it didn't
exist. The listing and reading routes are behind the `userGroups` gate like
asking a question; erasure isn't, so anyone can still erase what they asked.

Erasing deletes the conversation turns and the session record. When AgentCore
Memory is on, it also deletes the caller's AgentCore Memory events in the
session and the memories extracted from them. Those are filed under the
caller's user ID, so a caller can only erase their own. AgentCore extracts
memories a few minutes after each turn; one still being extracted is missed,
and calling this again a few minutes later deletes it. A session with no record
(already erased, or never used) is still cleared, so a repeat request succeeds.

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
from botocore.exceptions import ClientError
from utils import (
    AgentCoreMemoryStore,
    ConversationStore,
    caller_id,
    error,
    internal_error,
    logger,
    metrics,
    require_platform_user,
    session_summary,
    success,
    tracer,
)

# How many conversations GET /sessions returns by default, and at most
DEFAULT_LIMIT = 50
MAX_LIMIT = 100


def _limit(event: dict) -> int | None:
    """The `limit` query parameter, or None when it isn't a whole number from 1 to MAX_LIMIT."""
    raw = (event.get("queryStringParameters") or {}).get("limit")
    if raw is None:
        return DEFAULT_LIMIT
    try:
        value = int(raw)
    except ValueError:
        return None
    return value if 1 <= value <= MAX_LIMIT else None


@tracer.capture_method
def _list(event: dict, user_id: str) -> dict:
    limit = _limit(event)
    if limit is None:
        return error(f"limit must be a whole number from 1 to {MAX_LIMIT}", 400)
    try:
        sessions = ConversationStore.list_for(user_id, limit)
    except ClientError as exc:
        # The index is built in the minutes after it's first deployed
        if "backfilling" not in exc.response["Error"].get("Message", ""):
            raise
        logger.warning("sessions_index_building")
        return error("The conversations list is still being built after an upgrade; try again in a few minutes", 503)
    return success({"sessions": sessions, "count": len(sessions)})


@tracer.capture_method
def _get(store: ConversationStore, record: dict | None, user_id: str) -> dict:
    if not record or record.get("userId") != user_id:
        return error("Conversation not found", 404)
    return success({**session_summary(record), "turns": store.turns()})


@tracer.capture_method
def _delete(store: ConversationStore, record: dict | None, user_id: str) -> dict:
    if record and record.get("userId") != user_id:
        return error("Conversation not found", 404)
    store.clear()
    memory = {"events": 0, "memories": 0}
    if user_id != "unknown":
        memory = AgentCoreMemoryStore().erase_session(store.session_id, user_id)
    metrics.add_metric("SessionDeleted", MetricUnit.Count, 1)
    logger.info("session_deleted", extra=dict(memory_events=memory["events"],
                                              memory_records=memory["memories"]))
    return success({
        "deleted": True,
        "sessionId": store.session_id,
        "memoryEventsDeleted": memory["events"],
        "memoriesDeleted": memory["memories"],
    }, status_code=200)


@tracer.capture_lambda_handler
@logger.inject_lambda_context
@metrics.log_metrics(capture_cold_start_metric=True)
def handler(event: dict, context: LambdaContext) -> dict:
    method     = event.get("httpMethod", "DELETE")
    session_id = (event.get("pathParameters") or {}).get("sessionId", "")
    user_id    = caller_id(event, default="unknown")
    logger.append_keys(session_id=session_id, user_id=user_id)

    # Erasure is open to every caller; reading conversations is behind userGroups
    if method == "GET":
        refused = require_platform_user(event)
        if refused:
            return refused

    try:
        if method == "GET" and not session_id:
            return _list(event, user_id)
        if not session_id:
            return error("sessionId path parameter is required", 400)
        store  = ConversationStore(session_id)
        record = store.record()
        if method == "GET":
            return _get(store, record, user_id)
        if method == "DELETE":
            logger.info("delete_session_request")
            return _delete(store, record, user_id)
        return error(f"Method {method} not allowed", 405)
    except Exception:
        logger.exception("sessions_error", extra=dict(method=method))
        return internal_error(event, "Failed to delete session" if method == "DELETE" else "Failed to read sessions")
