"""Conversations: each is its own session, which only its owner can list, read, continue or erase."""

import time
import uuid

from boto3.dynamodb.conditions import Key

QUESTION = "How much is the home office allowance?"


def _ask(api, session_id: str | None = None) -> tuple[int, dict]:
    body = {"query": QUESTION, **({"sessionId": session_id} if session_id else {})}
    return api.call("POST", "/query?useCaseId=system-test", body)


def test_each_conversation_is_its_own_session_and_only_its_owner_sees_it(api, reviewer_api, test_use_cases,
                                                                          test_documents):
    # A question with no session starts a new one each time
    status, first = _ask(api)
    assert status == 200, first
    status, second = _ask(api)
    assert status == 200, second
    session_id = first["sessionId"]
    assert session_id and second["sessionId"] and second["sessionId"] != session_id

    try:
        # The owner lists it, titled with its first question, and reads its turns
        status, listing = api.call("GET", "/sessions")
        assert status == 200, listing
        mine = {s["sessionId"]: s for s in listing["sessions"]}
        assert session_id in mine, listing
        assert mine[session_id]["useCaseId"] == "system-test"
        assert mine[session_id]["title"] == QUESTION

        status, conversation = api.call("GET", f"/sessions/{session_id}")
        assert status == 200, conversation
        assert [t["role"] for t in conversation["turns"]] == ["user", "assistant"]
        assert conversation["turns"][0]["content"] == QUESTION

        # Someone else can't see, read, continue or erase it
        status, theirs = reviewer_api.call("GET", "/sessions")
        assert status == 200, theirs
        assert session_id not in {s["sessionId"] for s in theirs["sessions"]}
        assert reviewer_api.call("GET", f"/sessions/{session_id}")[0] == 404
        status, refused = _ask(reviewer_api, session_id)
        assert status == 404, refused
        assert reviewer_api.call("DELETE", f"/sessions/{session_id}")[0] == 404
        assert api.call("GET", f"/sessions/{session_id}")[0] == 200
    finally:
        for sid in (session_id, second["sessionId"]):
            api.call("DELETE", f"/sessions/{sid}")

    # Once erased, it's gone
    assert api.call("GET", f"/sessions/{session_id}")[0] == 404


def test_a_session_cant_move_to_another_use_case(api, test_use_cases, test_documents):
    session_id = uuid.uuid4().hex
    status, body = _ask(api, session_id)
    assert status == 200, body
    try:
        status, refused = api.call("POST", "/query?useCaseId=system-test-agent",
                                   {"query": "And for part-time staff?", "sessionId": session_id})
        assert status == 400, refused
    finally:
        api.call("DELETE", f"/sessions/{session_id}")


def test_a_bad_session_id_is_refused(api):
    status, body = _ask(api, "not a session id")
    assert status == 400, body
    assert "sessionId" in body["error"]


def test_an_agent_answer_after_its_conversation_was_deleted_doesnt_bring_it_back(api, deployment, test_use_cases,
                                                                                 test_documents):
    session_id = uuid.uuid4().hex
    status, body = api.call("POST", "/query?useCaseId=system-test-agent",
                            {"query": QUESTION, "sessionId": session_id})
    assert status == 202, body

    # Delete the conversation while the agent is still answering
    status, deleted = api.call("DELETE", f"/sessions/{session_id}")
    assert status == 200, deleted

    deadline = time.monotonic() + 240
    result: dict = {}
    while time.monotonic() < deadline:
        time.sleep(5)
        poll_status, result = api.call("GET", f"/query/{body['requestId']}")
        if poll_status < 500 and result.get("status") not in ("RUNNING", "PENDING"):
            break
    assert result.get("status") == "COMPLETED", result

    # The answer reached the caller, but the deleted conversation stays deleted
    assert api.call("GET", f"/sessions/{session_id}")[0] == 404
    table = deployment.session.resource("dynamodb").Table(deployment.names.table("conversations"))
    assert table.query(KeyConditionExpression=Key("sessionId").eq(session_id)).get("Items", []) == []
