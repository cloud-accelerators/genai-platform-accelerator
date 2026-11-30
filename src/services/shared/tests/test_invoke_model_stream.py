"""Unit tests for what invoke_model_stream returns once the stream ends."""

import os
from unittest.mock import MagicMock, patch

import pytest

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


# ── A failure partway through the stream ──────────────────────────────────────

def _failing(code: str, text: str = "") -> dict:
    from botocore.exceptions import EventStreamError

    def events():
        yield {"messageStart": {"role": "assistant"}}
        if text:
            yield {"contentBlockDelta": {"delta": {"text": text}}}
        raise EventStreamError({"Error": {"Code": code, "Message": "x"}}, "ConverseStream")
    return {"stream": events()}


def _run_streams(*streams, fallback: str = "fallback"):
    """Read scripted streams; returns the text, the models called, the failures counted and any error."""
    from botocore.exceptions import EventStreamError
    from utils import invoke_model_stream
    called, text, error = [], [], None
    queue = list(streams)

    def converse_stream(**kwargs):
        called.append(kwargs["modelId"])
        return queue.pop(0)
    client = MagicMock()
    client.converse_stream.side_effect = converse_stream
    with patch("utils.get_bedrock_client", return_value=client), patch("utils._time.sleep"), \
         patch.dict(os.environ, {"FALLBACK_MODEL_ID": ""}), patch("utils._record_model_failure") as record:
        try:
            text.extend(invoke_model_stream("primary", [{"role": "user", "content": "hi"}],
                                            fallback_model_id=fallback))
        except EventStreamError as exc:
            error = exc.response["Error"]["Code"]
    return text, called, [c.args[0] for c in record.call_args_list], error


STREAM_CODES = ["serviceUnavailableException", "throttlingException", "modelStreamErrorException"]


@pytest.mark.parametrize("code", STREAM_CODES)
def test_fails_over_when_nothing_has_been_sent(code):
    assert _run_streams(_failing(code), _stream("end_turn")) == \
        (["Sorry, ", "I can't help."], ["primary", "fallback"], ["primary"], None)


@pytest.mark.parametrize("code", STREAM_CODES)
def test_never_repeats_text_already_sent(code):
    assert _run_streams(_failing(code, "Part"), _stream("end_turn")) == (["Part"], ["primary"], ["primary"], code)


def test_both_models_failing_counts_each_once():
    code = "serviceUnavailableException"
    assert _run_streams(_failing(code), _failing(code)) == ([], ["primary", "fallback"], ["primary", "fallback"], code)


def test_other_stream_errors_neither_fail_over_nor_count():
    assert _run_streams(_failing("validationException"), _stream("end_turn")) == \
        ([], ["primary"], [], "validationException")


def test_without_a_fallback_the_failure_is_counted_and_raised():
    code = "serviceUnavailableException"
    assert _run_streams(_failing(code), fallback="") == ([], ["primary"], ["primary"], code)
