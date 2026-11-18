"""
Model Lifecycle Lambda — warns operators before a Bedrock model the platform uses is retired.

Runs daily. It collects every model the deployment calls: the answer, judge,
fallback and embedding models from its settings, and any model or fallback
model a use case in the registry overrides them with. Cross-Region inference
profiles and prompt routers are followed to the models behind them, and each
model is checked in every Region it runs in, because Bedrock retires models
Region by Region.

A model is a problem when Bedrock has marked it Legacy or given it an end-of-life
date, or when its ID can't be found (already retired, or a typo). Custom,
imported and provisioned models are skipped: Bedrock doesn't retire them on a
schedule.

Every run publishes ModelsRetiring (how many models have a problem) and, when
any has an end-of-life date, ModelDaysToEndOfLife (the fewest days left). An
alarm on ModelsRetiring emails the alert topic the first day a problem appears.
The Lambda also emails the details itself, naming each model, its dates and the
settings that use it, on the day a model turns Legacy, when the days left reach
one of REMINDER_DAYS, every day in the last week, and every day a model can't be
found.

Invoke it with {"notify": false} to get the report without emailing.
"""

import os
import re
import sys
from datetime import UTC, datetime

import boto3
from botocore.exceptions import ClientError

sys.path.insert(0, "/opt/python")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../shared/src"))

from aws_lambda_powertools.metrics import MetricUnit
from aws_lambda_powertools.utilities.typing import LambdaContext
from utils import get_dynamodb_resource, get_sns_client, logger, metrics, tracer

REGION = os.environ.get("AWS_REGION", "eu-west-1")

# Days before end of life on which a reminder is emailed; every day of the last week too
REMINDER_DAYS = {180, 120, 90, 60, 30, 14}
FINAL_DAYS = 7

# The settings that name a model, in the order the email lists them
SETTINGS = {
    "bedrockModelId":   "BEDROCK_MODEL_ID",
    "judgeModelId":     "JUDGE_MODEL_ID",
    "fallbackModelId":  "FALLBACK_MODEL_ID",
    "judgeFallbackModelId": "JUDGE_FALLBACK_MODEL_ID",
    "embeddingModelId": "EMBEDDING_MODEL_ID",
}

# Prefixes of cross-Region inference profile IDs, such as eu.anthropic.claude-…
PROFILE_PREFIX = re.compile(r"^(us|us-gov|eu|apac|jp|au|ca|global)\.")

NOT_FOUND_CODES = {"ValidationException", "ResourceNotFoundException"}

_bedrock_clients: dict[str, object] = {}


def _bedrock(region: str):
    """Bedrock control-plane client for a Region, reused across warm invocations."""
    if region not in _bedrock_clients:
        _bedrock_clients[region] = boto3.client("bedrock", region_name=region)
    return _bedrock_clients[region]


# ── Collect the models in use ────────────────────────────────────────────────

@tracer.capture_method
def models_in_use() -> dict[str, list[str]]:
    """Map each model ID the deployment calls to the settings that name it."""
    used: dict[str, list[str]] = {}
    for setting, env_var in SETTINGS.items():
        model_id = os.environ.get(env_var, "")
        if model_id:
            used.setdefault(model_id, []).append(setting)

    table = get_dynamodb_resource().Table(os.environ["USE_CASE_REGISTRY_TABLE"])
    scan = {"ProjectionExpression": "useCaseId, modelId, fallbackModelId"}
    while True:
        page = table.scan(**scan)
        for item in page.get("Items", []):
            for field in ("modelId", "fallbackModelId"):
                if item.get(field):
                    used.setdefault(item[field], []).append(f"use case {item['useCaseId']} ({field})")
        if "LastEvaluatedKey" not in page:
            return used
        scan["ExclusiveStartKey"] = page["LastEvaluatedKey"]


# ── Resolve each ID to foundation models and Regions ─────────────────────────

def _foundation_model(arn: str) -> tuple[str, str]:
    """(Region, model ID) from a foundation-model ARN."""
    region = arn.split(":")[3] or REGION
    return region, arn.split("foundation-model/", 1)[1]


@tracer.capture_method
def resolve(model_id: str) -> list[tuple[str, str]] | None:
    """The (Region, foundation model ID) pairs behind a configured ID.

    Returns an empty list for models Bedrock doesn't retire on a schedule
    (custom, imported, provisioned), and None when the ID can't be found.
    """
    try:
        if ":prompt-router/" in model_id or ":default-prompt-router/" in model_id:
            router = _bedrock(REGION).get_prompt_router(promptRouterArn=model_id)
            return [_foundation_model(m["modelArn"]) for m in router.get("models", [])]
        if "inference-profile/" in model_id or PROFILE_PREFIX.match(model_id):
            profile = _bedrock(REGION).get_inference_profile(inferenceProfileIdentifier=model_id)
            return [_foundation_model(m["modelArn"]) for m in profile.get("models", [])]
        if ":foundation-model/" in model_id:
            return [_foundation_model(model_id)]
        if model_id.startswith("arn:"):
            return []
        return [(REGION, model_id)]
    except ClientError as exc:
        if exc.response["Error"]["Code"] in NOT_FOUND_CODES:
            return None
        raise


# ── Check each model's lifecycle ─────────────────────────────────────────────

def _date(value) -> str:
    return value.strftime("%d-%m-%Y") if value else ""


