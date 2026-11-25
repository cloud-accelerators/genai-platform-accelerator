"""Unit tests for agent-dispatcher — runtime routing."""

import os
from unittest.mock import MagicMock

os.environ.update({
    "POWERTOOLS_SERVICE_NAME":      "accelerator-test",
    "POWERTOOLS_METRICS_NAMESPACE": "GenAIAccelerator",
    "METRICS_TABLE":                "accelerator-metrics",
})


def _ctx():
    ctx = MagicMock()
    ctx.function_name = "accelerator-agent-dispatcher"
    ctx.function_memory_size = 256
    ctx.aws_request_id = "test-request-id"
    ctx.invoked_function_arn = "arn:aws:lambda:eu-west-1:123456789012:function:test"
    return ctx


def _base_event(**overrides):
    event = {
        "requestId": "req-001",
        "query": "What is the vacation policy?",
        "userId": "user-123",
        "useCaseId": "hr-assistant",
        "sessionId": "session-abc",
        "runtime": "pipeline",
    }
    event.update(overrides)
    return event


# ── Routing ───────────────────────────────────────────────────────────────────

def test_removed_bedrock_agent_runtime_is_unsupported(monkeypatch):
    # bedrock-agent was removed (ADR-020); a request for it fails cleanly
    import handler
    calls = []
    monkeypatch.setattr("handler._invoke", lambda fn, p: calls.append(fn) or {"answer": "ok"})
    result = handler.handler(_base_event(runtime="bedrock-agent"), _ctx())
    assert calls == []
    assert "unsupported runtime 'bedrock-agent'" in result["error"]


def test_routes_to_strands_lambda_without_agentcore(monkeypatch):
    import handler
    monkeypatch.delenv("RUNTIME_STRANDS_RUNTIME_ARN", raising=False)
    calls = []
    monkeypatch.setattr("handler._invoke", lambda fn, p: calls.append(fn) or {"answer": "strands-ok"})
    event = _base_event(runtime="strands",
                        useCaseConfig={"strandsAgentFunctionName": "accelerator-strands-research-assistant"})
    result = handler.handler(event, _ctx())
    assert calls == ["accelerator-runtime-strands"]
    assert result == {"answer": "strands-ok"}


def test_routes_to_pipeline_executor(monkeypatch):
    import handler
    calls = []
    monkeypatch.setattr("handler._invoke", lambda fn, p: calls.append(fn) or {"answer": "pipeline-ok"})
    result = handler.handler(_base_event(runtime="pipeline"), _ctx())
    assert calls == ["accelerator-pipeline-executor"]
    assert result == {"answer": "pipeline-ok"}


def test_agentcore_runtime_used_when_env_var_set(monkeypatch):
    import handler
    monkeypatch.setenv("RUNTIME_STRANDS_RUNTIME_ARN", "arn:aws:bedrock-agentcore:eu-west-1:123456789012:runtime/rt-001")
    ac_calls = []
    monkeypatch.setattr(
        "handler._invoke_agentcore_runtime",
        lambda rt_id, payload, sess: ac_calls.append(rt_id) or {"answer": "agentcore-ok"},
    )
    result = handler.handler(_base_event(runtime="strands"), _ctx())
    assert ac_calls == ["arn:aws:bedrock-agentcore:eu-west-1:123456789012:runtime/rt-001"]
    assert result == {"answer": "agentcore-ok"}


def test_strands_use_case_with_own_lambda_skips_agentcore(monkeypatch):
    # The UseCases stack's research-assistant names its own agent Lambda, so it
    # runs there even though the AgentCore Runtime exists.
    import handler
    monkeypatch.setenv("RUNTIME_STRANDS_RUNTIME_ARN", "arn:aws:bedrock-agentcore:eu-west-1:123456789012:runtime/rt-001")
    invoke_calls, ac_calls = [], []
    monkeypatch.setattr("handler._invoke", lambda fn, p: invoke_calls.append(fn) or {"answer": "ok"})
    monkeypatch.setattr(
        "handler._invoke_agentcore_runtime",
        lambda rt, payload, sess: ac_calls.append(rt),
    )
    event = _base_event(runtime="strands",
                        useCaseConfig={"strandsAgentFunctionName": "accelerator-strands-research-assistant"})
    assert handler.handler(event, _ctx()) == {"answer": "ok"}
    assert invoke_calls == ["accelerator-runtime-strands"]
    assert ac_calls == []


def test_strands_without_lambda_or_agentcore_returns_error(monkeypatch):
    import handler
    monkeypatch.delenv("RUNTIME_STRANDS_RUNTIME_ARN", raising=False)
    monkeypatch.setattr("handler._invoke", lambda fn, p: (_ for _ in ()).throw(AssertionError("not called")))
    result = handler.handler(_base_event(runtime="strands"), _ctx())
    assert "strandsAgentFunctionName" in result["error"]
    assert result["answer"] == ""


