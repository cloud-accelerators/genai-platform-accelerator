"""Unit tests for ws-handler — WebSocket $connect/$disconnect/$default lifecycle."""

import os
from unittest.mock import MagicMock, patch

os.environ.update({
    "WS_CONNECTIONS_TABLE":         "accelerator-ws-connections",
    "POWERTOOLS_SERVICE_NAME":      "accelerator-test",
    "POWERTOOLS_METRICS_NAMESPACE": "GenAIAccelerator",
    "METRICS_TABLE":                "accelerator-metrics",
})


def _ctx():
    ctx = MagicMock()
    ctx.function_name = "accelerator-ws-handler"
    ctx.function_memory_size = 128
    ctx.aws_request_id = "test-request-id"
    ctx.invoked_function_arn = "arn:aws:lambda:eu-west-1:123456789012:function:test"
    return ctx


def _event(route_key, connection_id="conn-abc", user_id="user-123"):
    return {
        "requestContext": {
            "routeKey":     route_key,
            "connectionId": connection_id,
            "authorizer":   {"claims": {"sub": user_id}},
        },
    }


# ── $connect ──────────────────────────────────────────────────────────────────

def test_connect_stores_connection_in_ddb():
    import handler
    mock_table = MagicMock()
    with patch("handler.get_dynamodb_resource") as mock_db:
        mock_db.return_value.Table.return_value = mock_table
        handler.handler(_event("$connect"), _ctx())
    mock_table.put_item.assert_called_once()
    item = mock_table.put_item.call_args[1]["Item"]
    assert item["connectionId"] == "conn-abc"
    assert item["userId"] == "user-123"
    assert "connectedAt" in item
    assert "ttl" in item


def test_connect_ttl_is_24_hours_from_now():
    import time

    import handler
    mock_table = MagicMock()
    before = int(time.time())
    with patch("handler.get_dynamodb_resource") as mock_db:
        mock_db.return_value.Table.return_value = mock_table
        handler.handler(_event("$connect"), _ctx())
    after = int(time.time())
    ttl = mock_table.put_item.call_args[1]["Item"]["ttl"]
    assert before + 86400 <= ttl <= after + 86400


def test_connect_uses_anonymous_when_no_claims():
    import handler
    event = {
        "requestContext": {
            "routeKey":     "$connect",
            "connectionId": "conn-xyz",
        },
    }
    mock_table = MagicMock()
    with patch("handler.get_dynamodb_resource") as mock_db:
        mock_db.return_value.Table.return_value = mock_table
        handler.handler(event, _ctx())
    item = mock_table.put_item.call_args[1]["Item"]
    assert item["userId"] == "anonymous"


def test_connect_returns_200():
    import handler
    with patch("handler.get_dynamodb_resource"):
        result = handler.handler(_event("$connect"), _ctx())
    assert result["statusCode"] == 200


# ── $disconnect ───────────────────────────────────────────────────────────────

def test_disconnect_deletes_connection_from_ddb():
    import handler
    mock_table = MagicMock()
    with patch("handler.get_dynamodb_resource") as mock_db:
        mock_db.return_value.Table.return_value = mock_table
        handler.handler(_event("$disconnect", connection_id="conn-abc"), _ctx())
    mock_table.delete_item.assert_called_once_with(Key={"connectionId": "conn-abc"})


def test_disconnect_does_not_call_put_item():
    import handler
    mock_table = MagicMock()
    with patch("handler.get_dynamodb_resource") as mock_db:
        mock_db.return_value.Table.return_value = mock_table
        handler.handler(_event("$disconnect"), _ctx())
    mock_table.put_item.assert_not_called()


def test_disconnect_returns_200():
    import handler
    with patch("handler.get_dynamodb_resource"):
        result = handler.handler(_event("$disconnect"), _ctx())
    assert result["statusCode"] == 200


# ── $default ──────────────────────────────────────────────────────────────────

def test_default_route_makes_no_ddb_calls():
    import handler
    mock_table = MagicMock()
    with patch("handler.get_dynamodb_resource") as mock_db:
        mock_db.return_value.Table.return_value = mock_table
        handler.handler(_event("$default"), _ctx())
    mock_table.put_item.assert_not_called()
    mock_table.delete_item.assert_not_called()


def test_default_route_returns_200():
    import handler
    with patch("handler.get_dynamodb_resource"):
        result = handler.handler(_event("$default"), _ctx())
    assert result["statusCode"] == 200


def test_default_route_replies_with_the_connection_id():
    # The client needs its own ID to send as connectionId in POST /query
    import json

    import handler
    with patch("handler.get_dynamodb_resource"):
        result = handler.handler(_event("$default", connection_id="conn-xyz"), _ctx())
    assert json.loads(result["body"]) == {"type": "connection", "connectionId": "conn-xyz"}


def test_connect_records_the_user_from_the_jwt_authorizer():
    # The $connect authorizer (cognito and oidc modes) passes the caller as
    # authorizer.sub, the same ID the REST API sees, so ownership checks match
    import handler
    mock_table = MagicMock()
    event = {"requestContext": {"routeKey": "$connect", "connectionId": "conn-abc",
                                "authorizer": {"sub": "user-123", "principalId": "user-123"}}}
    with patch("handler.get_dynamodb_resource") as mock_db:
        mock_db.return_value.Table.return_value = mock_table
        handler.handler(event, _ctx())
    assert mock_table.put_item.call_args[1]["Item"]["userId"] == "user-123"


# ── userGroups gate (ADR-023) ─────────────────────────────────────────────────

def test_connect_is_refused_outside_user_groups(monkeypatch):
    import handler
    monkeypatch.setenv("USER_GROUPS", '["genai-users"]')
    mock_table = MagicMock()
    with patch("handler.get_dynamodb_resource") as mock_db:
        mock_db.return_value.Table.return_value = mock_table
        result = handler.handler(_event("$connect"), _ctx())
    assert result["statusCode"] == 403
    mock_table.put_item.assert_not_called()


def test_connect_is_allowed_in_user_groups_from_the_jwt_authorizer(monkeypatch):
    # $connect's Lambda authorizer passes groups as JSON, as the OIDC authorizer does
    import handler
    monkeypatch.setenv("USER_GROUPS", '["genai-users"]')
    event = {"requestContext": {"routeKey": "$connect", "connectionId": "conn-abc",
                                "authorizer": {"sub": "user-123", "groups": '["genai-users"]'}}}
    mock_table = MagicMock()
    with patch("handler.get_dynamodb_resource") as mock_db:
        mock_db.return_value.Table.return_value = mock_table
        result = handler.handler(event, _ctx())
    assert result["statusCode"] == 200
    mock_table.put_item.assert_called_once()
