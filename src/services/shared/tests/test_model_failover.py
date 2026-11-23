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

# ── Failure counters (5-minute slots, last 15 minutes) ────────────────────────

class TestModelFailureCounter:
    TABLE = "accelerator-cost-budgets"

    def _count(self, items=None, side_effect=None, now=1_000_000):
        from utils import get_model_failure_count

        with patch("utils.get_dynamodb_resource") as mock_db, \
             patch("utils._time.time", return_value=now):
            batch = mock_db.return_value.batch_get_item
            if side_effect:
                batch.side_effect = side_effect
            else:
                batch.return_value = {"Responses": {self.TABLE: items or []}}
            return get_model_failure_count("some-model"), batch

    def test_zero_when_no_counters(self):
        count, _ = self._count([])
        assert count == 0

    def test_sums_the_last_three_slots(self):
        count, batch = self._count([{"failureCount": 2}, {"failureCount": 3}])
        assert count == 5
        keys = batch.call_args.kwargs["RequestItems"][self.TABLE]["Keys"]
        slot = 1_000_000 // 300
        assert [k["budgetKey"] for k in keys] == [
            f"model-failure:some-model:{slot}",
            f"model-failure:some-model:{slot - 1}",
            f"model-failure:some-model:{slot - 2}",
        ]

    def test_tolerates_ddb_error(self):
        count, _ = self._count(side_effect=Exception("DDB down"))
        assert count == 0

    def test_failure_recorded_in_current_slot_with_short_expiry(self):
        from utils import _record_model_failure

        table = MagicMock()
        with patch("utils.get_dynamodb_resource") as mock_db, \
             patch("utils._time.time", return_value=1_000_000):
            mock_db.return_value.Table.return_value = table
            _record_model_failure("some-model")
        kwargs = table.update_item.call_args.kwargs
        assert kwargs["Key"] == {"budgetKey": f"model-failure:some-model:{1_000_000 // 300}"}
        assert kwargs["ExpressionAttributeValues"][":ttl"] == 1_000_000 + 3600


class TestChooseModels:
    def _choose(self, model, fallback, failures, threshold="5"):
        from utils import choose_models

        with patch.dict(os.environ, {"MODEL_FAILOVER_THRESHOLD": threshold}), \
             patch("utils.get_model_failure_count", return_value=failures) as count:
            return choose_models(model, fallback), count

    def test_below_threshold_keeps_the_pair(self):
        pair, _ = self._choose("primary", "fallback", failures=4)
        assert pair == ("primary", "fallback")

    def test_at_threshold_calls_the_fallback_first_and_retries_the_model(self):
        pair, count = self._choose("primary", "fallback", failures=5)
        assert pair == ("fallback", "primary")
        count.assert_called_once_with("primary")

    def test_threshold_from_environment(self):
        pair, _ = self._choose("primary", "fallback", failures=2, threshold="2")
        assert pair == ("fallback", "primary")

    def test_no_fallback_never_switches_or_reads(self):
        pair, count = self._choose("primary", "", failures=99)
        assert pair == ("primary", "")
        count.assert_not_called()

    def test_same_model_never_switches(self):
        pair, count = self._choose("same", "same", failures=99)
        assert pair == ("same", "same")
        count.assert_not_called()


class TestFallbackFailureCounted:
    """A fallback that fails too is counted, so its own circuit can open."""

    def test_invoke_model_counts_both_models(self):
        from utils import invoke_model

        client = MagicMock()
        client.converse.side_effect = [_client_error("ThrottlingException"),
                                       _client_error("ThrottlingException")]
        with patch("utils.get_bedrock_client", return_value=client), \
             patch("utils._record_model_failure") as record, \
             patch("utils._time.sleep"):
            with pytest.raises(ClientError):
                invoke_model(model_id="primary", fallback_model_id="fallback",
                             messages=[{"role": "user", "content": [{"text": "hi"}]}])
        assert [c.args[0] for c in record.call_args_list] == ["primary", "fallback"]

    def test_fallback_validation_error_not_counted(self):
        from utils import invoke_model

        client = MagicMock()
        client.converse.side_effect = [_client_error("ThrottlingException"),
                                       _client_error("ValidationException")]
        with patch("utils.get_bedrock_client", return_value=client), \
             patch("utils._record_model_failure") as record, \
             patch("utils._time.sleep"):
            with pytest.raises(ClientError):
                invoke_model(model_id="primary", fallback_model_id="fallback",
                             messages=[{"role": "user", "content": [{"text": "hi"}]}])
        assert [c.args[0] for c in record.call_args_list] == ["primary"]

    def test_stream_counts_both_models(self):
        from utils import invoke_model_stream

        client = MagicMock()
        client.converse_stream.side_effect = [_client_error("ThrottlingException"),
                                              _client_error("ServiceUnavailableException")]
        with patch("utils.get_bedrock_client", return_value=client), \
             patch("utils._record_model_failure") as record, \
             patch("utils._time.sleep"):
            with pytest.raises(ClientError):
                list(invoke_model_stream(model_id="primary", fallback_model_id="fallback",
                                         messages=[{"role": "user", "content": [{"text": "hi"}]}]))
        assert [c.args[0] for c in record.call_args_list] == ["primary", "fallback"]

# ── Intelligent Prompt Routing ────────────────────────────────────────────────

class TestIntelligentPromptRouting:
    ROUTING_PROFILE_ARN = "arn:aws:bedrock:eu-west-1:123456789012:prompt-router/abc123example"
    RESOLVED_MODEL      = "arn:aws:bedrock:eu-west-1:123456789012:inference-profile/eu.amazon.nova-lite-v1:0"

    def _routing_response(self, text: str = "hello") -> dict:
        # As Bedrock returns it: the model the router chose is in the trace
        return {
            "output":     {"message": {"content": [{"text": text}]}},
            "usage":      {"inputTokens": 10, "outputTokens": 5},
            "stopReason": "end_turn",
            "trace":      {"promptRouter": {"invokedModelId": self.RESOLVED_MODEL}},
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

    def test_no_routing_trace_falls_back_to_model_id(self):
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
