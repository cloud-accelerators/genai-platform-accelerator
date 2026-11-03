"""Unit tests for hitl-notifier — expert and user notification paths."""

import os
from unittest.mock import MagicMock

os.environ.update({
    "HITL_TABLE":               "accelerator-hitl-queue",
    "EXPERT_TOPIC_ARN":         "arn:aws:sns:eu-west-1:123456789012:accelerator-expert",
    "USER_TOPIC_ARN":           "arn:aws:sns:eu-west-1:123456789012:accelerator-user",
    "HITL_REVIEW_URL":          "https://review.example.com/",
    "POWERTOOLS_SERVICE_NAME":  "accelerator-test",
    "POWERTOOLS_METRICS_NAMESPACE": "GenAIAccelerator",
})


def _ctx():
    ctx = MagicMock()
    ctx.function_name = "accelerator-hitl-notifier"
    ctx.aws_request_id = "test-request-id"
    ctx.invoked_function_arn = "arn:aws:lambda:eu-west-1:123456789012:function:test"
    return ctx


def _notify_expert_event(**overrides):
    event = {
        "action":         "notify_expert",
        "taskToken":      "task-token-xyz",
        "reviewId":       "review-001",
        "useCaseId":      "hr-assistant",
        "query":          "What is the parental leave policy?",
        "draftAnswer":    "You get 26 weeks.",
        "judgeScore":     2,
        "judgeReasoning": "Answer lacks citation.",
    }
    event.update(overrides)
    return event


def _notify_user_event(action: str = "approved", **overrides):
    event = {
        "action":   "notify_user",
        "reviewId": "review-001",
        "userId":   "user-123",
        "useCaseId": "hr-assistant",
        "decision": {
            "action":          action,
            "correctedAnswer": "You get 26 weeks of fully paid leave.",
            "sources":         ["s3://bucket/policy.pdf"],
            "reviewerNotes":   "",
        },
    }
    event.update(overrides)
    return event


# ── notify_expert ─────────────────────────────────────────────────────────────

def test_notify_expert_stores_task_token_in_ddb(monkeypatch):
    import handler
    mock_table = MagicMock()
    mock_sns   = MagicMock()
    monkeypatch.setattr("handler.get_dynamodb_resource",
                        lambda: MagicMock(Table=lambda n: mock_table))
    monkeypatch.setattr("handler.get_sns_client", lambda: mock_sns)

    result = handler.handler(_notify_expert_event(), _ctx())

    assert result["status"] == "notified"
    mock_table.update_item.assert_called_once()
    update_call = mock_table.update_item.call_args[1]
    assert update_call["Key"] == {"reviewId": "review-001"}
    assert ":token" in update_call["ExpressionAttributeValues"]
    assert update_call["ExpressionAttributeValues"][":token"] == "task-token-xyz"


def test_notify_expert_sends_sns_to_expert_topic(monkeypatch):
    import handler
    mock_sns = MagicMock()
    monkeypatch.setattr("handler.get_dynamodb_resource", lambda: MagicMock(Table=MagicMock()))
    monkeypatch.setattr("handler.get_sns_client", lambda: mock_sns)

    handler.handler(_notify_expert_event(), _ctx())

    mock_sns.publish.assert_called_once()
    publish_call = mock_sns.publish.call_args[1]
    assert publish_call["TopicArn"] == os.environ["EXPERT_TOPIC_ARN"]
    assert "review-001" in publish_call["Message"]
    assert "What is the parental leave policy?" in publish_call["Message"]


def test_notify_expert_links_to_reviewer_ui_with_review_id(monkeypatch):
    import handler
    mock_sns = MagicMock()
    monkeypatch.setattr("handler.get_dynamodb_resource", lambda: MagicMock(Table=MagicMock()))
    monkeypatch.setattr("handler.get_sns_client", lambda: mock_sns)

    handler.handler(_notify_expert_event(), _ctx())

    message = mock_sns.publish.call_args[1]["Message"]
    assert "Review URL: https://review.example.com/?reviewId=review-001" in message


