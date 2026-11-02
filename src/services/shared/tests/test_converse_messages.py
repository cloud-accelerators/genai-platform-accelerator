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
