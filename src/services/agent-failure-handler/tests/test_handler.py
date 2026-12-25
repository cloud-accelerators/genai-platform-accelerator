"""Unit tests for the agent-failure-handler Lambda."""

import json
import os
from unittest.mock import MagicMock, patch

os.environ.update({
    "ASYNC_RESULTS_TABLE":          "accelerator-async-results",
    "METRICS_TABLE":                "accelerator-metrics",
    "POWERTOOLS_SERVICE_NAME":      "accelerator-test",
    "POWERTOOLS_METRICS_NAMESPACE": "GenAIAccelerator",
})

def _ctx():
    ctx = MagicMock()
    ctx.function_name = "accelerator-agent-failure-handler"
    ctx.function_memory_size = 512
    ctx.aws_request_id = "test-request-id"
    ctx.invoked_function_arn = "arn:aws:lambda:eu-west-1:123456789012:function:test"
    return ctx

def _make_event(request_id="req-123", connection_id=None, error_field="dispatchError"):
    event = {"requestId": request_id, "userId": "user-123", error_field: {"Error": "States.TaskFailed"}}
    if connection_id:
        event["connectionId"] = connection_id
    return event

def test_writes_failed_status_to_ddb():
    import handler

    put_calls = []

    mock_table = MagicMock()
    mock_table.put_item.side_effect = lambda Item: put_calls.append(Item)

    with patch("handler.get_dynamodb_resource") as mock_db:
        mock_db.return_value.Table.return_value = mock_table
        handler.handler(_make_event(), _ctx())

    assert len(put_calls) == 1
    item = put_calls[0]
    assert item["requestId"] == "req-123"
    assert item["status"] == "FAILED"
    assert "ttl" in item

def test_returns_original_event():
    import handler

    event = _make_event(request_id="req-456")
    with patch("handler.get_dynamodb_resource"):
        result = handler.handler(event, _ctx())

    assert result["requestId"] == "req-456"

def test_pushes_websocket_notification_when_connection_id_set():
    import handler

    os.environ["WS_CALLBACK_URL"] = "https://ws.execute-api.region.amazonaws.com/live"
    mock_ws = MagicMock()
    posted = []
    mock_ws.post_to_connection.side_effect = lambda ConnectionId, Data: posted.append(
        (ConnectionId, json.loads(Data))
    )

    with patch("handler.get_dynamodb_resource"), \
         patch("handler.boto3.client", return_value=mock_ws):
        handler.handler(_make_event(connection_id="conn-abc"), _ctx())

    assert len(posted) == 1
    conn_id, payload = posted[0]
    assert conn_id == "conn-abc"
    assert payload["status"] == "FAILED"
    assert "requestId" in payload

    del os.environ["WS_CALLBACK_URL"]

def test_skips_websocket_when_no_connection_id():
    import handler

    os.environ["WS_CALLBACK_URL"] = "https://ws.execute-api.region.amazonaws.com/live"
    with patch("handler.get_dynamodb_resource"), \
         patch("handler.boto3.client") as mock_boto:
        handler.handler(_make_event(), _ctx())
        mock_boto.assert_not_called()

    del os.environ["WS_CALLBACK_URL"]

def test_handles_postprocess_error_field():
    import handler

    event = _make_event(error_field="postProcessError")
    with patch("handler.get_dynamodb_resource") as mock_db:
        mock_table = MagicMock()
        mock_db.return_value.Table.return_value = mock_table
        handler.handler(event, _ctx())

    mock_table.put_item.assert_called_once()
    item = mock_table.put_item.call_args[1]["Item"]
    assert item["status"] == "FAILED"
    assert item["userId"] == "user-123"   # only who asked can poll for it


def test_never_tells_the_user_to_retry():
    # The workflow can fail after the agent has acted, such as when post-processing
    # crashes, so a retry could book twice
    import handler
    put_calls, posted = [], []
    mock_table = MagicMock()
    mock_table.put_item.side_effect = lambda Item: put_calls.append(Item)
    ws = MagicMock()
    ws.post_to_connection.side_effect = lambda **kw: posted.append(json.loads(kw["Data"]))
    with patch("handler.get_dynamodb_resource") as mock_db, patch("handler.boto3.client", return_value=ws), \
            patch.dict(os.environ, {"WS_CALLBACK_URL": "https://ws.example.com/prod"}):
        mock_db.return_value.Table.return_value = mock_table
        handler.handler(_make_event(connection_id="conn-1", error_field="postProcessError"), _ctx())
    for message in (put_calls[0]["error"], posted[0]["error"]):
        assert message == handler.UNFINISHED_ERROR
        assert "retry" not in message.lower() and "check whether" in message.lower()
