"""A low-scored answer goes to human review, and a decision finishes it.

system-test-hitl has a judge threshold of 6, above the top score of 5, so every
answer escalates. The test user asks; the test reviewer decides, because no one
may decide a review of their own question. The asker's conversation shows the
answer as waiting for review, then the decision. An approved answer is added to
the knowledge base only with a general question, without personal details, and
only once the approval has gone through: the review's workflow saves it, and the
feedback loop adds it only while the review approves it.
"""

import json
import time

import pytest
from botocore.exceptions import ClientError

CORRECTION = "The home office allowance is 340 pounds, claimed through the Copperfield expenses portal."
GENERAL_QUESTION = "How much is the allowance for working from home?"


def _escalate_and_find_review(api, question: str) -> tuple[dict, dict]:
    """Ask the always-escalating use case; return the answer and its pending review."""
    result = api.ask("system-test-hitl", question)
    assert result.get("escalated") is True, result
    for _ in range(20):
        _, queue = api.call("GET", "/hitl")
        review = next((i for i in queue.get("items", []) if i.get("requestId") == result.get("requestId")), None)
        if review:
            return result, review
        time.sleep(3)
    pytest.fail(f"no review was opened for request {result.get('requestId')}")


def _decide(api, review_id: str, decision: dict) -> tuple[int, dict]:
    """Send a reviewer's decision, retrying while the review isn't ready.

    The review record is written a moment before its workflow stores the
    callback token, and the API answers 409 until then, as a reviewer's UI sees.
    """
    for _ in range(20):
        status, body = api.call("PUT", f"/hitl/{review_id}", decision)
        if status != 409:
            return status, body
        time.sleep(3)
    return status, body


def _answer_in_conversation(api, result: dict) -> dict:
    """The asker's conversation turn holding the answer to that request."""
    status, conversation = api.call("GET", f"/sessions/{result['sessionId']}")
    assert status == 200, conversation
    turn = next((t for t in conversation["turns"] if t.get("requestId") == result["requestId"]), None)
    assert turn, f"the answer isn't in the conversation: {conversation}"
    return turn


def _wait_for_saved_correction(s3, bucket: str, key: str, timeout: int = 60) -> dict:
    """The correction the review's workflow saves, a moment after the decision."""
    deadline = time.monotonic() + timeout
    while True:
        try:
            return json.loads(s3.get_object(Bucket=bucket, Key=key)["Body"].read())
        except ClientError as exc:
            if exc.response["Error"]["Code"] != "NoSuchKey" or time.monotonic() > deadline:
                raise
        time.sleep(3)


def _wait_for_status(api, review_id: str, wanted: str, timeout: int = 120) -> dict:
    deadline = time.monotonic() + timeout
    item: dict = {}
    while time.monotonic() < deadline:
        _, item = api.call("GET", f"/hitl/{review_id}")
        if item.get("status") == wanted:
            break
        time.sleep(5)
    return item


@pytest.fixture(scope="module")
def approved(api, reviewer_api, test_use_cases, test_documents):
    result, review = _escalate_and_find_review(api, "How much is the home office allowance?")
    waiting = _answer_in_conversation(api, result)
    # The asker, an administrator, can't decide it; nothing is claimed by trying
    own_status, own_body = _decide(api, review["reviewId"], {"action": "approve", "reviewerNotes": "Self-review"})
    # A made-up person's name and email in the question: refused, with nothing decided
    refused = _decide(reviewer_api, review["reviewId"], {
        "action": "approve", "correctedAnswer": CORRECTION,
        "knowledgeQuestion": "How much does Anna Fairweather (anna.fairweather@example.com) get?"})
    pending = api.call("GET", f"/hitl/{review['reviewId']}")[1]
    status, body = _decide(reviewer_api, review["reviewId"], {
        "action": "approve", "correctedAnswer": CORRECTION, "reviewerNotes": "System test",
        "knowledgeQuestion": GENERAL_QUESTION})
    review = {**review, "refused": refused, "statusAfterRefusal": pending.get("status")}
    return review, status, body, own_status, own_body, result, waiting


def test_low_score_answer_is_escalated_for_review(approved):
    review, *_ = approved
    assert review["useCaseId"] == "system-test-hitl"


def test_no_one_decides_a_review_of_their_own_question(approved):
    _, _, _, own_status, own_body, *_ = approved
    assert own_status == 403, own_body
    assert "your own question" in own_body.get("error", ""), own_body


def test_a_question_with_personal_details_is_refused_and_nothing_is_decided(approved):
    review, *_ = approved
    status, body = review["refused"]
    assert status == 400, body
    assert "EMAIL" in body["error"] and "fairweather" not in body["error"].lower(), body
    assert review["statusAfterRefusal"] == "PENDING"


def test_approval_is_recorded(approved):
    _, status, body, *_ = approved
    assert status == 200, body
    assert body.get("status") == "APPROVED", body


