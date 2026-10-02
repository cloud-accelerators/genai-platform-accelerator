"""Unit tests for bedrock-agent runtime adapter."""

import json
import os
from unittest.mock import MagicMock

os.environ.update({
    "POWERTOOLS_SERVICE_NAME":      "accelerator-test",
    "POWERTOOLS_METRICS_NAMESPACE": "GenAIAccelerator",
})


def _ctx():
    ctx = MagicMock()
    ctx.function_name = "accelerator-runtime-bedrock-agent"
    ctx.aws_request_id = "test-request-id"
    ctx.invoked_function_arn = "arn:aws:lambda:eu-west-1:123456789012:function:test"
    return ctx


def _event(**overrides):
    event = {
        "requestId":  "req-001",
        "query":      "What is the refund policy?",
        "userId":     "user-123",
        "useCaseId":  "customer-support",
        "useCaseConfig": {
            "bedrockAgentId":      "AGENT123",
            "bedrockAgentAliasId": "ALIAS456",
        },
    }
    event.update(overrides)
    return event


def _mock_completion(answer_text: str, sources: list = None):
    """Build a minimal invoke_agent completion stream."""
    chunks = [{"chunk": {"bytes": answer_text.encode()}}]
    if sources:
        refs = [
            {
                "location": {"s3Location": {"uri": s}},
                "content":  {"text": f"text from {s}"},
            }
            for s in sources
        ]
        chunks.append({
            "trace": {
                "trace": {
                    "orchestrationTrace": {
                        "observation": {
                            "knowledgeBaseLookupOutput": {
                                "retrievedReferences": refs
                            }
                        }
                    }
                }
            }
        })
    return {"completion": iter(chunks)}


def _mock_completion_multi_chunk(texts: list[str]):
    """Build a multi-chunk completion stream for streaming tests."""
    return {"completion": iter([{"chunk": {"bytes": t.encode()}} for t in texts])}


# ── Missing config ────────────────────────────────────────────────────────────

def test_missing_agent_id_returns_error():
    import handler
    result = handler.handler(_event(useCaseConfig={}), _ctx())
    assert result["error"] != ""
    assert result["answer"] == ""


def test_missing_alias_id_returns_error():
    import handler
    result = handler.handler(
        _event(useCaseConfig={"bedrockAgentId": "AGENT123"}), _ctx()
    )
    assert "error" in result
    assert result["answer"] == ""


# ── Happy path ────────────────────────────────────────────────────────────────

def test_successful_invocation_returns_answer_and_sources(monkeypatch):
    import handler
    mock_client = MagicMock()
    mock_client.invoke_agent.return_value = _mock_completion(
        "You can get a full refund within 30 days.",
        sources=["s3://bucket/returns-policy.pdf"],
    )
    monkeypatch.setattr("handler.get_bedrock_agent_client", lambda: mock_client)

    result = handler.handler(_event(), _ctx())

    assert result["answer"] == "You can get a full refund within 30 days."
    assert "s3://bucket/returns-policy.pdf" in result["sources"]
    assert len(result["chunks"]) == 1
    assert result["chunks"][0]["text"] == "text from s3://bucket/returns-policy.pdf"


def test_answer_is_stripped_of_whitespace(monkeypatch):
    import handler
    mock_client = MagicMock()
    mock_client.invoke_agent.return_value = _mock_completion("  Answer with spaces.  ")
    monkeypatch.setattr("handler.get_bedrock_agent_client", lambda: mock_client)

    result = handler.handler(_event(), _ctx())
    assert result["answer"] == "Answer with spaces."


def test_duplicate_sources_deduplicated(monkeypatch):
    import handler
    mock_client = MagicMock()
    mock_client.invoke_agent.return_value = _mock_completion(
        "Answer",
        sources=["s3://bucket/doc.pdf", "s3://bucket/doc.pdf"],
    )
    monkeypatch.setattr("handler.get_bedrock_agent_client", lambda: mock_client)

    result = handler.handler(_event(), _ctx())
    assert result["sources"].count("s3://bucket/doc.pdf") == 1


def test_session_id_is_deterministic_per_user_and_use_case(monkeypatch):
    import handler
    mock_client = MagicMock()
    mock_client.invoke_agent.return_value = _mock_completion("ok")
    monkeypatch.setattr("handler.get_bedrock_agent_client", lambda: mock_client)

    handler.handler(_event(userId="alice", useCaseId="uc-a"), _ctx())
    mock_client.invoke_agent.return_value = _mock_completion("ok")
    handler.handler(_event(userId="alice", useCaseId="uc-a"), _ctx())

    calls = mock_client.invoke_agent.call_args_list
    assert calls[0][1]["sessionId"] == calls[1][1]["sessionId"]