@tracer.capture_method
def check_model(region: str, model_id: str, now: datetime) -> dict:
    """The lifecycle of one foundation model in one Region."""
    result = {"modelId": model_id, "region": region}
    try:
        lifecycle = _bedrock(region).get_foundation_model(
            modelIdentifier=model_id)["modelDetails"].get("modelLifecycle", {})
    except ClientError as exc:
        code = exc.response["Error"]["Code"]
        if code in NOT_FOUND_CODES:
            return {**result, "status": "NOT_FOUND"}
        # Usually a Region the account hasn't opted in to; the other Regions still count
        logger.info("model_lifecycle_unchecked", extra=dict(model_id=model_id, region=region, error=code))
        return {**result, "status": "UNCHECKED", "error": code}

    end_of_life = lifecycle.get("endOfLifeTime")
    legacy_since = lifecycle.get("legacyTime")
    result.update(status=lifecycle.get("status", "ACTIVE"),
                  legacySince=_date(legacy_since), endOfLife=_date(end_of_life),
                  extendedAccessFrom=_date(lifecycle.get("publicExtendedAccessTime")))
    if end_of_life:
        result["daysLeft"] = (end_of_life - now).days
    if legacy_since:
        result["newlyLegacy"] = legacy_since <= now and (now - legacy_since).days < 1
    return result


def is_problem(check: dict) -> bool:
    return check["status"] in ("LEGACY", "NOT_FOUND") or "daysLeft" in check


def is_due(check: dict) -> bool:
    """Whether today's run emails about this problem."""
    if check["status"] == "NOT_FOUND" or check.get("newlyLegacy"):
        return True
    days = check.get("daysLeft")
    return days is not None and (days in REMINDER_DAYS or days <= FINAL_DAYS)


# ── The email ────────────────────────────────────────────────────────────────

def _describe(problem: dict) -> str:
    lines = [f"- {problem['configuredId']}"]
    lines.append(f"  Used by: {', '.join(problem['usedBy'])}")
    if problem["status"] == "NOT_FOUND":
        lines.append("  Bedrock can't find this model: it may already be retired, or the ID is wrong. "
                     "Every call to it fails.")
        return "\n".join(lines)
    checks = problem["checks"]
    first = min((c for c in checks if "daysLeft" in c), key=lambda c: c["daysLeft"], default=checks[0])
    if first["modelId"] != problem["configuredId"]:
        lines.append(f"  Model: {first['modelId']}")
    lines.append(f"  Status: {first['status']}" + (f" since {first['legacySince']}" if first.get("legacySince") else ""))
    if first.get("extendedAccessFrom"):
        lines.append(f"  Extended access, at a higher price, from: {first['extendedAccessFrom']}")
    if first.get("endOfLife"):
        lines.append(f"  End of life: {first['endOfLife']} ({first['daysLeft']} days), "
                     f"in {', '.join(sorted(c['region'] for c in checks if 'daysLeft' in c))}")
    return "\n".join(lines)


def email(problems: list[dict]) -> tuple[str, str]:
    """Subject and body of the alert."""
    prefix = os.environ["RESOURCE_PREFIX"]
    days = [p["daysLeft"] for p in problems if "daysLeft" in p]
    if any(p["status"] == "NOT_FOUND" for p in problems):
        subject = f"[{prefix}] A Bedrock model the platform uses can't be found"
    elif days:
        subject = f"[{prefix}] A Bedrock model the platform uses retires in {min(days)} days"
    else:
        subject = f"[{prefix}] A Bedrock model the platform uses is now Legacy"
    body = "\n\n".join([
        "Amazon Bedrock is retiring a model this deployment uses. After its end-of-life date, "
        "every call to it fails.",
        "\n\n".join(_describe(p) for p in problems),
        "What to do: choose a replacement, test it on a dev deployment, then change the settings "
        "or use cases listed above. The model access runbook (docs/runbooks/bedrock-model-access.md, "
        "Model lifecycle) has the steps.",
    ])
    return subject[:100], body


# ── Handler ──────────────────────────────────────────────────────────────────

@tracer.capture_lambda_handler
@logger.inject_lambda_context
@metrics.log_metrics(capture_cold_start_metric=True)
def handler(event: dict, context: LambdaContext) -> dict:
    notify = (event or {}).get("notify", True) is not False
    now = datetime.now(UTC)

    problems: list[dict] = []
    checked: list[dict] = []
    for configured_id, used_by in models_in_use().items():
        targets = resolve(configured_id)
        if targets is None:
            checks = [{"modelId": configured_id, "region": REGION, "status": "NOT_FOUND"}]
        else:
            checks = [check_model(region, model_id, now) for region, model_id in targets]
        entry = {"configuredId": configured_id, "usedBy": used_by, "checks": checks,
                 "skipped": targets == []}
        checked.append(entry)

        found = [c for c in checks if is_problem(c)]
        if found:
            days = [c["daysLeft"] for c in found if "daysLeft" in c]
            problem = {**entry, "checks": found,
                       "status": "NOT_FOUND" if any(c["status"] == "NOT_FOUND" for c in found) else "LEGACY",
                       "due": any(is_due(c) for c in found)}
            if days:
                problem["daysLeft"] = min(days)
            problems.append(problem)

    metrics.add_metric("ModelsRetiring", MetricUnit.Count, len(problems))
    days = [p["daysLeft"] for p in problems if "daysLeft" in p]
    if days:
        metrics.add_metric("ModelDaysToEndOfLife", MetricUnit.Count, min(days))

    due = [p for p in problems if p["due"]]
    emailed = False
    if due and notify:
        subject, body = email(due)
        get_sns_client().publish(TopicArn=os.environ["ALERT_TOPIC_ARN"], Subject=subject, Message=body)
        emailed = True

    logger.info("model_lifecycle_checked", extra=dict(
        models=len(checked), problems=len(problems), emailed=emailed))
    return {"checked": checked, "problems": problems, "emailed": emailed}
