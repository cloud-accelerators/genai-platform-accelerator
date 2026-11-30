"""Unit tests for query-status — async result polling endpoint."""

import json
import os
from unittest.mock import MagicMock, patch

os.environ.update({
    "ASYNC_RESULTS_TABLE":          "accelerator-async-results",
    "POWERTOOLS_SERVICE_NAME":      "accelerator-test",
    "POWERTOOLS_METRICS_NAMESPACE": "GenAIAccelerator",
    "METRICS_TABLE":                "accelerator-metrics",
})


def _ctx():
    ctx = MagicMock()
    ctx.function_name = "accelerator-query-status"
    ctx.function_memory_size = 128
    ctx.aws_request_id = "test-request-id"
    ctx.invoked_function_arn = "arn:aws:lambda:eu-west-1:123456789012:function:test"
    return ctx


_OWNER = "user-123"


def _event(request_id=None, caller=_OWNER):
    if request_id is None:
        return {}
    return {"pathParameters": {"requestId": request_id},
            "requestContext": {"authorizer": {"claims": {"sub": caller}}}}


def _ddb_item(status, **extra):
    item = {
        "requestId":   "req-001",
        "userId":      _OWNER,
        "status":      status,
        "useCaseId":   "hr-assistant",
        "sessionId":   "session-abc",
        "completedAt": "2026-07-15T12:00:00Z",
    }
    item.update(extra)
    return item


def _mock_table(item):
    table = MagicMock()
    table.get_item.return_value = {"Item": item} if item else {}
    return table


# ── Input validation ──────────────────────────────────────────────────────────

def test_missing_request_id_returns_400():
    import handler
    result = handler.handler({}, _ctx())
    assert result["statusCode"] == 400


def test_empty_path_parameters_returns_400():
    import handler
    result = handler.handler({"pathParameters": {}}, _ctx())
    assert result["statusCode"] == 400


# ── Not found ─────────────────────────────────────────────────────────────────

def test_unknown_request_id_returns_404():
    import handler
    with patch("handler.get_dynamodb_resource") as mock_db:
        mock_db.return_value.Table.return_value = _mock_table(None)
        result = handler.handler(_event("req-999"), _ctx())
    assert result["statusCode"] == 404


# ── RUNNING ───────────────────────────────────────────────────────────────────

def test_running_status_returns_202():
    import handler
    with patch("handler.get_dynamodb_resource") as mock_db:
        mock_db.return_value.Table.return_value = _mock_table(_ddb_item("RUNNING"))
        result = handler.handler(_event("req-001"), _ctx())
    assert result["statusCode"] == 202
    body = json.loads(result["body"])
    assert body["status"] == "RUNNING"
    assert body["requestId"] == "req-001"


# ── COMPLETED ─────────────────────────────────────────────────────────────────

def test_completed_status_returns_200_with_answer():
    import handler
    item = _ddb_item("COMPLETED",
                     answer="You get 26 weeks.",
                     sources=["s3://bucket/policy.pdf"],
                     judgeScore=5)
    with patch("handler.get_dynamodb_resource") as mock_db:
        mock_db.return_value.Table.return_value = _mock_table(item)
        result = handler.handler(_event("req-001"), _ctx())
    assert result["statusCode"] == 200
    body = json.loads(result["body"])
    assert body["status"] == "COMPLETED"
    assert body["answer"] == "You get 26 weeks."
    assert body["sources"] == ["s3://bucket/policy.pdf"]
    assert body["judgeScore"] == 5
    assert body["judged"] is True
    assert body["cached"] is False
    assert body["guardrailIntervened"] is False


def test_completed_guardrail_block_says_so():
    # Without the flag a client can't tell the blocked message from an answer
    import handler
    item = _ddb_item("COMPLETED", answer="I cannot process this request. Please rephrase.",
                     sources=[], judgeScore=None, guardrailIntervened=True)
    with patch("handler.get_dynamodb_resource") as mock_db:
        mock_db.return_value.Table.return_value = _mock_table(item)
        body = json.loads(handler.handler(_event("req-001"), _ctx())["body"])
    assert body["guardrailIntervened"] is True
    assert body["judgeScore"] is None
    assert body["judged"] is False