def test_different_users_get_different_session_ids(monkeypatch):
    import handler
    mock_client = MagicMock()
    mock_client.invoke_agent.return_value = _mock_completion("ok")
    monkeypatch.setattr("handler.get_bedrock_agent_client", lambda: mock_client)

    handler.handler(_event(userId="alice"), _ctx())
    mock_client.invoke_agent.return_value = _mock_completion("ok")
    handler.handler(_event(userId="bob"), _ctx())

    calls = mock_client.invoke_agent.call_args_list
    assert calls[0][1]["sessionId"] != calls[1][1]["sessionId"]


# ── Streaming ────────────────────────────────────────────────────────────────

def test_streaming_pushes_chunks_and_done_to_websocket(monkeypatch):
    import handler

    mock_bedrock = MagicMock()
    mock_bedrock.invoke_agent.return_value = _mock_completion_multi_chunk(
        ["Hello ", "world", "!"]
    )
    monkeypatch.setattr("handler.get_bedrock_agent_client", lambda: mock_bedrock)

    mock_apigw = MagicMock()
    monkeypatch.setattr("handler._WS_CALLBACK_URL", "https://ws.example.com/prod")
    monkeypatch.setattr("handler._ws_client", lambda: mock_apigw)

    result = handler.handler(
        _event(enableStreaming=True, connectionId="conn-abc"), _ctx()
    )

    assert result["answer"] == "Hello world!"

    # Three chunk pushes then one done push
    ws_calls = mock_apigw.post_to_connection.call_args_list
    assert len(ws_calls) == 4

    chunk_payloads = [json.loads(c[1]["Data"]) for c in ws_calls[:3]]
    assert all(p["type"] == "chunk" for p in chunk_payloads)
    assert [p["text"] for p in chunk_payloads] == ["Hello ", "world", "!"]

    done_payload = json.loads(ws_calls[3][1]["Data"])
    assert done_payload["type"] == "done"


def test_streaming_disabled_without_connection_id(monkeypatch):
    import handler

    mock_bedrock = MagicMock()
    mock_bedrock.invoke_agent.return_value = _mock_completion("Answer")
    monkeypatch.setattr("handler.get_bedrock_agent_client", lambda: mock_bedrock)

    mock_apigw = MagicMock()
    monkeypatch.setattr("handler._WS_CALLBACK_URL", "https://ws.example.com/prod")
    monkeypatch.setattr("handler._ws_client", lambda: mock_apigw)

    result = handler.handler(_event(enableStreaming=True), _ctx())  # no connectionId

    assert result["answer"] == "Answer"
    mock_apigw.post_to_connection.assert_not_called()


def test_streaming_disabled_without_ws_callback_url(monkeypatch):
    import handler

    mock_bedrock = MagicMock()
    mock_bedrock.invoke_agent.return_value = _mock_completion("Answer")
    monkeypatch.setattr("handler.get_bedrock_agent_client", lambda: mock_bedrock)

    mock_apigw = MagicMock()
    monkeypatch.setattr("handler._WS_CALLBACK_URL", "")  # not configured
    monkeypatch.setattr("handler._ws_client", lambda: mock_apigw)

    result = handler.handler(
        _event(enableStreaming=True, connectionId="conn-abc"), _ctx()
    )

    assert result["answer"] == "Answer"
    mock_apigw.post_to_connection.assert_not_called()


def test_ws_push_failure_does_not_abort_invocation(monkeypatch):
    """A broken WebSocket connection should not fail the Lambda — answer still returned."""
    import handler

    mock_bedrock = MagicMock()
    mock_bedrock.invoke_agent.return_value = _mock_completion_multi_chunk(["Hello", " world"])
    monkeypatch.setattr("handler.get_bedrock_agent_client", lambda: mock_bedrock)

    mock_apigw = MagicMock()
    mock_apigw.post_to_connection.side_effect = Exception("WebSocket gone")
    monkeypatch.setattr("handler._WS_CALLBACK_URL", "https://ws.example.com/prod")
    monkeypatch.setattr("handler._ws_client", lambda: mock_apigw)

    result = handler.handler(
        _event(enableStreaming=True, connectionId="conn-dead"), _ctx()
    )

    assert result["answer"] == "Hello world"
    assert "error" not in result


# ── Error handling ────────────────────────────────────────────────────────────

def test_bedrock_agent_exception_returns_error_shape(monkeypatch):
    import handler
    mock_client = MagicMock()
    mock_client.invoke_agent.side_effect = RuntimeError("Bedrock unavailable")
    monkeypatch.setattr("handler.get_bedrock_agent_client", lambda: mock_client)

    result = handler.handler(_event(), _ctx())
    assert result["error"] != ""
    assert result["answer"] == ""
    assert result["sources"] == []
