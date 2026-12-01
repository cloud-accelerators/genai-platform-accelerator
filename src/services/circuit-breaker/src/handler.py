"""
Circuit Breaker Lambda — reads AppConfig feature flags.

The flags come from two AppConfig configuration profiles:

- circuit-breakers: the settings copied from env.<env>.json. A deploy that
  changes any of them deploys them all again, so it replaces any edit made here
  by hand.
- incident-switches: enableAI (the kill switch), modelOverrides and
  allowUncheckedBudgets (answer questions whose budgets can't be checked). The stack
  creates this profile once with fixed content and never deploys it again, so a
  switch an operator sets here survives every deploy. Only those keys are
  read from it; any other key is ignored with a warning. Where the profile sets
  one, it wins over the same key in circuit-breakers.

For each profile the AppConfig session token and the content are kept across warm
invocations. AppConfig rejects a poll made before the interval it returned has
passed, so calls in between reuse the cached content.

The flags are returned as configured: the models in them are the deployment's
default models, never switched here. Whether a model has failed too often is
checked where each request's models are chosen (choose_models in the shared utils),
so it works for a use case's own models and the judge's too. A key missing from
AppConfig, such as one added since the flags were last deployed, gets its default.
With allowedModelIds deployed, a model flag or override naming a model outside it
gets its deploy-time value instead (within_deployed_models), since IAM would
refuse every call to it.
"""

import json
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../shared/src"))
import boto3
from aws_lambda_powertools.metrics import MetricUnit
from aws_lambda_powertools.utilities.typing import LambdaContext
from utils import logger, metrics, tracer, within_deployed_models

_appconfig = boto3.client("appconfigdata")
# Shortest poll interval AppConfig allows, used until it returns its own
_POLL_INTERVAL_SECS = 15
# The only keys read from the incident-switches profile
INCIDENT_SWITCHES = ("enableAI", "modelOverrides", "allowUncheckedBudgets")


class _ProfileReader:
    """Polls one AppConfig configuration profile, keeping its content between polls."""

    def __init__(self, profile_env_var: str):
        self.profile_env_var = profile_env_var
        self.session_token: str | None = None
        self.content: dict | None = None
        # time.monotonic() before which AppConfig would reject a poll as "Request too early"
        self.next_poll_at = 0.0

    def read(self) -> dict | None:
        """The profile's content; None if it can't be read and was never read before."""
        app_id     = os.environ.get("APPCONFIG_APP_ID", "")
        env_id     = os.environ.get("APPCONFIG_ENV_ID", "")
        profile_id = os.environ.get(self.profile_env_var, "")

        if not all([app_id, env_id, profile_id]):
            logger.warning("appconfig_ids_missing", extra=dict(profile=self.profile_env_var))
            return None

        if time.monotonic() < self.next_poll_at:
            return self.content

        try:
            if not self.session_token:
                session = _appconfig.start_configuration_session(
                    ApplicationIdentifier=app_id,
                    EnvironmentIdentifier=env_id,
                    ConfigurationProfileIdentifier=profile_id,
                    RequiredMinimumPollIntervalInSeconds=_POLL_INTERVAL_SECS,
                )
                self.session_token = session["InitialConfigurationToken"]

            resp = _appconfig.get_latest_configuration(ConfigurationToken=self.session_token)
            self.session_token = resp["NextPollConfigurationToken"]
            self.next_poll_at  = time.monotonic() + resp.get("NextPollIntervalInSeconds", _POLL_INTERVAL_SECS)

            raw = resp["Configuration"].read()
            # AppConfig returns an empty body when the content is unchanged since the
            # last poll; only replace the kept content when there is new content.
            if raw:
                self.content = json.loads(raw)
                logger.info("appconfig_refreshed", extra=dict(profile=self.profile_env_var))
                self._on_refresh(self.content)

        except Exception:
            logger.exception("appconfig_fetch_error", extra=dict(profile=self.profile_env_var))

        return self.content

    def _on_refresh(self, content: dict) -> None:
        """Hook for checks on new content."""


class _IncidentSwitchesReader(_ProfileReader):
    def _on_refresh(self, content: dict) -> None:
        ignored = sorted(set(content) - set(INCIDENT_SWITCHES))
        if ignored:
            logger.warning("incident_switches_ignored_keys", extra=dict(
                keys=ignored, read_only=list(INCIDENT_SWITCHES)))


_flags_reader     = _ProfileReader("APPCONFIG_PROFILE_ID")
_incident_reader  = _IncidentSwitchesReader("APPCONFIG_INCIDENT_PROFILE_ID")


def _default_flags() -> dict:
    return {
        "enableAI":             True,
        "enableSemanticCache":  True,
        "enableLlmJudge":       True,
        "enableHitlEscalation": True,
        "activeModel":          os.environ.get("BEDROCK_MODEL_ID", ""),
        "fallbackModel":        os.environ.get("FALLBACK_MODEL_ID",
                                    os.environ.get("JUDGE_MODEL_ID", "")),
        "judgeModel":           os.environ.get("JUDGE_MODEL_ID", ""),
        "judgeFallbackModel":   os.environ.get("JUDGE_FALLBACK_MODEL_ID",
                                    os.environ.get("BEDROCK_MODEL_ID", "")),
        "modelOverrides":       {},
        # Never in the content the stack deploys, which must not change
        "allowUncheckedBudgets": False,
    }


@tracer.capture_method
def _get_flags() -> dict:
    """The circuit-breakers profile's flags; {} if it can't be read."""
    return _flags_reader.read() or {}


@tracer.capture_method
def _get_incident_switches() -> dict:
    """The switches set in the incident-switches profile; {} if it can't be read."""
    content = _incident_reader.read() or {}
    return {key: content[key] for key in INCIDENT_SWITCHES if key in content}


@tracer.capture_lambda_handler
@logger.inject_lambda_context
@metrics.log_metrics(capture_cold_start_metric=True)
def handler(event: dict, context: LambdaContext) -> dict:
    # Defaults, then the settings from env.<env>.json, then the switches set for an incident
    flags = {**_default_flags(), **_get_flags(), **_get_incident_switches()}
    # A model the deployment didn't allow (IAM wouldn't let it be called) is never handed on
    flags = within_deployed_models(flags)

    if not flags.get("enableAI", True):
        metrics.add_metric("CircuitBreakerOpen", MetricUnit.Count, 1)

    logger.debug("circuit_breaker_flags", extra=dict(flags=flags))
    return flags
