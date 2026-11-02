"""Unit tests for HITL Review API Lambda."""

import json
import os
from unittest.mock import MagicMock, patch

from botocore.exceptions import ClientError

os.environ.update({
    "HITL_TABLE":                  "accelerator-hitl-queue",
    "FEEDBACK_BUCKET":             "accelerator-feedback-test",
    "METRICS_TABLE":               "accelerator-metrics",
    "POWERTOOLS_SERVICE_NAME":     "accelerator-test",
    "POWERTOOLS_METRICS_NAMESPACE":"GenAIAccelerator",
})

def _ctx():
    return MagicMock()

def _event(method: str, review_id: str = None, body: dict = None, user: str = "reviewer-1") -> dict:
    return {
        "httpMethod": method,
        "pathParameters": {"reviewId": review_id} if review_id else None,
        "body": json.dumps(body) if body else None,
        "requestContext": {"authorizer": {"claims": {"sub": user}}},
    }

SAMPLE_ITEM = {
    "reviewId":    "rev-001",
    "status":      "PENDING",
    "useCaseId":   "hr-assistant",
    "query":       "What is the leave policy?",
    "draftAnswer": "Employees get 25 days.",
    "judgeScore":  2,
    "createdAt":   "2026-01-15T10:00:00Z",
}

def test_list_pending_returns_items():
    import handler
    table = MagicMock()
    table.query.return_value = {"Items": [SAMPLE_ITEM], "Count": 1}
    with patch("handler.get_dynamodb_resource") as mock_db:
        mock_db.return_value.Table.return_value = table
        result = handler.handler(_event("GET"), _ctx())
    assert result["statusCode"] == 200
    body = json.loads(result["body"])
    assert body["count"] == 1
    assert body["items"][0]["reviewId"] == "rev-001"

def test_list_pending_returns_empty_when_no_items():
    import handler
    table = MagicMock()
    table.query.return_value = {"Items": [], "Count": 0}
    with patch("handler.get_dynamodb_resource") as mock_db:
        mock_db.return_value.Table.return_value = table
        result = handler.handler(_event("GET"), _ctx())
    assert result["statusCode"] == 200
    assert json.loads(result["body"])["count"] == 0

def test_get_item_returns_review():
    import handler
    table = MagicMock()
    table.get_item.return_value = {"Item": SAMPLE_ITEM}
    with patch("handler.get_dynamodb_resource") as mock_db:
        mock_db.return_value.Table.return_value = table
        result = handler.handler(_event("GET", review_id="rev-001"), _ctx())
    assert result["statusCode"] == 200
    assert json.loads(result["body"])["reviewId"] == "rev-001"

def test_get_item_returns_404_for_missing_review():
    import handler
    table = MagicMock()
    table.get_item.return_value = {}
    with patch("handler.get_dynamodb_resource") as mock_db:
        mock_db.return_value.Table.return_value = table
        result = handler.handler(_event("GET", review_id="missing"), _ctx())
    assert result["statusCode"] == 404

def test_submit_approve_requires_corrected_answer():
    import handler
    table = MagicMock()
    with patch("handler.get_dynamodb_resource") as mock_db:
        mock_db.return_value.Table.return_value = table
        result = handler.handler(_event("PUT", review_id="rev-001", body={"action": "approve"}), _ctx())
    assert result["statusCode"] == 400
    assert "correctedAnswer" in result["body"]

def test_submit_reject_without_corrected_answer_succeeds():
    import handler
    table = MagicMock()
    table.update_item.return_value = {}
    table.get_item.return_value = {}
    with patch("handler.get_dynamodb_resource") as mock_db:
        mock_db.return_value.Table.return_value = table
        result = handler.handler(_event("PUT", review_id="rev-001", body={"action": "reject"}), _ctx())
    assert result["statusCode"] == 200
    assert json.loads(result["body"])["status"] == "REJECTED"

def test_submit_approve_writes_to_s3():
    import handler
    table = MagicMock()
    table.update_item.return_value = {}
    table.get_item.return_value = {"Item": SAMPLE_ITEM}
    with patch("handler.get_dynamodb_resource") as mock_db, \
         patch("handler.get_s3_client") as mock_s3:
        mock_db.return_value.Table.return_value = table
        mock_s3_client = MagicMock()
        mock_s3.return_value = mock_s3_client
        result = handler.handler(
            _event("PUT", review_id="rev-001",
                   body={"action": "approve", "correctedAnswer": "Employees get 25 days."}),
            _ctx(),
        )
    assert result["statusCode"] == 200
    call_kwargs = mock_s3_client.put_object.call_args.kwargs
    assert "corrections/rev-001.json" in call_kwargs.get("Key", "")

def test_failed_approval_puts_review_back_to_pending():
    import handler
    table = MagicMock()
    table.update_item.return_value = {}
    table.get_item.return_value = {"Item": {**SAMPLE_ITEM, "taskToken": "token-1"}}
    with patch("handler.get_dynamodb_resource") as mock_db, \
         patch("handler.get_s3_client") as mock_s3, \
         patch("handler.get_sfn_client") as mock_sfn:
        mock_db.return_value.Table.return_value = table
        mock_s3.return_value.put_object.side_effect = ClientError(
            {"Error": {"Code": "AccessDenied", "Message": "denied"}}, "PutObject")
        result = handler.handler(
            _event("PUT", review_id="rev-001",
                   body={"action": "approve", "correctedAnswer": "Employees get 25 days."}),
            _ctx(),
        )
    assert result["statusCode"] == 500
    rollback = table.update_item.call_args_list[-1].kwargs
    assert rollback["ExpressionAttributeValues"][":pending"] == "PENDING"
    assert "REMOVE" in rollback["UpdateExpression"]
    mock_sfn.return_value.send_task_success.assert_not_called()


def test_submit_returns_409_for_already_processed():
    import handler
    table = MagicMock()
    table.update_item.side_effect = ClientError(
        {"Error": {"Code": "ConditionalCheckFailedException", "Message": "Condition failed"}},
        "UpdateItem",
    )
    with patch("handler.get_dynamodb_resource") as mock_db:
        mock_db.return_value.Table.return_value = table
        result = handler.handler(
            _event("PUT", review_id="rev-001", body={"action": "reject"}), _ctx())
    assert result["statusCode"] == 409

def test_invalid_action_returns_400():
    import handler
    table = MagicMock()
    with patch("handler.get_dynamodb_resource") as mock_db:
        mock_db.return_value.Table.return_value = table
        result = handler.handler(_event("PUT", review_id="rev-001", body={"action": "delete"}), _ctx())
    assert result["statusCode"] == 400
