"""Unit tests for the Converse message shape sent by invoke_model.

These use botocore's Stubber on a real bedrock-runtime client, so requests are
validated against the Bedrock API model the same way AWS validates them. A
MagicMock client accepts any shape, which is how string content reached AWS.
"""

import os
from unittest.mock import patch

import boto3
from botocore.stub import Stubber

os.environ.setdefault("POWERTOOLS_SERVICE_NAME",      "accelerator-test")
os.environ.setdefault("POWERTOOLS_METRICS_NAMESPACE", "GenAIAccelerator")

_RESPONSE = {
    "output": {"message": {"role": "assistant", "content": [{"text": '{"score": 5}'}]}},
    "usage": {"inputTokens": 10, "outputTokens": 5, "totalTokens": 15},
    "stopReason": "end_turn",
    "metrics": {"latencyMs": 100},
}


def _invoke(messages):
    from utils import invoke_model
    client = boto3.client("bedrock-runtime", region_name="eu-west-2",
                          aws_access_key_id="test", aws_secret_access_key="test")
    with Stubber(client) as stub, patch("utils.get_bedrock_client", return_value=client), \
            patch.dict(os.environ, {"GUARDRAIL_ID": ""}):
        stub.add_response("converse", _RESPONSE, {
            "modelId": "eu.anthropic.claude-haiku-4-5-20251001-v1:0",
            "messages": [{"role": "user", "content": [{"text": "Return your JSON verdict."}]}],
            "inferenceConfig": {"maxTokens": 512, "temperature": 0.0},
        })
        result = invoke_model("eu.anthropic.claude-haiku-4-5-20251001-v1:0", messages,
                              max_tokens=512, temperature=0.0)
        stub.assert_no_pending_responses()
    return result


def test_string_content_is_sent_as_text_blocks():
    result = _invoke([{"role": "user", "content": "Return your JSON verdict."}])
    assert result["content"] == '{"score": 5}'


def test_block_content_is_sent_unchanged():
    _invoke([{"role": "user", "content": [{"text": "Return your JSON verdict."}]}])


def _invoke_with(messages, expected_messages, guardrail_id):
    from utils import invoke_model
    client = boto3.client("bedrock-runtime", region_name="eu-west-2",
                          aws_access_key_id="test", aws_secret_access_key="test")
    expected = {
        "modelId": "m",
        "messages": expected_messages,
        "inferenceConfig": {"maxTokens": 512, "temperature": 0.0},
    }
    if guardrail_id:
        expected["guardrailConfig"] = {"guardrailIdentifier": guardrail_id,
                                       "guardrailVersion": "DRAFT", "trace": "enabled"}
    with Stubber(client) as stub, patch("utils.get_bedrock_client", return_value=client), \
            patch.dict(os.environ, {"GUARDRAIL_ID": guardrail_id}):
        stub.add_response("converse", _RESPONSE, expected)
        invoke_model("m", messages, max_tokens=512, temperature=0.0)
        stub.assert_no_pending_responses()


_GUARDED = [{"role": "user", "content": [
    {"text": "Context documents:\nUK time"},
    {"guardContent": {"text": {"text": "Question: core hours?"}}},
]}]


def test_guard_content_is_kept_when_a_guardrail_is_set():
    _invoke_with(_GUARDED, _GUARDED, "gr-123")


def test_guard_content_becomes_text_without_a_guardrail():
    """Converse rejects guardContent when no guardrail is configured."""
    plain = [{"role": "user", "content": [
        {"text": "Context documents:\nUK time"},
        {"text": "Question: core hours?"},
    ]}]
    _invoke_with(_GUARDED, plain, "")


# ── history_messages: earlier turns as an agent's starting messages ──────────

def _turn(role, text):
    return {"role": role, "content": [{"text": text}]}


def test_history_messages_keeps_alternating_turns():
    from utils import history_messages
    history = [_turn("user", "Q1"), _turn("assistant", "A1")]
    assert history_messages(history) == history


def test_history_messages_ends_with_an_answer_and_starts_with_a_question():
    from utils import history_messages
    history = [_turn("assistant", "orphan"), _turn("user", "Q1"), _turn("user", "Q1 again"),
               _turn("assistant", "A1"), _turn("user", "Q2, unanswered")]
    assert history_messages(history) == [_turn("user", "Q1\n\nQ1 again"), _turn("assistant", "A1")]


def test_guarded_history_marks_user_messages_and_never_the_assistants():
    # Unmarked, the assistant's replies were checked as if the user wrote them
    from utils import history_messages
    history = [_turn("user", "Q1"), _turn("user", "Q1 again"), _turn("assistant", "A1"),
               _turn("user", "Q2"), _turn("assistant", "A2")]
    assert history_messages(history, guarded=True) == [
        {"role": "user", "content": [{"guardContent": {"text": {"text": "Q1\n\nQ1 again"}}}]},
        _turn("assistant", "A1"),
        {"role": "user", "content": [{"guardContent": {"text": {"text": "Q2"}}}]},
        _turn("assistant", "A2"),
    ]


def test_blank_user_content_is_never_marked():
    from utils import user_content
    assert user_content("  ", True) == [{"text": "  "}]
    assert user_content("Hi", False) == [{"text": "Hi"}]


def test_history_messages_of_nothing_is_empty():
    from utils import history_messages
    assert history_messages(None) == []


# ── with_privacy_note: what the guardrail's masks mean ───────────────────────

def test_with_privacy_note_adds_the_note_once():
    from utils import PRIVACY_MASK_NOTE, with_privacy_note
    once = with_privacy_note("You are an HR assistant.")
    assert once == f"You are an HR assistant.\n\n{PRIVACY_MASK_NOTE}"
    assert with_privacy_note(once) == once
    assert "{NAME}" in PRIVACY_MASK_NOTE


def test_the_privacy_note_is_only_about_details_that_were_hidden():
    # Told it can't see names, a model wrote {NAME} for one its tool had returned, and
    # another said an email was hidden when it wasn't
    from utils import PRIVACY_MASK_NOTE
    assert "Never write a mask yourself" in PRIVACY_MASK_NOTE
    assert "Only a mask means a detail was hidden" in PRIVACY_MASK_NOTE
    assert "you can't see personal details" not in PRIVACY_MASK_NOTE


def test_a_message_without_content_has_no_blocks_instead_of_failing():
    from utils import _converse_messages
    assert _converse_messages([{"role": "user", "content": None}, {"role": "assistant"}]) == [
        {"role": "user", "content": []}, {"role": "assistant", "content": []}]
