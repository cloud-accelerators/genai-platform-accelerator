"""Unit tests for parse_model_json in shared utils."""

import json
import os

import pytest

os.environ.setdefault("POWERTOOLS_SERVICE_NAME",      "accelerator-test")
os.environ.setdefault("POWERTOOLS_METRICS_NAMESPACE", "GenAIAccelerator")


def parse_model_json(text):
    from utils import parse_model_json as parse
    return parse(text)


@pytest.mark.parametrize("reply", [
    '{"score": 5, "reasoning": "ok"}',
    # The reply Claude Haiku 4.5 actually gave in dev, despite "no markdown" in the prompt
    '```json\n{\n  "score": 5,\n  "reasoning": "ok"\n}\n```',
    '```\n{"score": 5, "reasoning": "ok"}\n```',
    'Here is my verdict:\n{"score": 5, "reasoning": "ok"}\nThanks.',
])
def test_object_is_found(reply):
    assert parse_model_json(reply) == {"score": 5, "reasoning": "ok"}


def test_array_in_fence():
    assert parse_model_json('```json\n["q1", "q2"]\n```') == ["q1", "q2"]


def test_no_json_raises_decode_error():
    with pytest.raises(json.JSONDecodeError):
        parse_model_json("I cannot assess this answer.")
