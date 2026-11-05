"""Unit tests for circuit breaker model failover logic."""

import os
from unittest.mock import patch

# Minimal env so utils and handler can be imported without real AWS
os.environ.setdefault("BEDROCK_MODEL_ID",             "anthropic.claude-3-5-sonnet-20241022-v2:0")
os.environ.setdefault("FALLBACK_MODEL_ID",            "anthropic.claude-3-haiku-20240307-v1:0")
os.environ.setdefault("MODEL_FAILOVER_THRESHOLD",     "5")
os.environ.setdefault("COST_BUDGET_TABLE",            "accelerator-cost-budgets")
os.environ.setdefault("APPCONFIG_APP_ID",             "")
os.environ.setdefault("POWERTOOLS_SERVICE_NAME",      "accelerator-test")
os.environ.setdefault("POWERTOOLS_METRICS_NAMESPACE", "GenAIAccelerator")
os.environ.setdefault("EMBEDDING_MODEL_ID",           "amazon.titan-embed-text-v2:0")

class TestApplyModelFailover:
    def _apply(self, flags: dict, failure_count: int = 0, threshold: int = 5):
        from handler import _apply_model_failover

        with patch("handler.get_model_failure_count", return_value=failure_count):
            return _apply_model_failover(flags)

    def test_below_threshold_keeps_active_model(self):
        flags = {"activeModel": "primary", "fallbackModel": "fallback"}
        result = self._apply(flags, failure_count=4, threshold=5)
        assert result["activeModel"] == "primary"

    def test_at_threshold_promotes_fallback(self):
        flags = {"activeModel": "primary", "fallbackModel": "fallback"}
        result = self._apply(flags, failure_count=5, threshold=5)
        assert result["activeModel"] == "fallback"

    def test_no_fallback_configured_leaves_flags_unchanged(self):
        flags = {"activeModel": "primary", "fallbackModel": ""}
        result = self._apply(flags, failure_count=99)
        assert result["activeModel"] == "primary"

    def test_same_model_skips_check(self):
        flags = {"activeModel": "same-model", "fallbackModel": "same-model"}
        result = self._apply(flags, failure_count=99)
        assert result["activeModel"] == "same-model"

    def test_other_flags_preserved_after_promotion(self):
        flags = {
            "activeModel": "primary",
            "fallbackModel": "fallback",
            "enableAI": True,
            "maintenanceMode": False,
        }
        result = self._apply(flags, failure_count=10)
        assert result["activeModel"] == "fallback"
        assert result["enableAI"] is True
        assert result["maintenanceMode"] is False


class TestGetFlags:
    """AppConfig rejects a poll made before NextPollIntervalInSeconds ("Request too early")."""

    def _setup(self, monkeypatch, clock: list[float]):
        import io
        from unittest.mock import MagicMock

        import handler
        for name, value in [("APPCONFIG_APP_ID", "app"), ("APPCONFIG_ENV_ID", "env"),
                            ("APPCONFIG_PROFILE_ID", "profile")]:
            monkeypatch.setenv(name, value)
        client = MagicMock()
        client.start_configuration_session.return_value = {"InitialConfigurationToken": "t0"}
        client.get_latest_configuration.side_effect = lambda **_: {
            "NextPollConfigurationToken": "t1",
            "NextPollIntervalInSeconds":  15,
            "Configuration": io.BytesIO(b'{"activeModel": "from-appconfig"}'),
        }
        monkeypatch.setattr(handler, "_appconfig", client)
        monkeypatch.setattr(handler, "_session_token", None)
        monkeypatch.setattr(handler, "_cached_config", None)
        monkeypatch.setattr(handler, "_next_poll_at", 0.0)
        monkeypatch.setattr(handler.time, "monotonic", lambda: clock[0])
        return handler, client

    def test_calls_within_the_poll_interval_reuse_the_cached_flags(self, monkeypatch):
        clock = [1000.0]
        handler, client = self._setup(monkeypatch, clock)

        assert handler._get_flags()["activeModel"] == "from-appconfig"
        clock[0] += 5
        assert handler._get_flags()["activeModel"] == "from-appconfig"
        assert client.get_latest_configuration.call_count == 1

    def test_polls_again_once_the_interval_has_passed(self, monkeypatch):
        clock = [1000.0]
        handler, client = self._setup(monkeypatch, clock)

        handler._get_flags()
        clock[0] += 15
        handler._get_flags()
        assert client.get_latest_configuration.call_count == 2
        client.get_latest_configuration.assert_called_with(ConfigurationToken="t1")
