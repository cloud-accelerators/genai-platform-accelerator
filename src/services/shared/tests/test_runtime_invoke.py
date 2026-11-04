"""Tests for invoke_runtime_lambda and invoke_agentcore_runtime."""

import io
import json
from unittest.mock import MagicMock

RUNTIME_ARN = "arn:aws:bedrock-agentcore:eu-west-2:123456789012:runtime/rt-001"


def _lambda_client(payload: dict, function_error: str | None = None) -> MagicMock:
    resp = {"Payload": io.BytesIO(json.dumps(payload).encode())}
    if function_error:
        resp["FunctionError"] = function_error
    client = MagicMock()
    client.invoke.return_value = resp
    return client


def test_runtime_lambda_result_returned_as_is():
    from utils import invoke_runtime_lambda
    client = _lambda_client({"answer": "ok", "sources": []})
    assert invoke_runtime_lambda(client, "fn", {"q": 1}) == {"answer": "ok", "sources": []}
    kwargs = client.invoke.call_args.kwargs
    assert kwargs["FunctionName"] == "fn"
    assert kwargs["InvocationType"] == "RequestResponse"
    assert json.loads(kwargs["Payload"]) == {"q": 1}


def test_runtime_lambda_crash_becomes_error_without_details():
    from utils import invoke_runtime_lambda
    client = _lambda_client(
        {"errorType": "ClientError", "errorMessage": "not authorized", "stackTrace": ["..."]},
        function_error="Unhandled",
    )
    result = invoke_runtime_lambda(client, "accelerator-pipeline-executor", {})
    assert result == {"error": "Runtime accelerator-pipeline-executor failed",
                      "answer": "", "sources": [], "chunks": []}


def _agentcore_client(body: bytes, status: int = 200) -> MagicMock:
    client = MagicMock()
    client.invoke_agent_runtime.return_value = {
        "response": io.BytesIO(body), "statusCode": status, "contentType": "application/json",
    }
    return client


def test_agentcore_call_uses_the_api_parameter_names():
    from utils import invoke_agentcore_runtime
    client = _agentcore_client(json.dumps({"answer": "hi"}).encode())
    result = invoke_agentcore_runtime(client, RUNTIME_ARN, {"query": "q"},
                                      "0123456789abcdef0123456789abcdef", user_id="user-1")
    assert result == {"answer": "hi"}
    kwargs = client.invoke_agent_runtime.call_args.kwargs
    assert kwargs["agentRuntimeArn"] == RUNTIME_ARN
    assert kwargs["runtimeUserId"] == "user-1"
    assert len(kwargs["runtimeSessionId"]) >= 33
    assert json.loads(kwargs["payload"]) == {"query": "q"}
    assert "agentRuntimeId" not in kwargs and "sessionId" not in kwargs


def test_agentcore_session_id_is_stable_and_long_enough():
    from utils import agentcore_session_id
    assert agentcore_session_id("abc") == agentcore_session_id("abc")
    assert len(agentcore_session_id("abc")) >= 33
    assert agentcore_session_id("a") != agentcore_session_id("b")


def test_agentcore_without_user_leaves_runtime_user_out():
    from utils import invoke_agentcore_runtime
    client = _agentcore_client(b'{"answer": "hi"}')
    invoke_agentcore_runtime(client, RUNTIME_ARN, {}, "s" * 32)
    assert "runtimeUserId" not in client.invoke_agent_runtime.call_args.kwargs


def test_agentcore_error_status_or_empty_body_is_an_error():
    from utils import invoke_agentcore_runtime
    for client in (_agentcore_client(b'{"detail": "boom"}', status=500), _agentcore_client(b"")):
        result = invoke_agentcore_runtime(client, RUNTIME_ARN, {}, "s" * 32)
        assert result["error"] == "AgentCore Runtime returned no result"
        assert result["answer"] == ""