def test_the_conversation_keeps_what_the_asker_was_told_while_it_waits(approved):
    *_, result, waiting = approved
    assert waiting["review"] == "PENDING", waiting
    assert waiting["content"] == result["answer"], waiting   # the escalation message, not the draft


def test_the_approved_answer_appears_in_the_askers_conversation(approved, api):
    *_, result, _ = approved
    turn = _answer_in_conversation(api, result)
    assert turn["review"] == "APPROVED", turn
    assert turn["content"] == CORRECTION, turn
    assert turn["reviewerNotes"] == "System test", turn


def test_approved_correction_reaches_the_feedback_loop(approved, api, deployment):
    review, *_ = approved
    s3 = deployment.session.client("s3")
    bucket, key = deployment.names.bucket("feedback"), f"corrections/{review['reviewId']}.json"
    # The workflow's SaveCorrection step writes it, once it has the approval
    saved = _wait_for_saved_correction(s3, bucket, key)
    # The general question, and neither the asker's own nor the reviewer's notes
    assert saved["knowledgeQuestion"] == GENERAL_QUESTION
    assert review["query"] not in json.dumps(saved) and "System test" not in json.dumps(saved), sorted(saved)
    item = _wait_for_status(api, review["reviewId"], "RESOLVED")
    assert item.get("status") == "RESOLVED", f"the feedback loop didn't index the correction: {item.get('status')}"

    # Listed with the general question. Removing it deletes its saved copy too
    path = "/registry/system-test-hitl/corrections"
    listed = {c["reviewId"]: c["question"] for c in api.call("GET", path)[1]["corrections"]}
    assert listed.get(review["reviewId"]) == GENERAL_QUESTION, listed
    status, body = api.call("DELETE", f"{path}/{review['reviewId']}")
    assert status == 200, body
    with pytest.raises(ClientError) as gone:
        s3.head_object(Bucket=bucket, Key=key)
    assert gone.value.response["Error"]["Code"] == "404"


def test_an_answer_approved_without_a_general_question_isnt_added(api, reviewer_api, deployment, test_use_cases,
                                                                  test_documents):
    result, review = _escalate_and_find_review(api, "How do I claim the home office allowance?")
    status, body = _decide(reviewer_api, review["reviewId"], {"action": "approve", "correctedAnswer": CORRECTION})
    assert status == 200, body
    assert _answer_in_conversation(api, result)["content"] == CORRECTION   # the user still gets it
    time.sleep(15)   # time for the feedback loop to have run, had there been anything to add
    assert api.call("GET", f"/hitl/{review['reviewId']}")[1]["status"] == "APPROVED"
    with pytest.raises(ClientError) as missing:
        deployment.session.client("s3").head_object(
            Bucket=deployment.names.bucket("feedback"), Key=f"corrections/{review['reviewId']}.json")
    assert missing.value.response["Error"]["Code"] == "404"


@pytest.fixture(scope="module")
def rejected(api, reviewer_api, test_use_cases, test_documents):
    result, review = _escalate_and_find_review(api, "When must remote staff be on the team chat?")
    status, body = _decide(reviewer_api, review["reviewId"], {"action": "reject", "reviewerNotes": "System test"})
    return result, review, status, body


def test_rejection_finishes_the_review(api, rejected):
    result, _, status, body = rejected
    assert status == 200, body
    assert body.get("status") == "REJECTED", body
    # The asker's conversation says it couldn't be confirmed, with the reviewer's notes
    turn = _answer_in_conversation(api, result)
    assert turn["review"] == "REJECTED", turn
    assert turn["reviewerNotes"] == "System test", turn
    assert turn["content"] != result["answer"], turn


def test_a_correction_saved_for_a_rejected_review_is_never_added(api, rejected, deployment):
    # As if a decision had saved it and then not gone through: the feedback loop
    # reads the review first, and adds nothing it doesn't approve
    _, review, status, _ = rejected
    assert status == 200
    s3 = deployment.session.client("s3")
    bucket, key = deployment.names.bucket("feedback"), f"corrections/{review['reviewId']}.json"
    s3.put_object(Bucket=bucket, Key=key, ContentType="application/json", Body=json.dumps({
        "reviewId": review["reviewId"], "useCaseId": "system-test-hitl",
        "knowledgeQuestion": GENERAL_QUESTION, "correctedAnswer": CORRECTION, "sources": []}))
    try:
        time.sleep(15)   # time for the feedback loop to have run
        assert api.call("GET", f"/hitl/{review['reviewId']}")[1]["status"] == "REJECTED"
        listed = [c["reviewId"] for c in api.call("GET", "/registry/system-test-hitl/corrections")[1]["corrections"]]
        assert review["reviewId"] not in listed
    finally:
        s3.delete_object(Bucket=bucket, Key=key)
