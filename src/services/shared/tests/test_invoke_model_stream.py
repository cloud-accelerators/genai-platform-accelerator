"""Unit tests for what invoke_model_stream returns once the stream ends."""

import os
from unittest.mock import MagicMock, patch

os.environ.setdefault("BEDROCK_MODEL_ID",             "anthropic.claude-3-5-sonnet-20241022-v2:0")
os.environ.setdefault("POWERTOOLS_SERVICE_NAME",      "accelerator-test")
os.environ.setdefault("POWERTOOLS_METRICS_NAMESPACE", "GenAIAccelerator")


def _stream(stop_reason: str) -> dict:
    return {
        "stream": iter([
            {"contentBlockDelta": {"delta": {"text": "Sorry, "}}},
            {"contentBlockDelta": {"delta": {"text": "I can't help."}}},
            {"messageStop": {"stopReason": stop_reason}},
            {"metadata": {"usage": {"inputTokens": 12, "outputTokens": 4}}},
        ]),
        "ResponseMetadata": {"HTTPHeaders": {}},
    }


def _run(stop_reason: str) -> tuple[list[str], dict]:
    """Exhaust the generator; returns the text chunks and its return value."""
    from utils import invoke_model_stream

    client = MagicMock()
    client.converse_stream.return_value = _stream(stop_reason)
    with patch("utils.get_bedrock_client", return_value=client):
        gen = invoke_model_stream(
            model_id="anthropic.claude-3-5-sonnet-20241022-v2:0",
            messages=[{"role": "user", "content": [{"text": "hi"}]}],
        )
        chunks = []
        try:
            while True:
                chunks.append(next(gen))
        except StopIteration as stop:
            return chunks, stop.value


def test_returns_stop_reason_from_message_stop():
    chunks, result = _run("guardrail_intervened")
    assert "".join(chunks) == "Sorry, I can't help."
    assert result["stopReason"] == "guardrail_intervened"
    assert result["inputTokens"] == 12
    assert result["outputTokens"] == 4


def test_returns_normal_stop_reason():
    _, result = _run("end_turn")
    assert result["stopReason"] == "end_turn"
