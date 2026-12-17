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

    def _run(self, monkeypatch, appconfig_flags: dict, incident_switches: dict | None = None) -> dict:
        from unittest.mock import MagicMock

        import handler
        monkeypatch.setattr(handler, "_get_flags", lambda: appconfig_flags)
        monkeypatch.setattr(handler, "_get_incident_switches", lambda: incident_switches or {})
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
        assert flags["enableAI"] is True
        assert flags["modelOverrides"] == {}

    def test_each_model_flag_defaults_to_its_own_setting(self, monkeypatch):
        """No model stands in for another: each comes from its own env.<env>.json setting."""
        for name, value in {"BEDROCK_MODEL_ID": "main", "FALLBACK_MODEL_ID": "backup",
                            "JUDGE_MODEL_ID": "judge", "JUDGE_FALLBACK_MODEL_ID": "judge-backup"}.items():
            monkeypatch.setenv(name, value)
        flags = self._run(monkeypatch, {})
        assert [flags[f] for f in ("activeModel", "fallbackModel", "judgeModel", "judgeFallbackModel")] == [
            "main", "backup", "judge", "judge-backup"]

    def test_appconfig_values_win_over_defaults(self, monkeypatch):
        monkeypatch.setenv("JUDGE_MODEL_ID", "judge")
        flags = self._run(monkeypatch, {"judgeModel": "judge-from-appconfig", "enableAI": False})
        assert flags["judgeModel"] == "judge-from-appconfig"
        assert flags["enableAI"] is False

    def test_incident_switches_win_over_the_deployed_flags(self, monkeypatch):
        monkeypatch.delenv("ALLOWED_MODEL_IDS", raising=False)
        flags = self._run(monkeypatch,
                          {"enableAI": True, "modelOverrides": {}, "activeModel": "primary"},
                          {"enableAI": False, "modelOverrides": {"primary": "spare"}})
        assert flags["enableAI"] is False
        assert flags["modelOverrides"] == {"primary": "spare"}
        assert flags["activeModel"] == "primary"

    def test_the_deployed_flags_apply_where_no_incident_switch_is_set(self, monkeypatch):
        # A deployment from before the incident-switches profile still has them in circuit-breakers
        flags = self._run(monkeypatch, {"enableAI": False}, {})
        assert flags["enableAI"] is False

    def test_the_kill_switch_counts_an_open_circuit(self, monkeypatch):
        import handler
        added = []
        monkeypatch.setattr(handler.metrics, "add_metric",
                            lambda name, unit, value: added.append(name))
        self._run(monkeypatch, {}, {"enableAI": False})
        assert added == ["CircuitBreakerOpen"]

    def test_a_model_that_wasnt_deployed_is_never_handed_on(self, monkeypatch):
        monkeypatch.setenv("ALLOWED_MODEL_IDS", '["main", "spare"]')
        monkeypatch.setenv("BEDROCK_MODEL_ID", "main")
        flags = self._run(monkeypatch, {"activeModel": "not-deployed", "modelOverrides": {"main": "not-deployed"}})
        assert flags["activeModel"] == "main"
        assert flags["modelOverrides"] == {}

    def test_an_incident_override_to_a_model_that_wasnt_deployed_is_dropped(self, monkeypatch):
        monkeypatch.setenv("ALLOWED_MODEL_IDS", '["main", "spare"]')
        flags = self._run(monkeypatch, {}, {"modelOverrides": {"main": "not-deployed"}})
        assert flags["modelOverrides"] == {}


def _appconfig_client(monkeypatch, handler, bodies: list[bytes]):
    """A fake appconfigdata client returning the given bodies, one per poll."""
    import io
    from unittest.mock import MagicMock

    client = MagicMock()
    client.start_configuration_session.return_value = {"InitialConfigurationToken": "t0"}
    polls = iter(bodies)
    client.get_latest_configuration.side_effect = lambda **_: {
        "NextPollConfigurationToken": "t1",
        "NextPollIntervalInSeconds":  15,
        "Configuration": io.BytesIO(next(polls)),
    }
    monkeypatch.setattr(handler, "_appconfig", client)
    return client


