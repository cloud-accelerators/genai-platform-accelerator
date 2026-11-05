"""
Circuit Breaker Lambda — reads AppConfig feature flags.

The AppConfig session token and the flags are kept across warm invocations. AppConfig
rejects a poll made before the interval it returned has passed, so calls in between
reuse the cached flags.

Model failover: after loading flags, the failure counter for activeModel is checked
against MODEL_FAILOVER_THRESHOLD.  When the threshold is exceeded the returned flags
contain fallbackModel as the activeModel so the router automatically uses it.
"""

import json
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../shared/src"))
import boto3
from aws_lambda_powertools.metrics import MetricUnit
from aws_lambda_powertools.utilities.typing import LambdaContext
from utils import get_model_failure_count, logger, metrics, tracer

_appconfig  = boto3.client("appconfigdata")
_session_token: str | None  = None
_cached_config: dict | None = None
# Shortest poll interval AppConfig allows, used until it returns its own
_POLL_INTERVAL_SECS = 15
# time.monotonic() before which AppConfig would reject a poll as "Request too early"
_next_poll_at = 0.0


def _default_flags() -> dict:
    return {
        "enableAI":             True,
        "enableSemanticCache":  True,
        "enableLlmJudge":       True,
        "enableHitlEscalation": True,
        "activeModel":          os.environ.get("BEDROCK_MODEL_ID", ""),
        "fallbackModel":        os.environ.get("FALLBACK_MODEL_ID",
                                    os.environ.get("JUDGE_MODEL_ID", "")),
        "maintenanceMode":      False,
    }


@tracer.capture_method
def _get_flags() -> dict:
    global _session_token, _cached_config, _next_poll_at

    app_id     = os.environ.get("APPCONFIG_APP_ID", "")
    env_id     = os.environ.get("APPCONFIG_ENV_ID", "")
    profile_id = os.environ.get("APPCONFIG_PROFILE_ID", "")

    if not all([app_id, env_id, profile_id]):
        logger.warning("appconfig_ids_missing")
        return _default_flags()

    if time.monotonic() < _next_poll_at:
        return _cached_config or _default_flags()

    try:
        if not _session_token:
            resp           = _appconfig.start_configuration_session(
                ApplicationIdentifier=app_id,
                EnvironmentIdentifier=env_id,
                ConfigurationProfileIdentifier=profile_id,
                RequiredMinimumPollIntervalInSeconds=_POLL_INTERVAL_SECS,
            )
            _session_token = resp["InitialConfigurationToken"]

        resp           = _appconfig.get_latest_configuration(ConfigurationToken=_session_token)
        _session_token = resp["NextPollConfigurationToken"]
        _next_poll_at  = time.monotonic() + resp.get("NextPollIntervalInSeconds", _POLL_INTERVAL_SECS)

        raw = resp["Configuration"].read()
        # AppConfig returns an empty body when config is unchanged since the last
        # poll — only update _cached_config when there is actually new content.
        if raw:
            _cached_config = json.loads(raw)
            logger.info("appconfig_refreshed")

    except Exception:
        logger.exception("appconfig_fetch_error")

    return _cached_config or _default_flags()


@tracer.capture_method
def _apply_model_failover(flags: dict) -> dict:
    """Promote fallbackModel → activeModel when the failure counter exceeds the threshold.

    This handles the cross-invocation case: invoke_model increments a DynamoDB counter
    each time it has to fall back.  Here we read that counter and, if it has crossed
    MODEL_FAILOVER_THRESHOLD, return the fallback as the activeModel so the router
    routes the NEXT request directly to the healthy model without needing an in-flight
    retry.
    """
    active   = flags.get("activeModel", "")
    fallback = flags.get("fallbackModel", "")
    threshold = int(os.environ.get("MODEL_FAILOVER_THRESHOLD", "5"))

    if not active or not fallback or active == fallback:
        return flags

    failure_count = get_model_failure_count(active)
    if failure_count >= threshold:
        logger.warning("model_circuit_breaker_activated", extra=dict(
            active_model=active, fallback_model=fallback,
            failure_count=failure_count, threshold=threshold,
        ))
        metrics.add_metric("ModelCircuitBreakerActivated", MetricUnit.Count, 1)
        return {**flags, "activeModel": fallback}

    return flags


@tracer.capture_lambda_handler
@logger.inject_lambda_context
@metrics.log_metrics(capture_cold_start_metric=True)
def handler(event: dict, context: LambdaContext) -> dict:
    flags = _get_flags()
    flags = _apply_model_failover(flags)

    if not flags.get("enableAI", True):
        metrics.add_metric("CircuitBreakerOpen", MetricUnit.Count, 1)

    logger.debug("circuit_breaker_flags", extra=dict(flags=flags))
    return flags
