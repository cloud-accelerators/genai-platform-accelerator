"""Unit tests for LLM Judge Lambda."""

import json
import os
from unittest.mock import MagicMock

os.environ.setdefault("JUDGE_MODEL_ID",             "anthropic.claude-3-haiku-20240307-v1:0")
os.environ.setdefault("JUDGE_CONFIDENCE_THRESHOLD", "3")
os.environ.setdefault("EMBEDDING_MODEL_ID",         "amazon.titan-embed-text-v2:0")
os.environ.setdefault("POWERTOOLS_SERVICE_NAME",    "accelerator-test")
os.environ.setdefault("POWERTOOLS_METRICS_NAMESPACE","GenAIAccelerator")

def _ctx():
    return MagicMock()

def _mock_invoke_model(score: int, unsupported: list = None):
    return {
        "content": json.dumps({
            "score": score,
            "reasoning": "Test reasoning",
            "unsupportedClaims": unsupported or [],
        }),
        "usage": {"inputTokens": 100, "outputTokens": 50},
        "stopReason": "end_turn",
    }

_CHUNKS = [{"source": "s", "text": "t"}]

def test_passes_threshold(monkeypatch):
    import handler
    monkeypatch.setattr("handler.invoke_model", lambda **kw: _mock_invoke_model(4))
    result = handler.judge_response("q", "a", [{"source": "s", "text": "t"}])
    assert result["score"] == 4
    assert result["passesThreshold"] is True

def test_fails_threshold(monkeypatch):
    import handler
    monkeypatch.setattr("handler.invoke_model", lambda **kw: _mock_invoke_model(2))
    result = handler.judge_response("q", "a", _CHUNKS)
    assert result["score"] == 2
    assert result["passesThreshold"] is False

def test_unparseable_json_returns_low_score(monkeypatch):
    import handler
    monkeypatch.setattr("handler.invoke_model",
                        lambda **kw: {"content": "not json at all",
                                      "usage": {"inputTokens": 10, "outputTokens": 5},
                                      "stopReason": "end_turn"})
    result = handler.judge_response("q", "a", _CHUNKS)
    assert result["score"] == 2
    assert result["passesThreshold"] is False

def test_handler_error_returns_score_1(monkeypatch):
    import handler
    monkeypatch.setattr("handler.invoke_model", lambda **kw: (_ for _ in ()).throw(Exception("boom")))
    result = handler.handler(
        {"query": "q", "answer": "a", "contextChunks": _CHUNKS},
        _ctx(),
    )
    assert result["score"] == 1
    assert result["passesThreshold"] is False

def test_unsupported_claims_captured(monkeypatch):
    import handler
    claims = ["Claim X is not in the document"]
    monkeypatch.setattr("handler.invoke_model",
                        lambda **kw: _mock_invoke_model(2, claims))
    result = handler.judge_response("q", "a", _CHUNKS)
    assert result["unsupportedClaims"] == claims