class TestProfileReader:
    """AppConfig rejects a poll made before NextPollIntervalInSeconds ("Request too early")."""

    def _setup(self, monkeypatch, clock: list[float], bodies: list[bytes]):
        import handler
        for name, value in [("APPCONFIG_APP_ID", "app"), ("APPCONFIG_ENV_ID", "env"),
                            ("APPCONFIG_PROFILE_ID", "profile")]:
            monkeypatch.setenv(name, value)
        client = _appconfig_client(monkeypatch, handler, bodies)
        monkeypatch.setattr(handler.time, "monotonic", lambda: clock[0])
        return handler._ProfileReader("APPCONFIG_PROFILE_ID"), client

    def test_calls_within_the_poll_interval_reuse_the_kept_content(self, monkeypatch):
        clock = [1000.0]
        reader, client = self._setup(monkeypatch, clock, [b'{"activeModel": "from-appconfig"}'])

        assert reader.read()["activeModel"] == "from-appconfig"
        clock[0] += 5
        assert reader.read()["activeModel"] == "from-appconfig"
        assert client.get_latest_configuration.call_count == 1

    def test_polls_again_once_the_interval_has_passed(self, monkeypatch):
        clock = [1000.0]
        reader, client = self._setup(monkeypatch, clock, [b'{"activeModel": "a"}', b""])

        reader.read()
        clock[0] += 15
        # An empty body means unchanged: the kept content stays
        assert reader.read() == {"activeModel": "a"}
        assert client.get_latest_configuration.call_count == 2
        client.get_latest_configuration.assert_called_with(ConfigurationToken="t1")

    def test_returns_none_without_the_profile_id(self, monkeypatch):
        reader, client = self._setup(monkeypatch, [1000.0], [])
        monkeypatch.delenv("APPCONFIG_PROFILE_ID")
        assert reader.read() is None
        client.start_configuration_session.assert_not_called()

    def test_returns_none_when_appconfig_fails_before_any_read(self, monkeypatch):
        reader, client = self._setup(monkeypatch, [1000.0], [])
        client.start_configuration_session.side_effect = RuntimeError("down")
        assert reader.read() is None


class TestIncidentSwitches:
    """Only enableAI, modelOverrides and allowUncheckedBudgets are read from the incident-switches profile."""

    def _setup(self, monkeypatch, body: bytes):
        import handler
        for name, value in [("APPCONFIG_APP_ID", "app"), ("APPCONFIG_ENV_ID", "env"),
                            ("APPCONFIG_INCIDENT_PROFILE_ID", "incident")]:
            monkeypatch.setenv(name, value)
        client = _appconfig_client(monkeypatch, handler, [body])
        monkeypatch.setattr(handler, "_incident_reader",
                            handler._IncidentSwitchesReader("APPCONFIG_INCIDENT_PROFILE_ID"))
        return handler, client

    def test_reads_its_own_profile(self, monkeypatch):
        handler, client = self._setup(monkeypatch, b'{"enableAI": false, "modelOverrides": {}}')
        assert handler._get_incident_switches() == {"enableAI": False, "modelOverrides": {}}
        assert client.start_configuration_session.call_args.kwargs[
            "ConfigurationProfileIdentifier"] == "incident"

    def test_reads_the_unchecked_budgets_switch_without_a_warning(self, monkeypatch):
        handler, _ = self._setup(monkeypatch, b'{"enableAI": true, "allowUncheckedBudgets": true}')
        warnings = []
        monkeypatch.setattr(handler.logger, "warning", lambda msg, **kw: warnings.append(msg))
        assert handler._get_incident_switches()["allowUncheckedBudgets"] is True
        assert warnings == []

    def test_unchecked_budgets_are_refused_by_default(self):
        import handler
        assert handler._default_flags()["allowUncheckedBudgets"] is False

    def test_other_keys_are_ignored_with_a_warning(self, monkeypatch):
        handler, _ = self._setup(monkeypatch, b'{"enableAI": true, "perUserDailyTokenBudget": 5}')
        warnings = []
        monkeypatch.setattr(handler.logger, "warning", lambda msg, **kw: warnings.append(msg))
        assert handler._get_incident_switches() == {"enableAI": True}
        assert warnings == ["incident_switches_ignored_keys"]

    def test_empty_when_the_profile_isnt_deployed(self, monkeypatch):
        handler, _ = self._setup(monkeypatch, b"{}")
        monkeypatch.delenv("APPCONFIG_INCIDENT_PROFILE_ID")
        assert handler._get_incident_switches() == {}
