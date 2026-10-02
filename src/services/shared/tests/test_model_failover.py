"""Unit tests for automatic model failover in invoke_model / invoke_model_stream."""

import os
from unittest.mock import MagicMock, patch

import pytest
from botocore.exceptions import ClientError

os.environ.setdefault("BEDROCK_MODEL_ID",             "anthropic.claude-3-5-sonnet-20241022-v2:0")
os.environ.setdefault("FALLBACK_MODEL_ID",            "anthropic.claude-3-haiku-20240307-v1:0")
os.environ.setdefault("COST_BUDGET_TABLE",            "accelerator-cost-budgets")
os.environ.setdefault("POWERTOOLS_SERVICE_NAME",      "accelerator-test")
os.environ.setdefault("POWERTOOLS_METRICS_NAMESPACE", "GenAIAccelerator")
os.environ.setdefault("EMBEDDING_MODEL_ID",           "amazon.titan-embed-text-v2:0")

def _client_error(code: str) -> ClientError:
    return ClientError(
        {"Error": {"Code": code, "Message": "simulated"}},
        "converse",
    )

def _bedrock_response(text: str = "hello") -> dict:
    return {
        "output": {"message": {"content": [{"text": text}]}},
        "usage":  {"inputTokens": 10, "outputTokens": 5},
        "stopReason": "end_turn",
    }

# ── invoke_model ──────────────────────────────────────────────────────────────

class TestInvokeModelFailover:
    def _call(self, primary_side_effect, fallback_response):
        from utils import invoke_model

        mock_client = MagicMock()
        mock_client.converse.side_effect = [primary_side_effect, fallback_response]

        mock_table = MagicMock()
        mock_table.update_item.return_value = {}

        with patch("utils.get_bedrock_client", return_value=mock_client), \
             patch("utils.get_dynamodb_resource") as mock_db:
            mock_db.return_value.Table.return_value = mock_table
            result = invoke_model(
                model_id="anthropic.claude-3-5-sonnet-20241022-v2:0",
                messages=[{"role": "user", "content": [{"text": "hi"}]}],
            )
        return result, mock_client, mock_table

    def test_failover_on_throttling(self):
        result, client, table = self._call(
            _client_error("ThrottlingException"),
            _bedrock_response("fallback answer"),
        )
        assert result["content"] == "fallback answer"
        assert result["modelUsed"] == "anthropic.claude-3-haiku-20240307-v1:0"
        assert client.converse.call_count == 2
        table.update_item.assert_called_once()

    def test_failover_on_model_not_ready(self):
        result, client, _ = self._call(
            _client_error("ModelNotReadyException"),
            _bedrock_response("ok"),
        )
        assert result["modelUsed"] == "anthropic.claude-3-haiku-20240307-v1:0"

    def test_no_failover_on_validation_error(self):
        from utils import invoke_model

        mock_client = MagicMock()
        mock_client.converse.side_effect = _client_error("ValidationException")

        with patch("utils.get_bedrock_client", return_value=mock_client):
            with pytest.raises(ClientError):
                invoke_model(
                    model_id="anthropic.claude-3-5-sonnet-20241022-v2:0",
                    messages=[{"role": "user", "content": [{"text": "hi"}]}],
                )
        assert mock_client.converse.call_count == 1

    def test_no_failover_when_env_var_unset(self, monkeypatch):
        monkeypatch.delenv("FALLBACK_MODEL_ID", raising=False)
        from utils import invoke_model

        mock_client = MagicMock()
        mock_client.converse.side_effect = _client_error("ThrottlingException")

        with patch("utils.get_bedrock_client", return_value=mock_client):
            with pytest.raises(ClientError):
                invoke_model(
                    model_id="primary-model",
                    messages=[{"role": "user", "content": [{"text": "hi"}]}],
                )
        assert mock_client.converse.call_count == 1

    def test_model_used_is_primary_on_success(self):
        from utils import invoke_model

        mock_client = MagicMock()
        mock_client.converse.return_value = _bedrock_response("ok")

        with patch("utils.get_bedrock_client", return_value=mock_client):
            result = invoke_model(
                model_id="anthropic.claude-3-5-sonnet-20241022-v2:0",
                messages=[{"role": "user", "content": [{"text": "hi"}]}],
            )
        assert result["modelUsed"] == "anthropic.claude-3-5-sonnet-20241022-v2:0"

    def test_jitter_sleep_called_before_fallover(self):
        from utils import _FAILOVER_JITTER_SECS, invoke_model

        mock_client = MagicMock()
        mock_client.converse.side_effect = [
            _client_error("ThrottlingException"),
            _bedrock_response("fallback"),
        ]
        mock_table = MagicMock()
        mock_table.update_item.return_value = {}
        sleep_calls = []

        with patch("utils.get_bedrock_client", return_value=mock_client), \
             patch("utils.get_dynamodb_resource") as mock_db, \
             patch("utils._time.sleep", side_effect=lambda s: sleep_calls.append(s)):
            mock_db.return_value.Table.return_value = mock_table
            invoke_model(
                model_id="anthropic.claude-3-5-sonnet-20241022-v2:0",
                messages=[{"role": "user", "content": [{"text": "hi"}]}],
            )

        assert len(sleep_calls) == 1
        assert 0 <= sleep_calls[0] <= _FAILOVER_JITTER_SECS

    def test_no_sleep_on_primary_success(self):
        from utils import invoke_model

        mock_client = MagicMock()
        mock_client.converse.return_value = _bedrock_response("ok")

        with patch("utils.get_bedrock_client", return_value=mock_client), \
             patch("utils._time.sleep") as mock_sleep:
            invoke_model(
                model_id="anthropic.claude-3-5-sonnet-20241022-v2:0",
                messages=[{"role": "user", "content": [{"text": "hi"}]}],
            )

        mock_sleep.assert_not_called()

