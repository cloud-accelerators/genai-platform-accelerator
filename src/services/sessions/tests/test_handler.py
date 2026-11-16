"""Unit tests for the sessions Lambda — list, read and erase the caller's own conversations."""

import json
import os
from unittest.mock import MagicMock, patch

import boto3
import pytest
from moto import mock_aws

os.environ.update({
    "CONVERSATION_TABLE":           "accelerator-conversations",
    "POWERTOOLS_SERVICE_NAME":      "accelerator-test",
    "POWERTOOLS_METRICS_NAMESPACE": "GenAIAccelerator",
    "METRICS_TABLE":                "accelerator-metrics",
    "AWS_DEFAULT_REGION":           "eu-west-1",
})


def _ctx():
    ctx = MagicMock()
    ctx.function_name = "accelerator-sessions"
    ctx.function_memory_size = 128
    ctx.aws_request_id = "test-request-id"
    ctx.invoked_function_arn = "arn:aws:lambda:eu-west-1:123456789012:function:test"
    return ctx


def _event(session_id=None, user_id="user-123", method="DELETE", query=None):
    event = {
        "httpMethod": method,
        "requestContext": {"authorizer": {"claims": {"sub": user_id}}},
    }
    if session_id is not None:
        event["pathParameters"] = {"sessionId": session_id}
    if query is not None:
        event["queryStringParameters"] = query
    return event


@pytest.fixture
def table():
    """The conversations table, as Foundation creates it, with the byUser index."""
    with mock_aws():
        ddb = boto3.resource("dynamodb", region_name="eu-west-1")
        t = ddb.create_table(
            TableName="accelerator-conversations",
            KeySchema=[{"AttributeName": "sessionId", "KeyType": "HASH"},
                       {"AttributeName": "turnIndex", "KeyType": "RANGE"}],
            AttributeDefinitions=[{"AttributeName": "sessionId", "AttributeType": "S"},
                                  {"AttributeName": "turnIndex", "AttributeType": "N"},
                                  {"AttributeName": "userId", "AttributeType": "S"},
                                  {"AttributeName": "updatedAt", "AttributeType": "S"}],
            GlobalSecondaryIndexes=[{
                "IndexName": "byUser",
                "KeySchema": [{"AttributeName": "userId", "KeyType": "HASH"},
                              {"AttributeName": "updatedAt", "KeyType": "RANGE"}],
                "Projection": {"ProjectionType": "ALL"},
            }],
            BillingMode="PAY_PER_REQUEST",
        )
        with patch("utils.get_dynamodb_resource", return_value=ddb):
            yield t


def _conversation(session_id, user_id, use_case="hr-assistant", question="How many days leave?"):
    from utils import ConversationStore
    store = ConversationStore(session_id)
    store.claim(user_id, use_case, question)
    store.append("user", question)
    store.append("assistant", "25 days.")
    return store


def _body(result):
    return json.loads(result["body"])


# ── Listing ───────────────────────────────────────────────────────────────────

def test_lists_only_the_callers_conversations_newest_first(table):
    import handler
    _conversation("s-old", "user-123", question="First question")
    _conversation("s-other", "someone-else")
    _conversation("s-new", "user-123", use_case="it-helpdesk", question="Second question")
    result = handler.handler(_event(method="GET"), _ctx())
    assert result["statusCode"] == 200
    sessions = _body(result)["sessions"]
    assert [s["sessionId"] for s in sessions] == ["s-new", "s-old"]
    assert sessions[0]["useCaseId"] == "it-helpdesk"
    assert sessions[0]["title"] == "Second question"
    assert set(sessions[0]) == {"sessionId", "useCaseId", "title", "createdAt", "updatedAt"}


def test_listing_keeps_to_the_limit(table):
    import handler
    for i in range(3):
        _conversation(f"s-{i}", "user-123")
    assert _body(handler.handler(_event(method="GET", query={"limit": "2"}), _ctx()))["count"] == 2


@pytest.mark.parametrize("limit", ["0", "101", "ten"])
def test_listing_refuses_a_bad_limit(table, limit):
    import handler
    result = handler.handler(_event(method="GET", query={"limit": limit}), _ctx())
    assert result["statusCode"] == 400


def test_listing_leaves_out_expired_conversations(table):
    import handler
    _conversation("s-expired", "user-123")
    table.update_item(Key={"sessionId": "s-expired", "turnIndex": -1},
                      UpdateExpression="SET #t = :t", ExpressionAttributeNames={"#t": "ttl"},
                      ExpressionAttributeValues={":t": 1})
    assert _body(handler.handler(_event(method="GET"), _ctx()))["sessions"] == []


