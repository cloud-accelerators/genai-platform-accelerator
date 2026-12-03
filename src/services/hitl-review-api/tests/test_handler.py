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

GENERAL = "How much annual leave do staff get?"


@pytest.fixture(autouse=True)
def pii():
    """What Comprehend finds: nothing, unless a test changes it."""
    with patch("handler.find_pii", return_value=[]) as find:
        yield find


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
        result = handler.handler(_event("PUT", review_id="rev-001", body={"action": "approve", "knowledgeQuestion": GENERAL}), _ctx())

    assert result["statusCode"] == 200
    output = json.loads(mock_sfn.return_value.send_task_success.call_args.kwargs["output"])
    assert output["correctedAnswer"] == "Employees get 25 days."
    assert output["correction"]["correctedAnswer"] == "Employees get 25 days."
    # The workflow saves it, not this Lambda
    mock_s3.return_value.put_object.assert_not_called()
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
                   body={"action": "approve", "correctedAnswer": "Employees get 28 days.",
                         "knowledgeQuestion": GENERAL}),
            _ctx(),
        )

    assert result["statusCode"] == 200
    output = json.loads(mock_sfn.return_value.send_task_success.call_args.kwargs["output"])
    assert output["correctedAnswer"] == "Employees get 28 days."
    assert output["correction"]["correctedAnswer"] == "Employees get 28 days."
    mock_s3.return_value.put_object.assert_not_called()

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

def test_approving_a_review_with_no_workflow_saves_the_correction_itself():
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
                   body={"action": "approve", "correctedAnswer": "Employees get 25 days.",
                         "knowledgeQuestion": GENERAL}),
            _ctx(),
        )
    assert result["statusCode"] == 200
    call_kwargs = mock_s3_client.put_object.call_args.kwargs
    assert "corrections/rev-001.json" in call_kwargs.get("Key", "")

def _approve_failing(sfn_error: str | None = None, s3_error: bool = False, release_fails: bool = False,
                     item: dict | None = None):
    """Approve and add to the knowledge base, with the workflow or S3 failing."""
    import handler
    table = MagicMock()
    # The claim, then putting the review back (the answer needs no second update)
    table.update_item.side_effect = [{}] + (
        [RuntimeError("DynamoDB unavailable")] if release_fails else [{}])
    table.get_item.return_value = {"Item": item or {**SAMPLE_ITEM, "taskToken": "token-1"}}
    with patch("handler.get_dynamodb_resource") as mock_db, \
         patch("handler.get_s3_client") as mock_s3, \
         patch("handler.get_sfn_client") as mock_sfn, \
         patch.object(handler.metrics, "add_metric") as metric:
        mock_db.return_value.Table.return_value = table
        if sfn_error:
            mock_sfn.return_value.send_task_success.side_effect = ClientError(
                {"Error": {"Code": sfn_error, "Message": "failed"}}, "SendTaskSuccess")
        if s3_error:
            mock_s3.return_value.put_object.side_effect = ClientError(
                {"Error": {"Code": "AccessDenied", "Message": "denied"}}, "PutObject")
        result = handler.handler(
            _event("PUT", review_id="rev-001",
                   body={"action": "approve", "correctedAnswer": "Employees get 26 days.",
                         "knowledgeQuestion": GENERAL}),
            _ctx(),
        )
    return result, table, mock_s3.return_value, mock_sfn.return_value, metric


def _released(table: MagicMock) -> bool:
    last = table.update_item.call_args_list[-1].kwargs
    return last["ExpressionAttributeValues"].get(":pending") == "PENDING" and "REMOVE" in last["UpdateExpression"]


@pytest.mark.parametrize("code", ["ServiceUnavailable", "InvalidToken", "ThrottlingException"])
def test_an_approval_the_workflow_doesnt_get_adds_nothing_to_the_knowledge_base(code):
    # The bug in #515: the correction was saved before the workflow was resumed
    result, table, s3, _, _ = _approve_failing(sfn_error=code)
    assert result["statusCode"] == 500
    assert "nothing was applied" in json.loads(result["body"])["error"]
    assert _released(table)
    s3.put_object.assert_not_called()


