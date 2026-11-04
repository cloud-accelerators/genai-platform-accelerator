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


def _verdict(**fields):
    return {"content": json.dumps({"score": 5, "reasoning": "r", "unsupportedClaims": [], **fields}),
            "usage": {"inputTokens": 1, "outputTokens": 1}, "stopReason": "end_turn"}


def test_information_missing_means_it_doesnt_answer(monkeypatch):
    # An honest "the documents don't say" can score 5 but mustn't be cached
    import handler
    monkeypatch.setattr("handler.invoke_model", lambda **kw: _verdict(informationMissing=True))
    result = handler.judge_response("q", "The documents don't say.", _CHUNKS)
    assert result["score"] == 5
    assert result["answersQuestion"] is False


def test_information_found_means_it_answers(monkeypatch):
    import handler
    monkeypatch.setattr("handler.invoke_model", lambda **kw: _verdict(informationMissing=False))
    assert handler.judge_response("q", "a", _CHUNKS)["answersQuestion"] is True


def test_custom_prompt_can_return_answers_question_instead(monkeypatch):
    import handler
    monkeypatch.setattr("handler.invoke_model", lambda **kw: _verdict(answersQuestion=False))
    assert handler.judge_response("q", "a", _CHUNKS)["answersQuestion"] is False


def test_answers_question_defaults_to_true_when_a_prompt_omits_both(monkeypatch):
    import handler
    monkeypatch.setattr("handler.invoke_model", lambda **kw: _verdict())
    assert handler.judge_response("q", "a", _CHUNKS)["answersQuestion"] is True


def test_both_default_prompts_ask_for_information_missing():
    import handler
    assert '"informationMissing"' in handler.JUDGE_GROUNDING_PROMPT
    assert '"informationMissing"' in handler.JUDGE_COHERENCE_PROMPT