def test_listing_is_behind_user_groups(table, monkeypatch):
    import handler
    monkeypatch.setenv("USER_GROUPS", "[\"staff\"]")
    assert handler.handler(_event(method="GET"), _ctx())["statusCode"] == 403


def test_listing_while_the_index_is_still_being_built_says_so(table):
    import handler
    from botocore.exceptions import ClientError
    building = ClientError({"Error": {"Code": "ValidationException",
                                      "Message": "Cannot read from backfilling global secondary index: byUser"}},
                           "Query")
    with patch("handler.ConversationStore.list_for", side_effect=building):
        result = handler.handler(_event(method="GET"), _ctx())
    assert result["statusCode"] == 503
    assert "try again in a few minutes" in _body(result)["error"]


# ── Reading one ───────────────────────────────────────────────────────────────

def test_reads_the_callers_conversation_with_its_turns(table):
    import handler
    _conversation("s-1", "user-123")
    result = handler.handler(_event("s-1", method="GET"), _ctx())
    assert result["statusCode"] == 200
    body = _body(result)
    assert body["useCaseId"] == "hr-assistant"
    assert [(t["role"], t["content"]) for t in body["turns"]] == [
        ("user", "How many days leave?"), ("assistant", "25 days.")]


def test_someone_elses_conversation_is_not_found(table):
    import handler
    _conversation("s-1", "someone-else")
    assert handler.handler(_event("s-1", method="GET"), _ctx())["statusCode"] == 404


def test_a_conversation_that_doesnt_exist_is_not_found(table):
    import handler
    assert handler.handler(_event("s-none", method="GET"), _ctx())["statusCode"] == 404


# ── Erasing ───────────────────────────────────────────────────────────────────

def test_missing_session_id_returns_400(table):
    import handler
    assert handler.handler(_event(), _ctx())["statusCode"] == 400


def test_erases_the_turns_and_the_session_record(table):
    import handler
    _conversation("s-1", "user-123")
    result = handler.handler(_event("s-1"), _ctx())
    assert result["statusCode"] == 200
    assert _body(result)["deleted"] is True
    assert table.scan()["Items"] == []


def test_wont_erase_someone_elses_conversation(table):
    import handler
    _conversation("s-1", "someone-else")
    assert handler.handler(_event("s-1"), _ctx())["statusCode"] == 404
    assert len(table.scan()["Items"]) == 3


def test_erasing_again_still_succeeds(table):
    import handler
    _conversation("s-1", "user-123")
    handler.handler(_event("s-1"), _ctx())
    assert handler.handler(_event("s-1"), _ctx())["statusCode"] == 200


def test_erasure_isnt_behind_user_groups(table, monkeypatch):
    import handler
    monkeypatch.setenv("USER_GROUPS", "[\"staff\"]")
    _conversation("s-1", "user-123")
    assert handler.handler(_event("s-1"), _ctx())["statusCode"] == 200


def test_store_error_returns_500(table):
    import handler
    store = MagicMock()
    store.record.return_value = None
    store.clear.side_effect = Exception("DynamoDB unavailable")
    with patch("handler.ConversationStore", return_value=store):
        assert handler.handler(_event("s-1"), _ctx())["statusCode"] == 500


# ── AgentCore Memory ──────────────────────────────────────────────────────────

def test_erases_the_callers_agentcore_memory_for_the_session(table):
    import handler
    _conversation("s-1", "sub-999")
    memory = MagicMock()
    memory.erase_session.return_value = {"events": 4, "memories": 2}
    with patch("handler.AgentCoreMemoryStore", return_value=memory):
        body = _body(handler.handler(_event("s-1", user_id="sub-999"), _ctx()))
    memory.erase_session.assert_called_once_with("s-1", "sub-999")
    assert body["memoryEventsDeleted"] == 4 and body["memoriesDeleted"] == 2


def test_reports_zero_when_agentcore_memory_is_off(table):
    import handler
    body = _body(handler.handler(_event("s-1"), _ctx()))
    assert body["memoryEventsDeleted"] == 0 and body["memoriesDeleted"] == 0


def test_doesnt_erase_memory_without_a_signed_in_caller(table):
    import handler
    event = {"httpMethod": "DELETE", "pathParameters": {"sessionId": "s-1"}, "requestContext": {}}
    memory = MagicMock()
    with patch("handler.AgentCoreMemoryStore", return_value=memory):
        handler.handler(event, _ctx())
    memory.erase_session.assert_not_called()


def test_memory_erasure_error_returns_500_so_it_can_be_retried(table):
    import handler
    memory = MagicMock()
    memory.erase_session.side_effect = RuntimeError("AgentCore unavailable")
    with patch("handler.AgentCoreMemoryStore", return_value=memory):
        assert handler.handler(_event("s-1"), _ctx())["statusCode"] == 500
