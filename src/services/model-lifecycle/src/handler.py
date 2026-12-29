"""
Model Lifecycle Lambda — warns operators before a Bedrock model the platform uses is retired.

Runs daily. It collects every model the deployment may call: the answer, judge,
fallback and embedding models from its settings, any model an operator has
put in the AppConfig flags (the default models, allowedModelIds and
modelOverrides), and any model or fallback model a use case in the registry
overrides them with, each of the deployment's prompt routers, and its rerank
model, the rerank models it lists in allowedRerankModelIds and any rerank model a
use case chooses, which are checked in the Region they're called in
(RERANK_REGION), and the embedding model of each Knowledge Base it searches.
Cross-Region inference profiles and prompt routers are followed to the models
behind them (a router's two models and its default, each of which may itself be a
profile), and each model is checked in every Region it runs in, because
Bedrock retires models Region by Region.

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
found. A prompt router is also reminded about ROUTER_REMINDER_DAYS before, since
replacing one takes a config change and a deploy, and Bedrock may not offer a
newer pair that can route; its email names the use cases on it.

It also emails, every day while there are any, the active use cases whose own
model isn't in allowedModelIds, or whose prompt router can't be used (removed
from promptRouters, switched off in AppConfig, or on a runtime that doesn't
route): the router answers them with another model instead. It names, too, those
whose rerank model the deployment no longer allows, which are reranked with the
deployment's rerank model instead.

Invoke it with {"notify": false} to get the report without emailing.
"""

import json
import os
import re
import sys
from datetime import UTC, datetime
from typing import Any

import boto3
from botocore.exceptions import ClientError

sys.path.insert(0, "/opt/python")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../shared/src"))

from aws_lambda_powertools.metrics import MetricUnit
from aws_lambda_powertools.utilities.typing import LambdaContext
from utils import (
    PROMPT_ROUTER_PREFIX,
    allowed_model_ids,
    allowed_rerank_model_ids,
    get_dynamodb_resource,
    get_lambda_client,
    get_sns_client,
    is_prompt_router,
    logger,
    metrics,
    prompt_router_problem,
    prompt_routers,
    rerank_model_arn,
    tracer,
)

REGION = os.environ.get("AWS_REGION", "eu-west-1")

# Days before end of life on which a reminder is emailed; every day of the last week too
REMINDER_DAYS = {180, 120, 90, 60, 30, 14}
FINAL_DAYS = 7
# A prompt router is reminded about earlier too: replacing one needs a config change and a deploy
ROUTER_REMINDER_DAYS = {270}

# The settings that name a model, in the order the email lists them
SETTINGS = {
    "bedrockModelId":   "BEDROCK_MODEL_ID",
    "judgeModelId":     "JUDGE_MODEL_ID",
    "fallbackModelId":  "FALLBACK_MODEL_ID",
    "judgeFallbackModelId": "JUDGE_FALLBACK_MODEL_ID",
    "embeddingModelId": "EMBEDDING_MODEL_ID",
    "knowledgeBaseParsingModelId": "KNOWLEDGE_BASE_PARSING_MODEL_ID",
}

# The AppConfig flags that name a model, and the deploy-time setting each starts from
APPCONFIG_MODEL_FLAGS = {
    "activeModel":        "BEDROCK_MODEL_ID",
    "fallbackModel":      "FALLBACK_MODEL_ID",
    "judgeModel":         "JUDGE_MODEL_ID",
    "judgeFallbackModel": "JUDGE_FALLBACK_MODEL_ID",
}

# Prefixes of cross-Region inference profile IDs, such as eu.anthropic.claude-…
PROFILE_PREFIX = re.compile(r"^(us|us-gov|eu|apac|jp|au|ca|global)\.")

NOT_FOUND_CODES = {"ValidationException", "ResourceNotFoundException"}

_bedrock_clients: dict[str, object] = {}
_bedrock_agent = None


def _bedrock(region: str):
    """Bedrock control-plane client for a Region, reused across warm invocations."""
    if region not in _bedrock_clients:
        _bedrock_clients[region] = boto3.client("bedrock", region_name=region)
    return _bedrock_clients[region]


def _get_bedrock_agent():
    """Client for looking up Knowledge Bases, reused across warm invocations."""
    global _bedrock_agent
    if _bedrock_agent is None:
        _bedrock_agent = boto3.client("bedrock-agent", region_name=REGION)
    return _bedrock_agent