def test_crashed_runtime_lambda_returns_error_not_answer(monkeypatch):
    # An unhandled exception in the runtime must end the request as FAILED,
    # not reach the judge as an empty answer.
    import io
    import json

    import handler
    client = MagicMock()
    client.invoke.return_value = {
        "FunctionError": "Unhandled",
        "Payload": io.BytesIO(json.dumps({"errorType": "ClientError",
                                          "errorMessage": "AccessDenied"}).encode()),
    }
    monkeypatch.setattr("handler._lambda_client", client)
    result = handler.handler(_base_event(runtime="pipeline"), _ctx())
    assert result["error"] == "Runtime accelerator-pipeline-executor failed"
    assert "AccessDenied" not in json.dumps(result)


def test_agentcore_not_used_for_non_strands_runtime(monkeypatch):
    import handler
    monkeypatch.setenv("RUNTIME_STRANDS_RUNTIME_ARN", "arn:aws:bedrock-agentcore:eu-west-1:123456789012:runtime/rt-001")
    invoke_calls = []
    ac_calls = []
    monkeypatch.setattr("handler._invoke", lambda fn, p: invoke_calls.append(fn) or {"answer": "ok"})
    monkeypatch.setattr(
        "handler._invoke_agentcore_runtime",
        lambda rt_id, payload, sess: ac_calls.append(rt_id),
    )
    handler.handler(_base_event(runtime="pipeline"), _ctx())
    assert invoke_calls == ["accelerator-pipeline-executor"]
    assert ac_calls == []


def test_unsupported_runtime_returns_error_dict(monkeypatch):
    import handler
    monkeypatch.delenv("RUNTIME_STRANDS_RUNTIME_ARN", raising=False)
    result = handler.handler(_base_event(runtime="unknown-rt"), _ctx())
    assert "error" in result
    assert "unknown-rt" in result["error"]
    assert result["answer"] == ""


def test_session_id_falls_back_to_request_id(monkeypatch):
    import handler
    captured = []
    monkeypatch.setattr(
        "handler._invoke_agentcore_runtime",
        lambda rt_id, payload, sess: captured.append(sess) or {},
    )
    monkeypatch.setenv("RUNTIME_STRANDS_RUNTIME_ARN", "arn:aws:bedrock-agentcore:eu-west-1:123456789012:runtime/rt-001")
    event = _base_event(runtime="strands")
    del event["sessionId"]
    handler.handler(event, _ctx())
    assert captured == ["req-001"]


def test_event_passed_through_to_runtime(monkeypatch):
    import handler
    monkeypatch.delenv("RUNTIME_STRANDS_RUNTIME_ARN", raising=False)
    payloads = []
    monkeypatch.setattr("handler._invoke", lambda fn, p: payloads.append(p) or {"answer": "ok"})
    event = _base_event(runtime="pipeline", query="Tell me about benefits")
    handler.handler(event, _ctx())
    assert payloads[0]["query"] == "Tell me about benefits"
    assert payloads[0]["useCaseId"] == "hr-assistant"


# ── Caller assertion (ADR-025) ────────────────────────────────────────────────

def _ctx_with_time(seconds_left=600):
    ctx = _ctx()
    ctx.get_remaining_time_in_millis.return_value = seconds_left * 1000
    return ctx


def _sent_assertion(monkeypatch, event):
    """Run the dispatcher; returns the claims of the assertion the runtime got, or None."""
    import base64
    import json

    import handler
    sent = []
    monkeypatch.setattr("handler._invoke", lambda fn, p: sent.append(p) or {"answer": "ok"})
    monkeypatch.setattr("handler._invoke_agentcore_runtime", lambda arn, p, s: sent.append(p) or {"answer": "ok"})
    handler.handler(event, _ctx_with_time())
    assertion = sent[0].get("callerAssertion")
    if not assertion:
        return None
    payload = assertion.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))


def test_a_strands_run_in_the_container_gets_a_caller_assertion(monkeypatch):
    monkeypatch.setenv("RUNTIME_STRANDS_RUNTIME_ARN", "arn:aws:bedrock-agentcore:eu-west-1:123456789012:runtime/s")
    claims = _sent_assertion(monkeypatch, _base_event(runtime="strands", callerGroups=["admins"]))
    assert (claims["sub"], claims["useCaseId"], claims["jti"]) == ("user-123", "hr-assistant", "req-001")
    assert claims["groups"] == ["admins"]
    # It lasts as long as the dispatcher may run, which the agent run can't outlast
    assert claims["exp"] - claims["iat"] == 600


def test_a_strands_agent_lambda_gets_one_too(monkeypatch):
    event = _base_event(runtime="strands", useCaseConfig={"strandsAgentFunctionName": "my-agent"})
    assert _sent_assertion(monkeypatch, event)["sub"] == "user-123"


def test_a_pipeline_doesnt_get_one_here(monkeypatch):
    # The pipeline executor signs one for each step's own use case
    assert _sent_assertion(monkeypatch, _base_event(runtime="pipeline")) is None


def test_a_run_goes_ahead_without_one_when_kms_fails(monkeypatch, fake_kms):
    fake_kms.fail_signing = True
    monkeypatch.setenv("RUNTIME_STRANDS_RUNTIME_ARN", "arn:aws:bedrock-agentcore:eu-west-1:123456789012:runtime/s")
    assert _sent_assertion(monkeypatch, _base_event(runtime="strands")) is None