def test_after_the_review_window_a_correction_that_cant_be_saved_puts_the_review_back():
    result, table, s3, _, _ = _approve_failing(sfn_error="TaskTimedOut", s3_error=True)
    assert result["statusCode"] == 500
    s3.put_object.assert_called_once()
    assert _released(table)


def test_a_review_with_no_workflow_whose_correction_cant_be_saved_is_put_back():
    result, table, _, sfn, _ = _approve_failing(s3_error=True, item=SAMPLE_ITEM)
    assert result["statusCode"] == 500
    sfn.send_task_success.assert_not_called()
    assert _released(table)


def test_a_review_that_cant_be_put_back_says_so_and_adds_nothing():
    result, _, s3, _, metric = _approve_failing(sfn_error="ServiceUnavailable", release_fails=True)
    assert result["statusCode"] == 500
    assert "could not be completed or put back" in json.loads(result["body"])["error"]
    s3.put_object.assert_not_called()
    assert "HITLReleaseFailed" in [c.args[0] for c in metric.call_args_list]


def test_approving_without_adding_sends_no_correction_to_the_workflow():
    result, _, s3, sfn = _decide_with({"action": "approve"}, {**SAMPLE_ITEM, "taskToken": "token-1"})
    assert result["statusCode"] == 200
    assert "correction" not in json.loads(sfn.send_task_success.call_args.kwargs["output"])
    s3.put_object.assert_not_called()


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


# ── Adding an answer to the knowledge base ────────────────────────────────────
# Other users can be shown an added question and answer

PERSONAL = {**SAMPLE_ITEM, "query": "I'm Anna Fairweather. How much leave do I get?", "userId": "asker",
            "taskToken": "token-1"}


def _decide_with(body: dict, item: dict | None = None):
    import handler
    table = MagicMock()
    table.get_item.return_value = {"Item": item or PERSONAL}
    with patch("handler.get_dynamodb_resource") as mock_db, patch("handler.get_s3_client") as mock_s3, \
         patch("handler.get_sfn_client") as mock_sfn:
        mock_db.return_value.Table.return_value = table
        result = handler.handler(_event("PUT", review_id="rev-001", body=body), _ctx())
    return result, table, mock_s3.return_value, mock_sfn.return_value


def _finds(**found):
    """Comprehend finding each type (with its score) in any text that contains the word."""
    return lambda text: [{"Type": kind, "Score": score, "BeginOffset": 0, "EndOffset": 1}
                         for word, (kind, score) in found.items() if word in text]


def test_approving_without_a_general_question_adds_nothing_but_still_answers_the_user(pii):
    result, table, s3, sfn = _decide_with({"action": "approve", "reviewerNotes": "For Anna only"})
    assert result["statusCode"] == 200
    s3.put_object.assert_not_called()
    pii.assert_not_called()
    sfn.send_task_success.assert_called_once()
    assert "knowledgeQuestion" not in table.update_item.call_args_list[0].kwargs["UpdateExpression"]


def test_only_what_indexing_needs_is_saved_never_the_askers_question_or_the_notes():
    _, table, _, sfn = _decide_with({"action": "approve", "knowledgeQuestion": f"  {GENERAL} ",
                                     "reviewerNotes": "Anna asked twice"})
    saved = json.loads(sfn.send_task_success.call_args.kwargs["output"])["correction"]
    assert "Anna" not in json.dumps(saved)
    assert saved == {"reviewId": "rev-001", "useCaseId": "hr-assistant", "knowledgeQuestion": GENERAL,
                                 "correctedAnswer": "Employees get 25 days.", "sources": []}
    assert table.update_item.call_args_list[0].kwargs["ExpressionAttributeValues"][":question"] == GENERAL


@pytest.mark.parametrize("kind", ["NAME", "EMAIL", "PHONE", "ADDRESS", "PASSPORT_NUMBER"])
def test_a_question_with_personal_details_is_refused_before_anything_is_decided(pii, kind):
    pii.side_effect = _finds(Anna=(kind, 0.99))
    result, table, s3, sfn = _decide_with({"action": "approve", "knowledgeQuestion": "How much leave does Anna get?"})
    assert result["statusCode"] == 400
    message = json.loads(result["body"])["error"]
    assert message.startswith("knowledgeQuestion") and kind in message and "Anna" not in message
    table.update_item.assert_not_called()
    s3.put_object.assert_not_called()
    sfn.send_task_success.assert_not_called()


