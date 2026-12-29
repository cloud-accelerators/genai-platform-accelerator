"""Unit tests for strands runtime adapter (handler.py)."""

import json
import os
from unittest.mock import MagicMock

os.environ.update({
    "POWERTOOLS_SERVICE_NAME":      "accelerator-test",
    "POWERTOOLS_METRICS_NAMESPACE": "GenAIAccelerator",
    "BEDROCK_MODEL_ID":             "us.amazon.nova-pro-v1:0",
})


def _ctx():
    ctx = MagicMock()
    ctx.function_name = "accelerator-runtime-strands"
    ctx.aws_request_id = "test-request-id"
    ctx.invoked_function_arn = "arn:aws:lambda:eu-west-1:123456789012:function:test"
    return ctx


def _event(**overrides):
    event = {
        "requestId":  "req-001",
        "query":      "Summarise the Q3 financials",
        "userId":     "user-123",
        "useCaseId":  "research-assistant",
        "useCaseConfig": {
            "strandsAgentFunctionName": "accelerator-research-agent",
        },
    }
    event.update(overrides)
    return event


def _mock_lambda_response(answer="Agent answer", steps=1, sources=None):
    payload = json.dumps({
        "answer":       answer,
        "sources":      sources or ["s3://bucket/report.pdf"],
        "chunks":       [{"text": "chunk", "source": "s3://bucket/report.pdf"}],
        "steps":        [{"tool": "search", "input": "q", "output": "r"}] * steps,
        "inputTokens":  400,
        "outputTokens": 100,
    }).encode()
    mock_resp = MagicMock()
    mock_resp.read.return_value = payload
    return {"Payload": mock_resp, "FunctionError": None}


# ── Missing config ────────────────────────────────────────────────────────────

def test_missing_strands_fn_returns_error():
    import handler
    result = handler.handler(_event(useCaseConfig={}), _ctx())
    assert result["error"] != ""
    assert result["answer"] == ""


# ── Happy path ────────────────────────────────────────────────────────────────

def test_delegates_to_strands_lambda_and_maps_response(monkeypatch):
    import handler
    mock_client = MagicMock()
    mock_client.invoke.return_value = _mock_lambda_response()
    monkeypatch.setattr(handler, "_lambda_client", mock_client)

    result = handler.handler(_event(), _ctx())

    assert result["answer"] == "Agent answer"
    assert result["sources"] == ["s3://bucket/report.pdf"]
    assert result["inputTokens"] == 400
    assert result["outputTokens"] == 100
    assert len(result["steps"]) == 1


def test_an_agent_lambda_that_doesnt_report_steps_passes_them_on_as_unknown(monkeypatch):
    # The postprocessor doesn't cache an answer whose tools it can't know
    import handler
    payload = json.dumps({"answer": "Agent answer", "sources": [], "chunks": [],
                          "inputTokens": 1, "outputTokens": 1}).encode()
    mock_client = MagicMock()
    mock_client.invoke.return_value = {"Payload": MagicMock(read=lambda: payload), "FunctionError": None}
    monkeypatch.setattr(handler, "_lambda_client", mock_client)
    assert handler.handler(_event(), _ctx())["steps"] is None


def test_strands_function_name_forwarded_to_invoke(monkeypatch):
    import handler
    mock_client = MagicMock()
    mock_client.invoke.return_value = _mock_lambda_response()
    monkeypatch.setattr(handler, "_lambda_client", mock_client)

    handler.handler(
        _event(useCaseConfig={"strandsAgentFunctionName": "my-custom-agent"}),
        _ctx(),
    )

    assert mock_client.invoke.call_args[1]["FunctionName"] == "my-custom-agent"


# ── Prompt Management ─────────────────────────────────────────────────────────

def test_resolves_prompt_id_and_passes_resolved_prompt(monkeypatch):
    """When promptId is set, adapter resolves the template and passes resolvedSystemPrompt."""
    resolved = "You are a senior analyst. Today is 2026-01-17."

    import handler
    monkeypatch.setattr(handler, "resolve_prompt", lambda *a, **kw: resolved)
    mock_client = MagicMock()
    mock_client.invoke.return_value = _mock_lambda_response()
    monkeypatch.setattr(handler, "_lambda_client", mock_client)

    event = _event(useCaseConfig={
        "strandsAgentFunctionName": "accelerator-research-agent",
        "promptId":      "prompt-abc123",
        "promptVersion": "2",
    })
    handler.handler(event, _ctx())

    forwarded = json.loads(mock_client.invoke.call_args[1]["Payload"])
    assert forwarded["resolvedSystemPrompt"] == resolved


def test_a_pipeline_steps_rule_is_passed_on(monkeypatch):
    import handler
    mock_client = MagicMock()
    mock_client.invoke.return_value = _mock_lambda_response()
    monkeypatch.setattr(handler, "_lambda_client", mock_client)
    handler.handler(_event(stepContextRule="RULE FOR STEPS"), _ctx())
    assert json.loads(mock_client.invoke.call_args[1]["Payload"])["stepContextRule"] == "RULE FOR STEPS"