# ── Collect the models in use ────────────────────────────────────────────────

@tracer.capture_method
def read_flags() -> dict:
    """The current AppConfig flags, through the circuit breaker; {} if they can't be read."""
    try:
        response = get_lambda_client().invoke(FunctionName=os.environ["CIRCUIT_BREAKER_FN"],
                                              InvocationType="RequestResponse", Payload=b"{}")
        return json.loads(response["Payload"].read()) or {}
    except Exception:
        logger.warning("model_lifecycle_without_flags", exc_info=True)
        return {}


def _use_cases() -> list[dict]:
    """Every use case's ID, models and whether it's active, reading every page of the registry."""
    table = get_dynamodb_resource().Table(os.environ["USE_CASE_REGISTRY_TABLE"])
    scan = {"ProjectionExpression": "useCaseId, modelId, fallbackModelId, rerankModelId, #active, #runtime",
            "ExpressionAttributeNames": {"#active": "active", "#runtime": "runtime"}}
    items: list[dict] = []
    while True:
        page = table.scan(**scan)
        items.extend(page.get("Items", []))
        if "LastEvaluatedKey" not in page:
            return items
        scan["ExclusiveStartKey"] = page["LastEvaluatedKey"]


@tracer.capture_method
def knowledge_base_models() -> dict[str, str]:
    """The embedding model of each Knowledge Base the deployment searches, by Knowledge Base ID.

    The one use cases search (BEDROCK_KB_ID) and the one the judge checks answers
    against (JUDGE_KB_ID), when set. One that can't be read is logged and left out,
    so the other models are still checked.
    """
    found = {}
    for kb_id in dict.fromkeys(filter(None, (os.environ.get("BEDROCK_KB_ID"), os.environ.get("JUDGE_KB_ID")))):
        try:
            kb = _get_bedrock_agent().get_knowledge_base(knowledgeBaseId=kb_id)["knowledgeBase"]
        except Exception:
            logger.warning("model_lifecycle_without_knowledge_base", extra=dict(knowledge_base_id=kb_id), exc_info=True)
            continue
        # Only a vector Knowledge Base has an embedding model
        arn = kb["knowledgeBaseConfiguration"].get("vectorKnowledgeBaseConfiguration", {}).get("embeddingModelArn")
        if arn:
            # A model in this Region by its ID, so one that's also embeddingModelId is checked once
            region, _, model_id = arn.partition("::foundation-model/")
            found[kb_id] = model_id if model_id and region.endswith(f":{REGION}") else arn
    return found


@tracer.capture_method
def models_in_use(flags: dict | None = None, use_cases: list[dict] | None = None) -> dict[str, list[str]]:
    """Map each model ID the deployment may call to the settings that name it.

    The deploy-time settings; the AppConfig flags where an operator has changed
    a model there, and the models in its allowed list and overrides, since a use
    case or a request can be switched to any of them without a deploy; the
    embedding models of its Knowledge Bases; and every use case's own models.
    """
    flags = flags or {}
    used: dict[str, list[str]] = {}

    def add(model_id: str | None, setting: str) -> None:
        if isinstance(model_id, str) and model_id and setting not in used.get(model_id, []):
            used.setdefault(model_id, []).append(setting)

    for setting, env_var in SETTINGS.items():
        add(os.environ.get(env_var, ""), setting)
    for kb_id, embedding_model in knowledge_base_models().items():
        add(embedding_model, f"embedding model of Knowledge Base {kb_id}")
    rerank_region = os.environ.get("RERANK_REGION", "")
    reranks = bool(os.environ.get("RERANK_MODEL_ID"))

    def add_rerank(model_id: str | None, setting: str) -> None:
        # As an ARN, so it's checked in the Region inbound-rag calls it in, not this one
        if reranks and isinstance(model_id, str) and model_id:
            add(rerank_model_arn(model_id, rerank_region), setting)

    add_rerank(os.environ.get("RERANK_MODEL_ID"), "rerankModelId")
    # Only the listed ones: with no list, a known model need not be offered in the rerank Region
    for listed_rerank in _listed_rerank_models():
        add_rerank(listed_rerank, "allowedRerankModelIds")
    for flag, env_var in APPCONFIG_MODEL_FLAGS.items():
        if flags.get(flag) and flags[flag] != os.environ.get(env_var, ""):
            add(flags[flag], f"AppConfig {flag}")
    listed = flags.get("allowedModelIds")
    if listed is None:
        listed = json.loads(os.environ.get("ALLOWED_MODEL_IDS") or "[]")
    for model_id in listed if isinstance(listed, list) else []:
        add(model_id, "allowedModelIds")
    overrides = flags.get("modelOverrides")
    for original, replacement in (overrides.items() if isinstance(overrides, dict) else []):
        add(replacement, f"AppConfig modelOverrides (in place of {original})")

    routers = prompt_routers()
    for name in routers:
        add(f"{PROMPT_ROUTER_PREFIX}{name}", f"promptRouters.{name}")
    for item in _use_cases() if use_cases is None else use_cases:
        for field in ("modelId", "fallbackModelId"):
            model_id = item.get(field)
            # A router that isn't configured is reported with the use cases that can't use it
            if model_id and model_id.startswith(PROMPT_ROUTER_PREFIX) \
                    and model_id[len(PROMPT_ROUTER_PREFIX):] not in routers:
                continue
            add(model_id, f"use case {item['useCaseId']} ({field})")
        add_rerank(item.get("rerankModelId"), f"use case {item['useCaseId']} (rerankModelId)")
    return used


