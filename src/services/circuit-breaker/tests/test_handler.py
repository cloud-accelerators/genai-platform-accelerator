"""Unit tests for the circuit breaker Lambda, which reads the AppConfig flags."""

import os

# Minimal env so utils and handler can be imported without real AWS
os.environ.setdefault("BEDROCK_MODEL_ID",             "anthropic.claude-3-5-sonnet-20241022-v2:0")
os.environ.setdefault("FALLBACK_MODEL_ID",            "anthropic.claude-3-haiku-20240307-v1:0")
os.environ.setdefault("MODEL_FAILOVER_THRESHOLD",     "5")
os.environ.setdefault("COST_BUDGET_TABLE",            "accelerator-cost-budgets")
os.environ.setdefault("APPCONFIG_APP_ID",             "")
os.environ.setdefault("POWERTOOLS_SERVICE_NAME",      "accelerator-test")
os.environ.setdefault("POWERTOOLS_METRICS_NAMESPACE", "GenAIAccelerator")
os.environ.setdefault("EMBEDDING_MODEL_ID",           "amazon.titan-embed-text-v2:0")

class TestHandler:
    """The flags are returned as configured; the circuit is checked per request, not here."""

    def _run(self, monkeypatch, appconfig_flags: dict) -> dict:
        from unittest.mock import MagicMock

        import handler
        monkeypatch.setattr(handler, "_get_flags", lambda: appconfig_flags)
        context = MagicMock(function_name="circuit-breaker", memory_limit_in_mb=128,
                            invoked_function_arn="arn:aws:lambda:eu-west-2:1:function:cb",
                            aws_request_id="r1")
        return handler.handler({}, context)

    def test_models_are_returned_unswitched(self, monkeypatch):
        flags = self._run(monkeypatch, {"activeModel": "primary", "fallbackModel": "fallback"})
        assert flags["activeModel"] == "primary"
        assert flags["fallbackModel"] == "fallback"

    def test_never_reads_the_failure_counters(self, monkeypatch):
        import handler
        assert not hasattr(handler, "get_model_failure_count")
        assert not hasattr(handler, "_apply_model_failover")

    def test_keys_missing_from_appconfig_get_their_defaults(self, monkeypatch):
        monkeypatch.setenv("JUDGE_MODEL_ID", "judge")
        monkeypatch.setenv("JUDGE_FALLBACK_MODEL_ID", "judge-fallback")
        flags = self._run(monkeypatch, {"activeModel": "primary"})
        assert flags["activeModel"] == "primary"
        assert flags["judgeModel"] == "judge"
        assert flags["judgeFallbackModel"] == "judge-fallback"

    def test_judge_fallback_defaults_to_the_deployment_model(self, monkeypatch):
        monkeypatch.delenv("JUDGE_FALLBACK_MODEL_ID", raising=False)
        monkeypatch.setenv("BEDROCK_MODEL_ID", "main-model")
        flags = self._run(monkeypatch, {})
        assert flags["judgeFallbackModel"] == "main-model"

    def test_appconfig_values_win_over_defaults(self, monkeypatch):
        monkeypatch.setenv("JUDGE_MODEL_ID", "judge")
        flags = self._run(monkeypatch, {"judgeModel": "judge-from-appconfig", "enableAI": False})
        assert flags["judgeModel"] == "judge-from-appconfig"
        assert flags["enableAI"] is False


    def test_a_model_that_wasnt_deployed_is_never_handed_on(self, monkeypatch):
        monkeypatch.setenv("ALLOWED_MODEL_IDS", '["main", "spare"]')
        monkeypatch.setenv("BEDROCK_MODEL_ID", "main")
        flags = self._run(monkeypatch, {"activeModel": "not-deployed", "modelOverrides": {"main": "not-deployed"}})
        assert flags["activeModel"] == "main"
        assert flags["modelOverrides"] == {}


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