@pytest.mark.parametrize("found", [("DATE_TIME", 0.99), ("URL", 0.99), ("NAME", 0.3)])
def test_dates_web_addresses_and_unlikely_matches_are_allowed_in_a_question(pii, found):
    pii.side_effect = _finds(nine=found)
    assert _decide_with({"action": "approve", "knowledgeQuestion": "Are offices open at nine?"})[0]["statusCode"] == 200


@pytest.mark.parametrize("corrected", [True, False], ids=["corrected", "draft"])
def test_an_answer_with_high_risk_details_is_refused_whether_corrected_or_the_draft(pii, corrected):
    pii.side_effect = _finds(**{"4929": ("CREDIT_DEBIT_NUMBER", 0.99)})
    answer = "Your card 4929 is on file."
    body = {"action": "approve", "knowledgeQuestion": GENERAL, **({"correctedAnswer": answer} if corrected else {})}
    result, table, _, _ = _decide_with(body, PERSONAL if corrected else {**PERSONAL, "draftAnswer": answer})
    assert result["statusCode"] == 400
    message = json.loads(result["body"])["error"]
    assert message.startswith("The answer") and "4929" not in message
    table.update_item.assert_not_called()


def test_contact_details_are_allowed_in_an_answer(pii):
    pii.side_effect = _finds(**{"hr@example.com": ("EMAIL", 0.99), "Sam": ("NAME", 0.99)})
    assert _decide_with({"action": "approve", "knowledgeQuestion": GENERAL,
                         "correctedAnswer": "Ask Sam at hr@example.com."})[0]["statusCode"] == 200


def test_nothing_is_added_or_decided_if_the_check_fails_and_the_text_isnt_logged(pii):
    pii.side_effect = RuntimeError("couldn't read: How much leave does Anna get?")
    with patch("handler.logger") as logger:
        result, table, s3, _ = _decide_with({"action": "approve", "knowledgeQuestion": "How much leave does Anna get?"})
    assert result["statusCode"] == 503
    assert "Anna" not in str(logger.mock_calls) + result["body"]
    table.update_item.assert_not_called()
    s3.put_object.assert_not_called()


@pytest.mark.parametrize("question", ["", "   "])
def test_a_blank_question_is_refused_not_taken_as_dont_add(question):
    result, table, _, _ = _decide_with({"action": "approve", "knowledgeQuestion": question})
    assert result["statusCode"] == 400
    table.update_item.assert_not_called()


def test_a_rejected_answer_is_never_added(pii):
    result, _, s3, _ = _decide_with({"action": "reject", "knowledgeQuestion": GENERAL})
    assert result["statusCode"] == 200
    pii.assert_not_called()
    s3.put_object.assert_not_called()


def test_a_reviewer_cant_check_text_on_their_own_review_or_one_already_decided(pii):
    body = {"action": "approve", "knowledgeQuestion": GENERAL}
    assert _decide_with(body, {**PERSONAL, "userId": "reviewer-1"})[0]["statusCode"] == 403
    _decide_with(body, {**PERSONAL, "status": "APPROVED"})
    pii.assert_not_called()


def test_every_type_checked_for_is_one_comprehend_returns():
    """A type name Comprehend doesn't use would never match, with no error."""
    import boto3
    import handler
    model = boto3.client("comprehend", region_name="eu-west-1").meta.service_model
    types = set(model.operation_model("DetectPiiEntities").output_shape.members["Entities"].member.members["Type"].enum)
    assert types >= handler.REFUSED_IN_ANSWER | handler.ALLOWED_IN_QUESTION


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
                   body={"action": "approve", "correctedAnswer": "Employees get 25 days.",
                         "knowledgeQuestion": GENERAL}),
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
    s3.put_object.assert_not_called()           # the workflow saves it once resumed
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
                   body={"action": "approve", "correctedAnswer": "Employees get 25 days.",
                         "knowledgeQuestion": GENERAL}),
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
    ('{"action": "approve", "knowledgeQuestion": 340}', "knowledgeQuestion must be a string"),
    (json.dumps({"action": "approve", "knowledgeQuestion": "x" * 1_001}),
     "knowledgeQuestion must be at most 1,000 characters"),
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