# ── get_model_failure_count / _record_model_failure ──────────────────────────

class TestModelFailureCounter:
    def test_get_failure_count_returns_zero_when_absent(self):
        from utils import get_model_failure_count

        mock_table = MagicMock()
        mock_table.get_item.return_value = {}

        with patch("utils.get_dynamodb_resource") as mock_db:
            mock_db.return_value.Table.return_value = mock_table
            count = get_model_failure_count("some-model")

        assert count == 0

    def test_get_failure_count_reads_counter(self):
        from utils import get_model_failure_count

        mock_table = MagicMock()
        mock_table.get_item.return_value = {"Item": {"failureCount": 3}}

        with patch("utils.get_dynamodb_resource") as mock_db:
            mock_db.return_value.Table.return_value = mock_table
            count = get_model_failure_count("some-model")

        assert count == 3

    def test_get_failure_count_tolerates_ddb_error(self):
        from utils import get_model_failure_count

        mock_table = MagicMock()
        mock_table.get_item.side_effect = Exception("DDB down")

        with patch("utils.get_dynamodb_resource") as mock_db:
            mock_db.return_value.Table.return_value = mock_table
            count = get_model_failure_count("some-model")

        assert count == 0

# ── Intelligent Prompt Routing ────────────────────────────────────────────────

