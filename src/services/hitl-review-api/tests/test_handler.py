"""Unit tests for HITL Review API Lambda."""

import json
import os
from unittest.mock import MagicMock, patch

import pytest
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

def _event(method: str, review_id: str = None, body: dict = None, user: str = "reviewer-1",
           groups: str | None = "reviewers") -> dict:
    claims = {"sub": user}
    if groups:
        claims["cognito:groups"] = groups
    return {
        "httpMethod": method,
        "pathParameters": {"reviewId": review_id} if review_id else None,
        "body": json.dumps(body) if body else None,
        "requestContext": {"authorizer": {"claims": claims}},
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

def test_approve_without_corrected_answer_approves_the_draft():
    import handler
    table = MagicMock()
    table.get_item.return_value = {"Item": {**SAMPLE_ITEM, "taskToken": "token-1"}}
    with patch("handler.get_dynamodb_resource") as mock_db, \
         patch("handler.get_s3_client") as mock_s3, \
         patch("handler.get_sfn_client") as mock_sfn:
        mock_db.return_value.Table.return_value = table
        result = handler.handler(_event("PUT", review_id="rev-001", body={"action": "approve"}), _ctx())

    assert result["statusCode"] == 200
    correction = json.loads(mock_s3.return_value.put_object.call_args.kwargs["Body"])
    assert correction["correctedAnswer"] == "Employees get 25 days."
    output = json.loads(mock_sfn.return_value.send_task_success.call_args.kwargs["output"])
    assert output["correctedAnswer"] == "Employees get 25 days."
    # The review records the draft as the approved answer
    saved = [c.kwargs for c in table.update_item.call_args_list
             if c.kwargs.get("UpdateExpression") == "SET correctedAnswer = :answer"]
    assert saved[0]["ExpressionAttributeValues"][":answer"] == "Employees get 25 days."

def test_approve_with_corrected_answer_uses_it():
    import handler
    table = MagicMock()
    table.get_item.return_value = {"Item": {**SAMPLE_ITEM, "taskToken": "token-1"}}
    with patch("handler.get_dynamodb_resource") as mock_db, \
         patch("handler.get_s3_client") as mock_s3, \
         patch("handler.get_sfn_client") as mock_sfn:
        mock_db.return_value.Table.return_value = table
        result = handler.handler(
            _event("PUT", review_id="rev-001",
                   body={"action": "approve", "correctedAnswer": "Employees get 28 days."}),
            _ctx(),
        )

    assert result["statusCode"] == 200
    correction = json.loads(mock_s3.return_value.put_object.call_args.kwargs["Body"])
    assert correction["correctedAnswer"] == "Employees get 28 days."
    output = json.loads(mock_sfn.return_value.send_task_success.call_args.kwargs["output"])
    assert output["correctedAnswer"] == "Employees get 28 days."

def test_approve_with_no_answer_at_all_is_refused_and_released():
    import handler
    table = MagicMock()
    table.get_item.return_value = {"Item": {**SAMPLE_ITEM, "draftAnswer": "", "taskToken": "token-1"}}
    with patch("handler.get_dynamodb_resource") as mock_db, \
         patch("handler.get_s3_client") as mock_s3:
        mock_db.return_value.Table.return_value = table
        result = handler.handler(_event("PUT", review_id="rev-001", body={"action": "approve"}), _ctx())

    assert result["statusCode"] == 400
    mock_s3.return_value.put_object.assert_not_called()
    rollback = table.update_item.call_args_list[-1].kwargs
    assert rollback["ExpressionAttributeValues"][":pending"] == "PENDING"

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


# ── Task token timing ─────────────────────────────────────────────────────────
# The workflow saves its task token just after creating the review; a decision
# made before then must not be accepted, or the workflow never hears of it.

def _approve(item: dict):
    import handler
    table = MagicMock()
    table.update_item.return_value = {}
    table.get_item.return_value = {"Item": item}
    with patch("handler.get_dynamodb_resource") as mock_db, \
         patch("handler.get_s3_client") as mock_s3, \
         patch("handler.get_sfn_client") as mock_sfn:
        mock_db.return_value.Table.return_value = table
        result = handler.handler(
            _event("PUT", review_id="rev-001",
                   body={"action": "approve", "correctedAnswer": "Employees get 25 days."}),
            _ctx(),
        )
    return result, table, mock_s3.return_value, mock_sfn.return_value

def _just_now() -> str:
    from datetime import UTC, datetime
    return datetime.now(UTC).isoformat()

def test_decision_before_the_workflow_is_ready_is_refused_and_released():
    result, table, s3, sfn = _approve({**SAMPLE_ITEM, "createdAt": _just_now()})

    assert result["statusCode"] == 409
    release = table.update_item.call_args_list[-1].kwargs
    assert release["ExpressionAttributeValues"][":pending"] == "PENDING"
    s3.put_object.assert_not_called()           # no correction for the feedback loop
    sfn.send_task_success.assert_not_called()

def test_decision_resumes_the_workflow_with_its_task_token():
    result, _, s3, sfn = _approve({**SAMPLE_ITEM, "createdAt": _just_now(), "taskToken": "token-1"})

    assert result["statusCode"] == 200
    s3.put_object.assert_called_once()
    assert sfn.send_task_success.call_args.kwargs["taskToken"] == "token-1"
    assert json.loads(sfn.send_task_success.call_args.kwargs["output"])["action"] == "approved"

def test_old_review_without_a_workflow_is_still_decided():
    # Long after creation, no token means no workflow: record the decision anyway
    result, _, s3, sfn = _approve(SAMPLE_ITEM)

    assert result["statusCode"] == 200
    s3.put_object.assert_called_once()
    sfn.send_task_success.assert_not_called()

def test_decision_after_the_review_window_is_kept_without_notifying():
    # The workflow timed out; the correction still improves the knowledge base
    import handler
    table = MagicMock()
    table.update_item.return_value = {}
    table.get_item.return_value = {"Item": {**SAMPLE_ITEM, "taskToken": "token-1"}}
    with patch("handler.get_dynamodb_resource") as mock_db, \
         patch("handler.get_s3_client") as mock_s3, \
         patch("handler.get_sfn_client") as mock_sfn:
        mock_db.return_value.Table.return_value = table
        mock_sfn.return_value.send_task_success.side_effect = ClientError(
            {"Error": {"Code": "TaskTimedOut", "Message": "Task Timed Out"}}, "SendTaskSuccess")
        result = handler.handler(
            _event("PUT", review_id="rev-001",
                   body={"action": "approve", "correctedAnswer": "Employees get 25 days."}),
            _ctx(),
        )
    body = json.loads(result["body"])
    assert result["statusCode"] == 200
    assert body["status"] == "APPROVED" and body["userNotified"] is False
    mock_s3.return_value.put_object.assert_called_once()
    # Not released back to PENDING
    assert all(":pending" not in c.kwargs.get("ExpressionAttributeValues", {})
               for c in table.update_item.call_args_list)


# ── Roles and self-review (ADR-023) ───────────────────────────────────────────

def _decide(table: MagicMock, event: dict) -> dict:
    import handler
    with patch("handler.get_dynamodb_resource") as mock_db, \
         patch("handler.get_s3_client"), patch("handler.get_sfn_client"):
        mock_db.return_value.Table.return_value = table
        return handler.handler(event, _ctx())


@pytest.mark.parametrize(("method", "review_id", "body"), [
    ("GET", None, None),
    ("GET", "rev-001", None),
    ("PUT", "rev-001", {"action": "approve"}),
])
@pytest.mark.parametrize("groups", [None, "hr-staff"])
def test_only_reviewers_and_administrators_use_the_review_routes(method, review_id, body, groups):
    table = MagicMock()
    table.get_item.return_value = {"Item": {**SAMPLE_ITEM, "taskToken": "token-1"}}
    result = _decide(table, _event(method, review_id=review_id, body=body, groups=groups))
    assert result["statusCode"] == 403
    table.query.assert_not_called()
    table.update_item.assert_not_called()


def test_administrators_can_decide_reviews():
    table = MagicMock()
    table.get_item.return_value = {"Item": {**SAMPLE_ITEM, "taskToken": "token-1", "userId": "asker"}}
    result = _decide(table, _event("PUT", review_id="rev-001", body={"action": "approve"},
                                   user="admin-1", groups="admins"))
    assert result["statusCode"] == 200


@pytest.mark.parametrize("groups", ["reviewers", "admins", "admins,reviewers"])
def test_no_one_decides_a_review_of_their_own_question(groups):
    table = MagicMock()
    table.get_item.return_value = {"Item": {**SAMPLE_ITEM, "taskToken": "token-1", "userId": "alice"}}
    result = _decide(table, _event("PUT", review_id="rev-001", body={"action": "approve"},
                                   user="alice", groups=groups))
    assert result["statusCode"] == 403
    assert "your own question" in json.loads(result["body"])["error"]
    # Nothing was claimed, so another reviewer can still decide it
    table.update_item.assert_not_called()


def test_another_reviewer_decides_the_review():
    table = MagicMock()
    table.get_item.return_value = {"Item": {**SAMPLE_ITEM, "taskToken": "token-1", "userId": "alice"}}
    result = _decide(table, _event("PUT", review_id="rev-001", body={"action": "approve"}, user="bob"))
    assert result["statusCode"] == 200


def test_a_review_with_no_asker_is_never_treated_as_the_reviewers_own():
    # No userId on the review: "unknown" or any other reviewer ID must not match
    table = MagicMock()
    table.get_item.return_value = {"Item": {**SAMPLE_ITEM, "taskToken": "token-1"}}
    result = _decide(table, _event("PUT", review_id="rev-001", body={"action": "reject"}, user="unknown"))
    assert result["statusCode"] == 200


# ── Request body checks ───────────────────────────────────────────────────────

@pytest.mark.parametrize(("raw_body", "message"), [
    ('{"action": ', "The request body must be a JSON object, and it isn't valid JSON"),
    ('["approve"]', "The request body must be a JSON object"),
    ('{"action": "approve", "correctedAnswer": 340}', "correctedAnswer must be a string"),
    ('{"action": "reject", "reviewerNotes": ["no"]}', "reviewerNotes must be a string"),
    (json.dumps({"action": "approve", "correctedAnswer": "x" * 20_001}),
     "correctedAnswer must be at most 20,000 characters"),
    (json.dumps({"action": "reject", "reviewerNotes": "x" * 5_001}), "reviewerNotes must be at most 5,000 characters"),
])
def test_a_bad_decision_body_gets_400_and_decides_nothing(raw_body, message):
    table = MagicMock()
    table.get_item.return_value = {"Item": {**SAMPLE_ITEM, "taskToken": "token-1", "userId": "asker"}}
    event = {**_event("PUT", review_id="rev-001"), "body": raw_body}
    result = _decide(table, event)
    assert result["statusCode"] == 400
    assert json.loads(result["body"])["error"] == message
    table.update_item.assert_not_called()


# ── The decision in the asker's conversation ──────────────────────────────────

IN_A_CONVERSATION = {**SAMPLE_ITEM, "taskToken": "token-1", "requestId": "req-9", "sessionId": "sess-1"}


def test_approval_is_shown_in_the_askers_conversation():
    store = MagicMock()
    with patch("handler.ConversationStore", return_value=store) as store_cls:
        result, *_ = _approve(IN_A_CONVERSATION)
    assert result["statusCode"] == 200
    store_cls.assert_called_once_with("sess-1")
    store.record_review.assert_called_once_with("req-9", "APPROVED", "Employees get 25 days.", "")


def test_rejection_is_shown_with_the_reviewers_notes():
    import handler
    table = MagicMock()
    table.get_item.return_value = {"Item": IN_A_CONVERSATION}
    store = MagicMock()
    with patch("handler.get_dynamodb_resource") as mock_db, patch("handler.get_s3_client"), \
         patch("handler.get_sfn_client"), patch("handler.ConversationStore", return_value=store):
        mock_db.return_value.Table.return_value = table
        result = handler.handler(_event("PUT", review_id="rev-001",
                                        body={"action": "reject", "reviewerNotes": "Policy changed in May"}), _ctx())
    assert result["statusCode"] == 200
    store.record_review.assert_called_once_with("req-9", "REJECTED", "", "Policy changed in May")


def test_a_review_without_a_conversation_is_decided_as_before():
    with patch("handler.ConversationStore") as store_cls:
        result, *_ = _approve({**SAMPLE_ITEM, "taskToken": "token-1", "requestId": "req-9"})
    assert result["statusCode"] == 200
    store_cls.assert_not_called()


def test_a_conversation_that_cant_be_updated_doesnt_undo_the_decision():
    store = MagicMock()
    store.record_review.side_effect = RuntimeError("DynamoDB unavailable")
    with patch("handler.ConversationStore", return_value=store):
        result, table, _, sfn = _approve(IN_A_CONVERSATION)
    assert result["statusCode"] == 200
    sfn.send_task_success.assert_called_once()
