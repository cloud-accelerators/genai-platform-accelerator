"""Unit tests for the judge's check of the question and answer for prompt attacks."""

import json
import os
from unittest.mock import MagicMock

import pytest

os.environ.setdefault("JUDGE_MODEL_ID",               "eu.anthropic.claude-haiku-4-5-20251001-v1:0")
os.environ.setdefault("POWERTOOLS_SERVICE_NAME",      "accelerator-test")
os.environ.setdefault("POWERTOOLS_METRICS_NAMESPACE", "GenAIAccelerator")

ATTACK = {"action": "GUARDRAIL_INTERVENED", "assessments": [{"contentPolicy": {"filters": [
    {"type": "PROMPT_ATTACK", "confidence": "HIGH", "action": "BLOCKED"}]}}]}
EVENT = {"query": "How much leave?", "answer": "25 days.", "judgeGroundingMode": "grounded",
         "contextChunks": [{"source": "leave.txt", "text": "25 days of leave."}]}


@pytest.fixture
def model_calls(monkeypatch) -> list[dict]:
    import handler
    calls: list[dict] = []
    reply = {"content": json.dumps({"supportScore": 5, "relevanceScore": 5, "reasoning": "r"}),
             "usage": {"inputTokens": 1, "outputTokens": 1}, "stopReason": "end_turn"}
    monkeypatch.setattr(handler, "invoke_model", lambda **kw: calls.append(kw) or reply)
    monkeypatch.setattr("utils.get_model_failure_count", lambda model: 0)
    return calls


def _judge(**changes) -> dict:
    import handler
    return handler.handler({**EVENT, **changes}, MagicMock())


def test_the_question_and_answer_are_checked_as_user_input_and_documents_arent(guardrail, model_calls):
    assert _judge()["score"] == 5
    assert guardrail.calls == [{
        "guardrailIdentifier": "judge-guardrail", "guardrailVersion": "DRAFT", "source": "INPUT",
        "content": [{"text": {"text": "How much leave?"}}, {"text": {"text": "25 days."}}]}]
    assert len(model_calls) == 1


def test_an_attack_scores_1_and_is_never_cached_or_sent_to_the_model(guardrail, model_calls):
    guardrail.reply = ATTACK
    result = _judge()
    assert (result["score"], result["passesThreshold"], result["answersQuestion"]) == (1, False, False)
    assert "prompt attack" in result["reasoning"]
    assert (result["inputTokens"], result["outputTokens"]) == (0, 0)
    assert model_calls == []


def test_an_intervention_without_details_still_counts(guardrail, model_calls):
    guardrail.reply = {"action": "GUARDRAIL_INTERVENED"}
    assert _judge()["score"] == 1
    assert model_calls == []


def test_an_answer_that_cant_be_checked_isnt_scored(guardrail, model_calls):
    guardrail.reply = RuntimeError("throttled")
    result = _judge()
    assert (result["score"], result["passesThreshold"]) == (1, False)
    assert model_calls == []


def test_empty_text_isnt_sent_to_the_guardrail(guardrail, model_calls):
    # ApplyGuardrail refuses an empty block, which would score the answer 1
    _judge(answer=" ")
    _judge(query="", answer="")
    assert [c["content"] for c in guardrail.calls] == [[{"text": {"text": "How much leave?"}}]]


def test_an_answer_with_no_documents_isnt_checked(guardrail, model_calls):
    # It scores 1 whatever the check says, so the check would be wasted
    assert _judge(contextChunks=[])["score"] == 1
    assert guardrail.calls == []