def test_prompt_resolve_failure_passes_none_and_call_succeeds(monkeypatch):
    """resolve_prompt returning None is forwarded; invocation still completes."""
    import handler
    monkeypatch.setattr(handler, "resolve_prompt", lambda *a, **kw: None)
    mock_client = MagicMock()
    mock_client.invoke.return_value = _mock_lambda_response()
    monkeypatch.setattr(handler, "_lambda_client", mock_client)

    result = handler.handler(
        _event(useCaseConfig={
            "strandsAgentFunctionName": "accelerator-research-agent",
            "promptId": "prompt-missing",
        }),
        _ctx(),
    )

    assert result["answer"] == "Agent answer"
    forwarded = json.loads(mock_client.invoke.call_args[1]["Payload"])
    assert forwarded["resolvedSystemPrompt"] is None


def test_no_prompt_id_skips_resolve_and_passes_none(monkeypatch):
    """Without promptId, resolve_prompt is never called and resolvedSystemPrompt is None."""
    import handler
    monkeypatch.setattr(
        handler, "resolve_prompt",
        MagicMock(side_effect=AssertionError("should not be called")),
    )
    mock_client = MagicMock()
    mock_client.invoke.return_value = _mock_lambda_response()
    monkeypatch.setattr(handler, "_lambda_client", mock_client)

    result = handler.handler(_event(), _ctx())

    assert result["answer"] == "Agent answer"
    forwarded = json.loads(mock_client.invoke.call_args[1]["Payload"])
    assert forwarded["resolvedSystemPrompt"] is None


# ── Error handling ────────────────────────────────────────────────────────────

def test_strands_lambda_function_error_returns_error(monkeypatch):
    import handler
    mock_client = MagicMock()
    error_payload = json.dumps({"error": "Agent timed out"}).encode()
    mock_resp = MagicMock()
    mock_resp.read.return_value = error_payload
    mock_client.invoke.return_value = {"Payload": mock_resp, "FunctionError": "Unhandled"}
    monkeypatch.setattr(handler, "_lambda_client", mock_client)

    result = handler.handler(_event(), _ctx())

    assert "error" in result
    assert result["answer"] == ""


def test_a_failed_agent_lambdas_reported_tokens_are_passed_on(monkeypatch):
    import handler
    monkeypatch.setattr(handler, "invoke_runtime_lambda", lambda *_: {
        "error": "failed", "inputTokens": 30, "outputTokens": None})
    result = handler.handler({"query": "q", "useCaseConfig": {
        "strandsAgentFunctionName": "accelerator-strands-a"}}, MagicMock())
    assert result["error"] == "failed"
    assert (result["inputTokens"], result["outputTokens"]) == (30, 0)


def test_invoke_exception_returns_error(monkeypatch):
    import handler
    mock_client = MagicMock()
    mock_client.invoke.side_effect = Exception("network failure")
    monkeypatch.setattr(handler, "_lambda_client", mock_client)

    result = handler.handler(_event(), _ctx())

    assert "error" in result
    assert result["answer"] == ""


def test_the_conversation_so_far_is_forwarded_to_the_agent(monkeypatch):
    """A dedicated agent Lambda gets the session's earlier turns, so it can follow up."""
    import handler
    mock_client = MagicMock()
    mock_client.invoke.return_value = _mock_lambda_response()
    monkeypatch.setattr(handler, "_lambda_client", mock_client)
    history = [{"role": "user", "content": [{"text": "Q1"}]},
               {"role": "assistant", "content": [{"text": "A1"}]}]

    handler.handler(_event(useCaseConfig={"strandsAgentFunctionName": "accelerator-research-agent"},
                           conversationHistory=history), _ctx())

    forwarded = json.loads(mock_client.invoke.call_args[1]["Payload"])
    assert forwarded["conversationHistory"] == history


def test_the_caller_assertion_is_passed_on_to_the_agent_lambda(monkeypatch):
    """An agent Lambda that calls the Gateway sends it on as baggage (ADR-025)."""
    import handler
    mock_client = MagicMock()
    mock_client.invoke.return_value = _mock_lambda_response()
    monkeypatch.setattr(handler, "_lambda_client", mock_client)
    handler.handler(_event(callerAssertion="aaa.bbb.ccc"), _ctx())
    payload = json.loads(mock_client.invoke.call_args.kwargs["Payload"])
    assert payload["callerAssertion"] == "aaa.bbb.ccc"


def test_the_agent_lambda_call_is_never_repeated_once_started():
    """boto3's defaults wait 60 seconds and call again, which would run the agent's tools twice."""
    import handler
    config = handler._lambda_client.meta.config
    assert config.read_timeout == 900
    assert config.retries["total_max_attempts"] == 1