def _listed_rerank_models() -> list[str]:
    """The deployed allowedRerankModelIds (ALLOWED_RERANK_MODEL_IDS); [] when it isn't set."""
    try:
        listed = json.loads(os.environ.get("ALLOWED_RERANK_MODEL_IDS") or "[]")
    except json.JSONDecodeError:
        return []
    return [m for m in listed if isinstance(m, str)] if isinstance(listed, list) else []


def use_cases_not_allowed(flags: dict, use_cases: list[dict]) -> list[dict]:
    """Active use cases whose own model, fallback or rerank model isn't allowed, or whose router can't be used.

    The router answers their questions with another model instead (their own
    fallback, else the deployment's), and inbound-rag reranks with the
    deployment's rerank model, so they keep working, but not as their
    administrators set them up. A router entry says why it can't be used.
    """
    allowed = allowed_model_ids(flags)
    # None when the deployment reranks nothing, so no use case is reranked and none is listed
    rerank_allowed = allowed_rerank_model_ids()
    found = []
    for item in use_cases:
        if item.get("active", True) is False:
            continue
        for field in ("modelId", "fallbackModelId"):
            model_id = item.get(field)
            if not model_id:
                continue
            if model_id.startswith(PROMPT_ROUTER_PREFIX):
                problem = ("a fallback is never a router" if field == "fallbackModelId"
                           else prompt_router_problem(model_id, flags, item.get("runtime")))
                if problem:
                    found.append({"useCaseId": item["useCaseId"], "setting": field, "modelId": model_id,
                                  "problem": problem})
            elif allowed is not None and model_id not in allowed:
                found.append({"useCaseId": item["useCaseId"], "setting": field, "modelId": model_id})
        rerank = item.get("rerankModelId")
        if rerank and rerank_allowed is not None and rerank not in rerank_allowed:
            found.append({"useCaseId": item["useCaseId"], "setting": "rerankModelId", "modelId": rerank})
    return found


# ── Resolve each ID to foundation models and Regions ─────────────────────────

def _foundation_model(arn: str) -> tuple[str, str]:
    """(Region, model ID) from a foundation-model ARN."""
    region = arn.split(":")[3] or REGION
    return region, arn.split("foundation-model/", 1)[1]


def _router_models(router: dict) -> list[tuple[str, str]] | None:
    """The foundation models behind a router: its models and its default (AWS's fallbackModel).

    Each may be a foundation model or an inference profile, which is followed in
    turn. None when one of them can't be found.
    """
    arns = [m["modelArn"] for m in router.get("models", [])]
    default = (router.get("fallbackModel") or {}).get("modelArn")
    targets: list[tuple[str, str]] = []
    for arn in dict.fromkeys([*arns, *([default] if default else [])]):
        found = resolve(arn)
        if found is None:
            return None
        targets.extend(t for t in found if t not in targets)
    return targets


@tracer.capture_method
def resolve(model_id: str) -> list[tuple[str, str]] | None:
    """The (Region, foundation model ID) pairs behind a configured ID.

    Returns an empty list for models Bedrock doesn't retire on a schedule
    (custom, imported, provisioned), and None when the ID can't be found.
    """
    try:
        if model_id.startswith(PROMPT_ROUTER_PREFIX):
            router = prompt_routers().get(model_id[len(PROMPT_ROUTER_PREFIX):])
            return resolve(router["arn"]) if router else None
        if ":prompt-router/" in model_id or ":default-prompt-router/" in model_id:
            return _router_models(_bedrock(REGION).get_prompt_router(promptRouterArn=model_id))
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


