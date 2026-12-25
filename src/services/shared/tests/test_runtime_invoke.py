"""Tests for invoke_runtime_lambda and invoke_agentcore_runtime."""

import io
import json
from unittest.mock import MagicMock

import pytest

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


# ── Throttling ────────────────────────────────────────────────────────────────

def _throttle(code: str = "TooManyRequestsException"):
    from botocore.exceptions import ClientError
    return ClientError({"Error": {"Code": code, "Message": "Rate Exceeded."}}, "Invoke")


def _no_sleep(monkeypatch) -> list:
    sleeps: list = []
    monkeypatch.setattr("utils._time.sleep", sleeps.append)
    return sleeps


def test_runtime_lambda_throttle_is_retried_with_back_off(monkeypatch):
    from utils import invoke_runtime_lambda
    sleeps = _no_sleep(monkeypatch)
    ok = _lambda_client({"answer": "ok"}).invoke.return_value
    client = MagicMock()
    client.invoke.side_effect = [_throttle(), _throttle(), ok]
    assert invoke_runtime_lambda(client, "fn", {}) == {"answer": "ok"}
    assert client.invoke.call_count == 3
    assert len(sleeps) == 2 and sleeps[0] < sleeps[1]


def test_runtime_lambda_throttle_that_never_clears_is_raised(monkeypatch):
    import pytest
    from botocore.exceptions import ClientError
    from utils import invoke_runtime_lambda
    _no_sleep(monkeypatch)
    client = MagicMock()
    client.invoke.side_effect = _throttle()
    with pytest.raises(ClientError):
        invoke_runtime_lambda(client, "fn", {})
    assert client.invoke.call_count == 5


def test_runtime_lambda_other_errors_are_not_retried(monkeypatch):
    # A read timeout or access error may mean the run started; never run it twice
    import pytest
    from botocore.exceptions import ClientError
    from utils import invoke_runtime_lambda
    sleeps = _no_sleep(monkeypatch)
    client = MagicMock()
    client.invoke.side_effect = _throttle("AccessDeniedException")
    with pytest.raises(ClientError):
        invoke_runtime_lambda(client, "fn", {})
    assert client.invoke.call_count == 1 and sleeps == []


def test_agentcore_throttle_is_retried(monkeypatch):
    from utils import invoke_agentcore_runtime
    _no_sleep(monkeypatch)
    ok = _agentcore_client(json.dumps({"answer": "ok"}).encode()).invoke_agent_runtime.return_value
    client = MagicMock()
    client.invoke_agent_runtime.side_effect = [_throttle("ThrottlingException"), ok]
    assert invoke_agentcore_runtime(client, RUNTIME_ARN, {}, "s" * 32) == {"answer": "ok"}
    assert client.invoke_agent_runtime.call_count == 2


def test_a_quick_lambda_call_retries_a_throttle(monkeypatch):
    """invoke_lambda, used between the platform's own Lambdas, such as simple-rag asking inbound-rag."""
    from utils import invoke_lambda
    _no_sleep(monkeypatch)
    ok = _lambda_client({"chunks": []}).invoke.return_value
    client = MagicMock()
    client.invoke.side_effect = [_throttle(), ok]
    assert invoke_lambda(client, "inbound-rag", {"query": "q"}) == {"chunks": []}
    assert client.invoke.call_count == 2


# ── Idle connections ──────────────────────────────────────────────────────────

def _clock(monkeypatch, start: float = 1000.0) -> list[float]:
    now = [start]
    monkeypatch.setattr("utils._time.time", lambda: now[0])
    return now


def test_a_client_idle_over_30_seconds_opens_a_new_connection(monkeypatch):
    # A NAT can drop a connection left idle, and runtime calls are never retried
    from utils import invoke_runtime_lambda
    now = _clock(monkeypatch)
    client = _lambda_client({"answer": "ok"})
    invoke_runtime_lambda(client, "fn", {})
    client.invoke.return_value = _lambda_client({"answer": "ok"}).invoke.return_value
    now[0] += 31
    invoke_runtime_lambda(client, "fn", {})
    client.close.assert_called_once()


def test_a_busy_client_keeps_its_connections(monkeypatch):
    from utils import invoke_agentcore_runtime
    now = _clock(monkeypatch)
    client = _agentcore_client(b'{"answer": "hi"}')
    for _ in range(3):
        client.invoke_agent_runtime.return_value = _agentcore_client(b'{"answer": "hi"}').invoke_agent_runtime.return_value
        invoke_agentcore_runtime(client, RUNTIME_ARN, {}, "s" * 32)
        now[0] += 29
    client.close.assert_not_called()


def test_a_new_client_isnt_closed(monkeypatch):
    from utils import drop_idle_connections
    _clock(monkeypatch)
    client = MagicMock()
    drop_idle_connections(client)
    client.close.assert_not_called()


def test_threads_sharing_an_idle_client_close_it_once(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    from utils import drop_idle_connections
    now = _clock(monkeypatch)
    client = MagicMock()
    drop_idle_connections(client)
    now[0] += 60
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda _: drop_idle_connections(client), range(8)))
    client.close.assert_called_once()


# ── What the user is told when a run fails ────────────────────────────────────


BOOKING = [{"tool": "search_documents", "input": {}}, {"tool": "my-bookings___book_flight", "input": {}}]
SEARCH_ONLY = [{"tool": "search_documents", "input": {}}, {"tool": "@search_knowledge_base", "input": {}}]


@pytest.mark.parametrize("runtime, result, warned", [
    # simple-rag can't make a change, whatever it reports
    ("simple-rag", {"error": "x"}, False),
    # An agent that reports document search alone can be asked again
    ("managed-agent", {"error": "x", "steps": SEARCH_ONLY}, False),
    ("pipeline", {"error": "x", "steps": []}, False),
    # One that called another tool, or didn't say (such as a crash), may have acted
    ("managed-agent", {"error": "x", "steps": BOOKING}, True),
    ("strands", {"error": "x"}, True),
    ("pipeline", {"error": "x", "steps": None}, True),
    ("a-runtime-added-later", {"error": "x"}, True),
])
def test_asking_again_is_suggested_only_when_the_run_cant_have_acted(runtime, result, warned):
    from utils import UNFINISHED_ERROR, runtime_failure_message
    message = runtime_failure_message(result, "req-1", runtime)
    assert message.startswith(UNFINISHED_ERROR) is warned
    assert ("try again" in message.lower()) is not warned
    assert "req-1" in message


def test_a_runtimes_own_message_for_the_user_comes_first():
    from utils import runtime_failure_message
    assert runtime_failure_message({"error": "x", "userError": "Too many turns."}, "req-1", "strands") == \
        "Too many turns."


def test_a_crashed_agent_lambda_warns_the_user():
    # An agent Lambda that crashes partway may already have acted
    from utils import UNFINISHED_ERROR, invoke_runtime_lambda, runtime_failure_message
    result = invoke_runtime_lambda(_lambda_client({"errorType": "Sandbox.Timedout"}, "Unhandled"),
                                   "accelerator-strands-agent", {})
    assert runtime_failure_message(result, "req-1", "strands").startswith(UNFINISHED_ERROR)