def test_notify_expert_gives_the_review_window(monkeypatch):
    import handler
    monkeypatch.setattr("handler.REVIEW_HOURS", "48")
    mock_sns = MagicMock()
    monkeypatch.setattr("handler.get_dynamodb_resource", lambda: MagicMock(Table=MagicMock()))
    monkeypatch.setattr("handler.get_sns_client", lambda: mock_sns)

    handler.handler(_notify_expert_event(), _ctx())

    assert "within 48 hours" in mock_sns.publish.call_args[1]["Message"]


def test_notify_expert_appends_to_existing_query_string(monkeypatch):
    import handler
    monkeypatch.setattr("handler.HITL_REVIEW_URL", "https://portal.example.com/app?tab=hitl")
    assert handler._review_link("r 1") == "Review URL: https://portal.example.com/app?tab=hitl&reviewId=r+1"


def test_notify_expert_gives_review_id_only_when_no_ui_configured(monkeypatch):
    import handler
    monkeypatch.setattr("handler.HITL_REVIEW_URL", "")
    mock_sns = MagicMock()
    monkeypatch.setattr("handler.get_dynamodb_resource", lambda: MagicMock(Table=MagicMock()))
    monkeypatch.setattr("handler.get_sns_client", lambda: mock_sns)

    handler.handler(_notify_expert_event(), _ctx())

    message = mock_sns.publish.call_args[1]["Message"]
    assert "Review ID: review-001" in message
    assert "Review URL" not in message


def test_notify_expert_skips_sns_when_no_topic_arn(monkeypatch):
    import handler
    monkeypatch.setattr("handler.EXPERT_TOPIC_ARN", "")
    mock_sns = MagicMock()
    monkeypatch.setattr("handler.get_dynamodb_resource", lambda: MagicMock(Table=MagicMock()))
    monkeypatch.setattr("handler.get_sns_client", lambda: mock_sns)

    result = handler.handler(_notify_expert_event(), _ctx())

    mock_sns.publish.assert_not_called()
    assert result["status"] == "notified"


# ── notify_user ───────────────────────────────────────────────────────────────

def test_notify_user_approved_sends_corrected_answer(monkeypatch):
    import handler
    mock_sns = MagicMock()
    monkeypatch.setattr("handler.get_sns_client", lambda: mock_sns)

    result = handler.handler(_notify_user_event("approved"), _ctx())

    assert result["status"] == "user_notified"
    publish_call = mock_sns.publish.call_args[1]
    assert publish_call["TopicArn"] == os.environ["USER_TOPIC_ARN"]
    assert "26 weeks of fully paid leave" in publish_call["Message"]
    assert "s3://bucket/policy.pdf" in publish_call["Message"]


def test_notify_user_rejected_sends_rejection_message(monkeypatch):
    import handler
    mock_sns = MagicMock()
    monkeypatch.setattr("handler.get_sns_client", lambda: mock_sns)

    event = _notify_user_event("rejected")
    event["decision"]["reviewerNotes"] = "Outside our current policy scope."
    result = handler.handler(event, _ctx())

    assert result["status"] == "user_notified"
    publish_call = mock_sns.publish.call_args[1]
    assert "Outside our current policy scope." in publish_call["Message"]


def test_notify_user_skipped_when_no_user_topic(monkeypatch):
    import handler
    monkeypatch.setattr("handler.USER_TOPIC_ARN", "")
    mock_sns = MagicMock()
    monkeypatch.setattr("handler.get_sns_client", lambda: mock_sns)

    result = handler.handler(_notify_user_event("approved"), _ctx())

    assert result["status"] == "skipped"
    mock_sns.publish.assert_not_called()


def test_notify_user_skipped_when_no_user_id(monkeypatch):
    import handler
    mock_sns = MagicMock()
    monkeypatch.setattr("handler.get_sns_client", lambda: mock_sns)

    result = handler.handler(_notify_user_event("approved", userId=""), _ctx())

    assert result["status"] == "skipped"
    mock_sns.publish.assert_not_called()


# ── Unknown action ────────────────────────────────────────────────────────────

def test_unknown_action_returns_skipped(monkeypatch):
    import handler
    result = handler.handler({"action": "do_something_unexpected"}, _ctx())
    assert result["status"] == "skipped"
