"""Unit tests for quality-exception — HITL DynamoDB record writer."""

import os
import uuid
from unittest.mock import MagicMock, patch

os.environ.update({
    "HITL_TABLE":                   "accelerator-hitl-queue",
    "POWERTOOLS_SERVICE_NAME":      "accelerator-test",
    "POWERTOOLS_METRICS_NAMESPACE": "GenAIAccelerator",
    "METRICS_TABLE":                "accelerator-metrics",
})


def _ctx():
    ctx = MagicMock()
    ctx.function_name = "accelerator-quality-exception"
    ctx.function_memory_size = 128
    ctx.aws_request_id = "test-request-id"
    ctx.invoked_function_arn = "arn:aws:lambda:eu-west-1:123456789012:function:test"
    return ctx


def _base_event(**overrides):
    event = {
        "requestId":      "req-001",
        "userId":         "user-123",
        "useCaseId":      "hr-assistant",
        "query":          "What is the parental leave policy?",
        "draftAnswer":    "You get 26 weeks.",
        "judgeScore":     1,
        "judgeReasoning": "Answer not supported by sources.",
        "sources":        ["s3://bucket/policy.pdf"],
    }
    event.update(overrides)
    return event


# ── DynamoDB write ────────────────────────────────────────────────────────────

def test_writes_pending_record_to_ddb():
    import handler
    mock_table = MagicMock()
    with patch("handler.get_dynamodb_resource") as mock_db:
        mock_db.return_value.Table.return_value = mock_table
        handler.handler(_base_event(), _ctx())
    mock_table.put_item.assert_called_once()
    item = mock_table.put_item.call_args[1]["Item"]
    assert item["status"] == "PENDING"


def test_all_event_fields_persisted_in_item():
    import handler
    mock_table = MagicMock()
    with patch("handler.get_dynamodb_resource") as mock_db:
        mock_db.return_value.Table.return_value = mock_table
        handler.handler(_base_event(), _ctx())
    item = mock_table.put_item.call_args[1]["Item"]
    assert item["requestId"] == "req-001"
    assert item["userId"] == "user-123"
    assert item["useCaseId"] == "hr-assistant"
    assert item["query"] == "What is the parental leave policy?"
    assert item["draftAnswer"] == "You get 26 weeks."
    assert item["judgeScore"] == 1
    assert item["sources"] == ["s3://bucket/policy.pdf"]


def test_item_has_created_at_and_updated_at():
    import handler
    mock_table = MagicMock()
    with patch("handler.get_dynamodb_resource") as mock_db:
        mock_db.return_value.Table.return_value = mock_table
        handler.handler(_base_event(), _ctx())
    item = mock_table.put_item.call_args[1]["Item"]
    assert "createdAt" in item
    assert "updatedAt" in item
    assert item["createdAt"] == item["updatedAt"]


# ── Return value ──────────────────────────────────────────────────────────────

def test_returns_review_id_and_pending_status():
    import handler
    with patch("handler.get_dynamodb_resource"):
        result = handler.handler(_base_event(), _ctx())
    assert result["status"] == "PENDING"
    assert "reviewId" in result


def test_review_id_is_a_valid_uuid():
    import handler
    with patch("handler.get_dynamodb_resource"):
        result = handler.handler(_base_event(), _ctx())
    parsed = uuid.UUID(result["reviewId"])
    assert parsed.version == 4


def test_review_id_matches_id_written_to_ddb():
    import handler
    mock_table = MagicMock()
    with patch("handler.get_dynamodb_resource") as mock_db:
        mock_db.return_value.Table.return_value = mock_table
        result = handler.handler(_base_event(), _ctx())
    item = mock_table.put_item.call_args[1]["Item"]
    assert item["reviewId"] == result["reviewId"]


def test_sources_defaults_to_empty_list_when_absent():
    import handler
    mock_table = MagicMock()
    event = _base_event()
    del event["sources"]
    with patch("handler.get_dynamodb_resource") as mock_db:
        mock_db.return_value.Table.return_value = mock_table
        handler.handler(event, _ctx())
    item = mock_table.put_item.call_args[1]["Item"]
    assert item["sources"] == []


def test_keeps_the_conversation_the_answer_belongs_to():
    import handler
    mock_table = MagicMock()
    with patch("handler.get_dynamodb_resource") as mock_db:
        mock_db.return_value.Table.return_value = mock_table
        handler.handler(_base_event(sessionId="sess-1"), _ctx())
    assert mock_table.put_item.call_args[1]["Item"]["sessionId"] == "sess-1"