class TestIntelligentPromptRouting:
    ROUTING_PROFILE_ARN = "arn:aws:bedrock:eu-west-1:123456789012:prompt-router/abc123example"
    RESOLVED_MODEL      = "anthropic.claude-3-haiku-20240307-v1:0"

    def _routing_response(self, text: str = "hello") -> dict:
        return {
            "output":     {"message": {"content": [{"text": text}]}},
            "usage":      {"inputTokens": 10, "outputTokens": 5},
            "stopReason": "end_turn",
            "ResponseMetadata": {
                "HTTPHeaders": {
                    "x-amzn-bedrock-invoked-model-id": self.RESOLVED_MODEL,
                },
            },
        }

    def test_routing_profile_resolves_actual_model_in_model_used(self):
        from utils import invoke_model

        mock_client = MagicMock()
        mock_client.converse.return_value = self._routing_response("routed answer")

        with patch("utils.get_bedrock_client", return_value=mock_client):
            result = invoke_model(
                model_id=self.ROUTING_PROFILE_ARN,
                messages=[{"role": "user", "content": [{"text": "hi"}]}],
            )
        assert result["modelUsed"] == self.RESOLVED_MODEL
        assert result["content"] == "routed answer"

    def test_no_routing_header_falls_back_to_model_id(self):
        from utils import invoke_model

        mock_client = MagicMock()
        mock_client.converse.return_value = _bedrock_response("direct answer")

        with patch("utils.get_bedrock_client", return_value=mock_client):
            result = invoke_model(
                model_id=self.ROUTING_PROFILE_ARN,
                messages=[{"role": "user", "content": [{"text": "hi"}]}],
            )
        assert result["modelUsed"] == self.ROUTING_PROFILE_ARN

    def test_failure_counter_keys_on_routing_profile_arn_not_resolved_model(self):
        from utils import invoke_model

        mock_client = MagicMock()
        mock_client.converse.side_effect = [
            _client_error("ThrottlingException"),
            _bedrock_response("fallback answer"),
        ]

        mock_table = MagicMock()
        mock_table.update_item.return_value = {}

        with patch("utils.get_bedrock_client", return_value=mock_client), \
             patch("utils.get_dynamodb_resource") as mock_db:
            mock_db.return_value.Table.return_value = mock_table
            invoke_model(
                model_id=self.ROUTING_PROFILE_ARN,
                messages=[{"role": "user", "content": [{"text": "hi"}]}],
            )

        recorded_key = mock_table.update_item.call_args.kwargs["Key"]["budgetKey"]
        assert self.ROUTING_PROFILE_ARN in recorded_key
        assert self.RESOLVED_MODEL not in recorded_key

# ── Retry configuration ───────────────────────────────────────────────────────

class TestRetryConfiguration:
    def test_bedrock_client_uses_standard_retry_mode(self):
        with patch("boto3.client") as mock_boto3:
            from utils import get_bedrock_client
            get_bedrock_client()
        _, call_kwargs = mock_boto3.call_args
        cfg = call_kwargs["config"]
        assert cfg.retries["mode"] == "standard"
        assert cfg.retries["max_attempts"] == 3

    def test_bedrock_agent_client_uses_standard_retry_mode(self):
        with patch("boto3.client") as mock_boto3:
            from utils import get_bedrock_agent_client
            get_bedrock_agent_client()
        _, call_kwargs = mock_boto3.call_args
        cfg = call_kwargs["config"]
        assert cfg.retries["mode"] == "standard"

    def test_jitter_sleep_within_bounds_for_stream_failover(self):
        from utils import _FAILOVER_JITTER_SECS, invoke_model_stream

        mock_client = MagicMock()
        mock_client.converse_stream.side_effect = [
            _client_error("ThrottlingException"),
            {"stream": iter([]), "ResponseMetadata": {"HTTPHeaders": {}}},
        ]
        mock_table = MagicMock()
        mock_table.update_item.return_value = {}
        sleep_calls = []

        with patch("utils.get_bedrock_client", return_value=mock_client), \
             patch("utils.get_dynamodb_resource") as mock_db, \
             patch("utils._time.sleep", side_effect=lambda s: sleep_calls.append(s)):
            mock_db.return_value.Table.return_value = mock_table
            gen = invoke_model_stream(
                model_id="anthropic.claude-3-5-sonnet-20241022-v2:0",
                messages=[{"role": "user", "content": [{"text": "hi"}]}],
            )
            list(gen)  # exhaust generator

        assert len(sleep_calls) == 1
        assert 0 <= sleep_calls[0] <= _FAILOVER_JITTER_SECS