def test_completed_unjudged_answer_has_no_score():
    import handler
    item = _ddb_item("COMPLETED", answer="Done.", sources=[], judged=False, judgeScore=None)
    with patch("handler.get_dynamodb_resource") as mock_db:
        mock_db.return_value.Table.return_value = _mock_table(item)
        body = json.loads(handler.handler(_event("req-001"), _ctx())["body"])
    assert body["judged"] is False
    assert body["judgeScore"] is None


# ── ESCALATED ────────────────────────────────────────────────────────────────

def test_escalated_status_returns_200_with_escalated_flag():
    import handler
    item = _ddb_item("ESCALATED",
                     answer="Your question has been escalated for expert review.")
    with patch("handler.get_dynamodb_resource") as mock_db:
        mock_db.return_value.Table.return_value = _mock_table(item)
        result = handler.handler(_event("req-001"), _ctx())
    assert result["statusCode"] == 200
    body = json.loads(result["body"])
    assert body["status"] == "ESCALATED"
    assert body["escalated"] is True
    assert "estimatedResponseTime" in body


# ── FAILED ────────────────────────────────────────────────────────────────────

def test_failed_status_returns_200_with_error_field():
    import handler
    item = _ddb_item("FAILED", error="Agent timed out after 15 minutes")
    with patch("handler.get_dynamodb_resource") as mock_db:
        mock_db.return_value.Table.return_value = _mock_table(item)
        result = handler.handler(_event("req-001"), _ctx())
    assert result["statusCode"] == 200
    body = json.loads(result["body"])
    assert body["status"] == "FAILED"
    assert "Agent timed out" in body["error"]


def test_failed_status_defaults_error_message_when_absent():
    import handler
    item = _ddb_item("FAILED")
    with patch("handler.get_dynamodb_resource") as mock_db:
        mock_db.return_value.Table.return_value = _mock_table(item)
        result = handler.handler(_event("req-001"), _ctx())
    body = json.loads(result["body"])
    assert "error" in body


# ── Only the caller who asked can read the answer ─────────────────────────────

def test_another_callers_request_returns_404():
    import handler
    with patch("handler.get_dynamodb_resource") as mock_db:
        mock_db.return_value.Table.return_value = _mock_table(_ddb_item("COMPLETED", answer="secret"))
        result = handler.handler(_event("req-001", caller="someone-else"), _ctx())
    assert result["statusCode"] == 404
    assert "secret" not in result["body"]


def test_a_record_without_an_owner_returns_404():
    # Such as an idempotency entry, which shares the table
    import handler
    item = _ddb_item("IDEMPOTENT")
    del item["userId"]
    with patch("handler.get_dynamodb_resource") as mock_db:
        mock_db.return_value.Table.return_value = _mock_table(item)
        result = handler.handler(_event("idem:abc"), _ctx())
    assert result["statusCode"] == 404


def test_someone_elses_request_looks_the_same_as_a_missing_one():
    import handler
    with patch("handler.get_dynamodb_resource") as mock_db:
        mock_db.return_value.Table.return_value = _mock_table(_ddb_item("RUNNING"))
        other = handler.handler(_event("req-001", caller="someone-else"), _ctx())
        mock_db.return_value.Table.return_value = _mock_table(None)
        missing = handler.handler(_event("req-001"), _ctx())
    assert other["statusCode"] == missing["statusCode"] == 404
    assert json.loads(other["body"]) == json.loads(missing["body"])


# ── userGroups gate (ADR-023) ─────────────────────────────────────────────────

def test_caller_outside_user_groups_is_refused(monkeypatch):
    import handler
    monkeypatch.setenv("USER_GROUPS", '["genai-users"]')
    table = _mock_table(_ddb_item("COMPLETED", answer="25 days"))
    with patch("handler.get_dynamodb_resource") as mock_db:
        mock_db.return_value.Table.return_value = table
        result = handler.handler(_event("req-001"), _ctx())
    assert result["statusCode"] == 403
    table.get_item.assert_not_called()


def test_an_unexpected_error_gives_only_the_request_id():
    import handler
    with patch("handler.get_dynamodb_resource", side_effect=RuntimeError("secret detail")):
        result = handler.handler(_event("req-001"), _ctx())
    assert result["statusCode"] == 500 and "secret" not in result["body"]
    assert json.loads(result["body"])["requestId"] == "req-001"