def is_due(check: dict, router: bool = False) -> bool:
    """Whether today's run emails about this problem; a router's also on ROUTER_REMINDER_DAYS."""
    if check["status"] == "NOT_FOUND" or check.get("newlyLegacy"):
        return True
    days = check.get("daysLeft")
    reminders = REMINDER_DAYS | ROUTER_REMINDER_DAYS if router else REMINDER_DAYS
    return days is not None and (days in reminders or days <= FINAL_DAYS)


# ── The email ────────────────────────────────────────────────────────────────

def _describe(problem: dict) -> str:
    lines = [f"- {problem['configuredId']}"]
    lines.append(f"  Used by: {', '.join(problem['usedBy'])}")
    if is_prompt_router(problem["configuredId"]):
        lines.append("  A prompt router: when either of its models retires, every call through it fails. "
                     "Replacing it needs a change to promptRouters and a deploy.")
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


def not_allowed_email(found: list[dict]) -> tuple[str, str]:
    """Subject and body of the email naming use cases on models the deployment doesn't allow."""
    prefix = os.environ["RESOURCE_PREFIX"]
    lines = "\n".join(f"- {f['useCaseId']}: {f['setting']} {f['modelId']}"
                      + (f" ({f['problem']})" if f.get("problem") else "") for f in found)
    body = "\n\n".join([
        "These use cases name a model that isn't in the deployment's allowedModelIds, a prompt "
        "router they can't use, or a rerank model that isn't in allowedRerankModelIds. Their "
        "questions are answered with another model instead (the use case's own fallback model, else "
        "the deployment's), and reranked with the deployment's rerankModelId, so they keep working, "
        "but not with the models they were set up with.",
        lines,
        "What to do: choose an allowed model, rerank model or a configured router for each in the admin "
        "console (or tick Use the default models), or add the model to allowedModelIds or "
        "allowedRerankModelIds, or the router back to promptRouters, and deploy, if it should be allowed.",
    ])
    return f"[{prefix}] Use cases name a model or router this deployment doesn't allow"[:100], body


# ── Handler ──────────────────────────────────────────────────────────────────

@tracer.capture_lambda_handler
@logger.inject_lambda_context
@metrics.log_metrics(capture_cold_start_metric=True)
def handler(event: dict, context: LambdaContext) -> dict:
    notify = (event or {}).get("notify", True) is not False
    now = datetime.now(UTC)

    flags = read_flags()
    use_cases = _use_cases()
    problems: list[dict] = []
    checked: list[dict] = []
    for configured_id, used_by in models_in_use(flags, use_cases).items():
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
            router = is_prompt_router(configured_id)
            problem: dict[str, Any] = {**entry, "checks": found,
                       "status": "NOT_FOUND" if any(c["status"] == "NOT_FOUND" for c in found) else "LEGACY",
                       "due": any(is_due(c, router) for c in found)}
            if days:
                problem["daysLeft"] = min(days)
            problems.append(problem)

    metrics.add_metric("ModelsRetiring", MetricUnit.Count, len(problems))
    days_left = [int(p["daysLeft"]) for p in problems if "daysLeft" in p]
    if days_left:
        metrics.add_metric("ModelDaysToEndOfLife", MetricUnit.Count, min(days_left))

    due = [p for p in problems if p["due"]]
    emailed = False
    if due and notify:
        subject, body = email(due)
        get_sns_client().publish(TopicArn=os.environ["ALERT_TOPIC_ARN"], Subject=subject, Message=body)
        emailed = True

    # Emailed every day while any is left, like a model that can't be found
    not_allowed = use_cases_not_allowed(flags, use_cases)
    if not_allowed and notify:
        subject, body = not_allowed_email(not_allowed)
        get_sns_client().publish(TopicArn=os.environ["ALERT_TOPIC_ARN"], Subject=subject, Message=body)
        emailed = True

    logger.info("model_lifecycle_checked", extra=dict(
        models=len(checked), problems=len(problems), not_allowed=len(not_allowed), emailed=emailed))
    return {"checked": checked, "problems": problems, "notAllowed": not_allowed, "emailed": emailed}
