"""Unit tests for delete-session — GDPR right-to-erasure endpoint."""

import json
import os
from unittest.mock import MagicMock, patch

os.environ.update({
    "CONVERSATION_TABLE":           "accelerator-conversations",
    "POWERTOOLS_SERVICE_NAME":      "accelerator-test",
    "POWERTOOLS_METRICS_NAMESPACE": "GenAIAccelerator",
    "METRICS_TABLE":                "accelerator-metrics",
})


def _ctx():
    ctx = MagicMock()
    ctx.function_name = "accelerator-delete-session"
    ctx.function_memory_size = 128
    ctx.aws_request_id = "test-request-id"
    ctx.invoked_function_arn = "arn:aws:lambda:eu-west-1:123456789012:function:test"
    return ctx


def _event(session_id=None, user_id="user-123"):
    event = {
        "requestContext": {
            "authorizer": {"claims": {"sub": user_id}},
        },
    }
    if session_id is not None:
        event["pathParameters"] = {"sessionId": session_id}
    return event


# ── Input validation ──────────────────────────────────────────────────────────

def test_missing_session_id_returns_400():
    import handler
    result = handler.handler(_event(), _ctx())
    assert result["statusCode"] == 400


def test_empty_path_parameters_returns_400():
    import handler
    result = handler.handler({**_event(), "pathParameters": {}}, _ctx())
    assert result["statusCode"] == 400


# ── Successful deletion ───────────────────────────────────────────────────────

def test_calls_conversation_store_clear_with_session_id():
    import handler
    mock_store = MagicMock()
    with patch("handler.ConversationStore", return_value=mock_store) as mock_cls:
        handler.handler(_event("sess-abc"), _ctx())
    mock_cls.assert_called_with("sess-abc")
    mock_store.clear.assert_called_once()


def test_returns_deleted_true_with_session_id():
    import handler
    with patch("handler.ConversationStore"):
        result = handler.handler(_event("sess-abc"), _ctx())
    assert result["statusCode"] == 200
    body = json.loads(result["body"])
    assert body["deleted"] is True
    assert body["sessionId"] == "sess-abc"


def test_user_id_extracted_from_authorizer_claims():
    import handler
    real_store = MagicMock()
    with patch("handler.ConversationStore", return_value=real_store):
        handler.handler(_event("sess-abc", user_id="sub-999"), _ctx())
    # No assertion on user_id (not returned in response) — verifies no error
    real_store.clear.assert_called_once()


# ── Error handling ────────────────────────────────────────────────────────────

def test_conversation_store_error_returns_500():
    import handler
    mock_store = MagicMock()
    mock_store.clear.side_effect = Exception("DynamoDB unavailable")
    with patch("handler.ConversationStore", return_value=mock_store):
        result = handler.handler(_event("sess-abc"), _ctx())
    assert result["statusCode"] == 500


# ── AgentCore Memory ──────────────────────────────────────────────────────────

def test_erases_the_callers_agentcore_memory_for_the_session():
    import handler
    memory = MagicMock()
    memory.erase_session.return_value = {"events": 4, "memories": 2}
    with patch("handler.ConversationStore"), patch("handler.AgentCoreMemoryStore", return_value=memory):
        result = handler.handler(_event("sess-abc", user_id="sub-999"), _ctx())
    memory.erase_session.assert_called_once_with("sess-abc", "sub-999")
    body = json.loads(result["body"])
    assert body["memoryEventsDeleted"] == 4
    assert body["memoriesDeleted"] == 2


def test_reports_zero_when_agentcore_memory_is_off():
    import handler
    with patch("handler.ConversationStore"):
        body = json.loads(handler.handler(_event("sess-abc"), _ctx())["body"])
    assert body["memoryEventsDeleted"] == 0 and body["memoriesDeleted"] == 0


def test_doesnt_erase_memory_without_a_signed_in_caller():
    import handler
    event = {"pathParameters": {"sessionId": "sess-abc"}, "requestContext": {}}
    memory = MagicMock()
    with patch("handler.ConversationStore"), patch("handler.AgentCoreMemoryStore", return_value=memory):
        handler.handler(event, _ctx())
    memory.erase_session.assert_not_called()


def test_memory_erasure_error_returns_500_so_it_can_be_retried():
    import handler
    memory = MagicMock()
    memory.erase_session.side_effect = RuntimeError("AgentCore unavailable")
    with patch("handler.ConversationStore"), patch("handler.AgentCoreMemoryStore", return_value=memory):
        result = handler.handler(_event("sess-abc"), _ctx())
    assert result["statusCode"] == 500
