"""
Use-Case Registry Lambda — CRUD API for registered use cases.

Manages the catalogue of registered GenAI use cases. Each use case
defines which runtime to use (simple-rag / strands / managed-agent / pipeline)
and its specific configuration overrides.

Routes:
  GET  /registry                  — list all use cases; administrators also get the
                                    deployment's defaults (what a use case gets for a
                                    setting it leaves out) and the choices for the
                                    settings that name an AWS resource
  GET  /registry/{useCaseId}      — get one use case
  POST /registry                  — register a use case (409 if one with that ID is active)
  PUT  /registry/{useCaseId}      — update a use case
  DELETE /registry/{useCaseId}    — deregister (soft delete: active=false; PUT active=true restores it,
                                    POST with the same ID replaces its settings)

Only administrators (adminGroups) may register, change or deregister a use case,
and only they see a use case's full settings; everyone else gets PUBLIC_FIELDS,
what a client needs to offer the use case (ADR-023). Every write records the
caller in createdBy or updatedBy.

Every use case says who may ask it in allowedGroups, ["*"] for every signed-in
caller. A caller who isn't an administrator sees only the use cases they may
ask: the others aren't listed, and fetching one is 404, as if it didn't exist.

An agent in the shared Strands container also says which tools it may use in
allowedTools, in the same way: "gateway:<target>" and "mcp:<server>" entries,
["*"] for every tool or [] for none. Names must exist when they're saved. A
managed-agent use case takes the same entries apart from "mcp:" ones: it uses an
MCP server through the Gateway, as a target.

Use-case schema stored in DynamoDB:
  {
    "useCaseId":                "hr-assistant",          # 3-63 lowercase letters, numbers, hyphens; can't change
    "displayName":              "HR Policy Assistant",   # human-readable name shown in UIs
    "description":              "Answers questions about HR policies and annual leave",
    "category":                 "HR",                    # grouping tag e.g. HR/Finance/Legal
    "tags":                     ["hr", "policies"],      # optional free-form tags
    "runtime":                  "simple-rag" | "strands" | "pipeline" | "managed-agent",
    "allowedGroups":            ["hr-staff"],            # required: who may ask it; ["*"] = every signed-in caller
    "allowedTools":             ["gateway:hr-records"],  # required for an agent in the shared Strands container:
                                                         # "gateway:<target>", "mcp:<server>"; ["*"] = every tool
    "knowledgeIndexName":       "hr-knowledge",          # optional: defaults to useCaseId
    "vectorStoreBackend":       "bedrock-kb",            # optional: s3vectors | opensearch | bedrock-kb,
                                                         # if the deployment created it
    "promptId":                 "XXXXXXXXXX",            # Bedrock Prompt Management ID
    "promptVersion":            "1",                     # Bedrock prompt version (default "1")
    "systemPrompt":             "You are...",            # fallback if no promptId
    "judgePromptId":            "XXXXXXXXXX",            # Bedrock Prompt Management ID for judge
    "judgePromptVersion":       "1",                     # judge prompt version
    "ragTopK":                  5,                       # simple-rag
    "strandsAgentFunctionName": "accelerator-strands-...", # strands — optional; omit for the AgentCore container
    "pipeline": [                                        # pipeline — ordered execution steps
      {"stepId": "retrieve", "useCaseId": "hr-assistant", "description": "..."}
    ],
    "modelId":                  "anthropic.claude...",   # optional override
    "judgeConfidenceThreshold": 3,
    "judgeGroundingMode":       "grounded",  # "grounded" = claims must be in the documents (default)
                                             # "coherence" = relevance and sense only (model-knowledge use cases)
    "enableSemanticCache":      true,
    "enableLlmJudge":           true,
    "enableHitlEscalation":     true,
    "guardrailId":              "...",
    # Optional, stored only when given (OPTIONAL_SETTINGS); left out, the deployment's value applies
    "dailyTokenBudget":         500000,  # tokens a day across all users; 0 = no cap
    "maxTokens":                2048,    # longest answer, in tokens
    "maxConversationTurns":     20,      # turns kept in a session's history
    "similarityThreshold":      0.95,    # semantic cache match, 0-1
    "enableStreaming":          false,   # stream tokens over the WebSocket (simple-rag); off when left out
    "enableConversationMemory": true,
    "enableReranking":          false,   # off: passages keep their search order; left out, the deployment's
    "rerankModelId":            "cohere.rerank-v3-5:0",  # one the deployment allows; left out, the deployment's
    "enableKeywordSearch":      false,   # off: search by meaning only; left out, on for OpenSearch Serverless
    "enableContentCheck":       true,    # check passages and tool results for prompt attacks; off when left out
    "fallbackModelId":          "...",   # model tried when this use case's model fails
    "chunkStrategy":            "semantic",  # fixed | semantic | hierarchical (ingestion)
    "suggestedQuestions":       ["How many days of annual leave do I get?"],  # up to 4, shown by chat UIs
    "userFacing":               false,   # false: people don't ask it directly, such as a pipeline-only step
    "active":                   true,
    "createdAt":                "...",
    "createdBy":                "...",   # caller ID of the administrator who registered it
    "createdByName":            "...",   # their email or name, for showing in UIs
    "updatedAt":                "...",
    "updatedBy":                "...",   # caller ID of the last administrator to change it
    "updatedByName":            "..."    # their email or name
  }
"""

import json
import os
import re
import sys
import time
import urllib.request
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../shared/src"))
import boto3
from aws_lambda_powertools.metrics import MetricUnit
from aws_lambda_powertools.utilities.typing import LambdaContext
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest
from botocore.exceptions import ClientError
from utils import (
    ADMIN,
    DELETION_PREFIX,
    EVERY_CALLER,
    GROUNDED,
    JUDGE_GROUNDING_MODES,
    PROMPT_ROUTER_PREFIX,
    allowed_model_ids,
    allowed_rerank_model_ids,
    available_vector_store_backends,
    caller_groups,
    caller_id,
    caller_name,
    caller_roles,
    deployment_defaults,
    error,
    get_dynamodb_resource,
    get_lambda_client,
    internal_error,
    is_prompt_router,
    json_body,
    knowledge_index,
    logger,
    may_ask,
    metrics,
    prompt_router_problem,
    prompt_routers,
    require_platform_user,
    require_role,
    success,
    tracer,
    use_cases_on_index,
    use_cases_with_other_access,
    vector_store_backend,
)

VALID_RUNTIMES = {"simple-rag", "strands", "pipeline", "managed-agent"}

# The agent runtime on the deployment's AgentCore Harness (ADR-024)
MANAGED_AGENT = "managed-agent"
_MANAGED_AGENT_OFF = ("runtime managed-agent isn't available in this deployment: "
                      "managedAgentRuntime is off")
_MANAGED_AGENT_MCP = ("a managed-agent use case can't name MCP servers (mcp:) directly: add the server to the "
                      "deployment's AgentCore Gateway as an MCP server target and name the target as "
                      "gateway:<target name>. allowedTools may name Gateway targets, [\"*\"] for every "
                      "Gateway tool, or [] for none")
# The harness allows a target's tools as "@gateway/<target>___*", at most 64 characters
_MAX_MANAGED_AGENT_TARGET = 64 - len("@gateway/___*")

CHUNK_STRATEGIES = ("fixed", "semantic", "hierarchical")

# What a caller who isn't an administrator sees of a use case: enough to list and
# ask it. The prompt, models, thresholds and index names are for administrators.
PUBLIC_FIELDS = ("useCaseId", "displayName", "description", "category", "tags", "runtime", "active",
                 "suggestedQuestions", "userFacing")


def _public(item: dict) -> dict:
    return {k: item[k] for k in PUBLIC_FIELDS if k in item}


def _whole(minimum: int):
    def check(value) -> str | None:
        if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
            return f"must be a whole number, {minimum} or more"
        return None
    return check


def _fraction(value) -> str | None:
    if isinstance(value, bool) or not isinstance(value, (int, Decimal)) or not 0 <= value <= 1:
        return "must be a number from 0 to 1"
    return None


def _boolean(value) -> str | None:
    return None if isinstance(value, bool) else "must be true or false"


def _text(value) -> str | None:
    return None if isinstance(value, str) and value else "must be a non-empty string"


def _rerank_model(value) -> str | None:
    """A rerank model the deployment allows (allowedRerankModelIds); it needs the deployment to rerank."""
    problem = _text(value)
    if problem:
        return problem
    allowed = allowed_rerank_model_ids()
    if allowed is None:
        return "can't be set: this deployment reranks nothing, as it has no rerankModelId"
    if value not in allowed:
        return (f"{value} isn't one of the rerank models this deployment allows: {', '.join(sorted(allowed))}. "
                "Leave it out to use the deployment's rerank model")
    return None


MAX_SUGGESTED_QUESTIONS = 4
MAX_QUESTION_LENGTH = 200


def _suggested_questions(value) -> str | None:
    if (not isinstance(value, list) or len(value) > MAX_SUGGESTED_QUESTIONS
            or any(not isinstance(q, str) or not q.strip() or len(q) > MAX_QUESTION_LENGTH for q in value)):
        return (f"must be a list of up to {MAX_SUGGESTED_QUESTIONS} questions, "
                f"each 1-{MAX_QUESTION_LENGTH} characters")
    return None


MAX_GROUP_NAME_LENGTH = 256


def _allowed_groups(value) -> str | None:
    if (not isinstance(value, list) or not value
            or any(not isinstance(g, str) or not g.strip() or len(g) > MAX_GROUP_NAME_LENGTH for g in value)):
        return (f'must be a non-empty list of group names, each 1-{MAX_GROUP_NAME_LENGTH} characters, '
                f'or ["{EVERY_CALLER}"] for every signed-in caller')
    if EVERY_CALLER in value and len(value) > 1:
        return f'can\'t mix "{EVERY_CALLER}" with groups: ["{EVERY_CALLER}"] already lets every signed-in caller in'
    return None


# allowedTools entries: every tool, a Gateway target's tools, an MCP server's tools
EVERY_TOOL     = "*"
TOOL_PREFIXES  = ("gateway:", "mcp:")
MAX_TOOL_SOURCE_LENGTH = 100


def _allowed_tools(value) -> str | None:
    if (not isinstance(value, list)
            or any(not isinstance(t, str) or len(t) > MAX_TOOL_SOURCE_LENGTH
                   or (t != EVERY_TOOL and not any(t.startswith(p) and len(t) > len(p) for p in TOOL_PREFIXES))
                   for t in value)):
        return ('must be a list of "gateway:<target name>" and "mcp:<server name>" entries, '
                f'["{EVERY_TOOL}"] for every tool, or [] for none')
    if EVERY_TOOL in value and len(value) > 1:
        return f'can\'t mix "{EVERY_TOOL}" with named tools: ["{EVERY_TOOL}"] already gives every tool'
    if len(set(value)) != len(value):
        return "names a tool source more than once"
    return None


def runs_in_container(use_case: dict) -> bool:
    """Whether the use case's agent runs in the shared Strands container, where allowedTools applies."""
    return use_case.get("runtime") == "strands" and not use_case.get("strandsAgentFunctionName")


def managed_agent_problem(use_case: dict) -> str | None:
    """Why this deployment can't run the use case on the managed-agent runtime, if it can't."""
    if use_case.get("runtime") != MANAGED_AGENT:
        return None
    if os.environ.get("MANAGED_AGENT_RUNTIME") != "true":
        return _MANAGED_AGENT_OFF
    allowed = use_case.get("allowedTools") or []
    if any(t.startswith("mcp:") for t in allowed):
        return _MANAGED_AGENT_MCP
    too_long = [t for t in allowed if t.startswith("gateway:") and len(t) - len("gateway:") > _MAX_MANAGED_AGENT_TARGET]
    if too_long:
        return (f"a managed-agent use case can use Gateway targets with names of up to "
                f"{_MAX_MANAGED_AGENT_TARGET} characters, not {', '.join(too_long)}")
    return None


def _chunk_strategy(value) -> str | None:
    return None if value in CHUNK_STRATEGIES else f"must be one of: {', '.join(CHUNK_STRATEGIES)}"


# Per-use-case settings the platform reads, stored only when given, so a use
# case that leaves one out follows the deployment's value
OPTIONAL_SETTINGS = {
    "dailyTokenBudget":         _whole(0),     # 0 means no cap
    "maxTokens":                _whole(1),
    "maxConversationTurns":     _whole(1),
    "similarityThreshold":      _fraction,
    "enableStreaming":          _boolean,
    "enableConversationMemory": _boolean,
    "enableReranking":          _boolean,   # left out, on when the deployment has a rerank model
    "rerankModelId":            _rerank_model,  # left out, the deployment's rerank model
    "enableKeywordSearch":      _boolean,   # left out, on where the backend searches by keyword
    "enableContentCheck":       _boolean,   # left out, off
    "fallbackModelId":          _text,
    "chunkStrategy":            _chunk_strategy,
    "suggestedQuestions":       _suggested_questions,
    "userFacing":               _boolean,   # left out, people ask it directly
}


def _validate_settings(body: dict) -> str | None:
    """Reject a per-use-case setting with the wrong type or range."""
    for name, check in OPTIONAL_SETTINGS.items():
        if name in body:
            problem = check(body[name])
            if problem:
                return f"{name} {problem}"
    return None


def _string(value) -> str | None:
    return None if isinstance(value, str) else "must be a string"


# What an agent Lambda's name starts with, after the app name: the only Lambdas
# the Strands adapter's role can invoke (AGENT_FUNCTION_INFIX in lib/invoke-iam.ts)
AGENT_FUNCTION_INFIX = "strands-"


def _agent_function_prefix() -> str:
    return f"{os.environ['RESOURCE_PREFIX']}-{AGENT_FUNCTION_INFIX}"


def _agent_function(value) -> str | None:
    """An agent Lambda's name, with or without an alias; empty for the shared Strands container."""
    if not isinstance(value, str):
        return "must be a string"
    prefix = _agent_function_prefix()
    if value and not re.fullmatch(re.escape(prefix) + r"[A-Za-z0-9-_]+(:[A-Za-z0-9-_$]+)?", value):
        return f"must be a Lambda function name starting with {prefix}, the only agent Lambdas the platform can invoke"
    return None


# Room for a detailed prompt, and far below the models' context; it's sent with
# every question, so a longer one is a mistake that costs on every request
MAX_SYSTEM_PROMPT_CHARS = 20_000


def _system_prompt(value) -> str | None:
    if not isinstance(value, str):
        return "must be a string"
    if len(value) > MAX_SYSTEM_PROMPT_CHARS:
        return f"must be at most {MAX_SYSTEM_PROMPT_CHARS:,} characters"
    return None


def _string_list(value) -> str | None:
    if isinstance(value, list) and all(isinstance(v, str) for v in value):
        return None
    return "must be a list of strings"


def _whole_from_to(lowest: int, highest: int):
    def check(value) -> str | None:
        if isinstance(value, bool) or not isinstance(value, int) or not lowest <= value <= highest:
            return f"must be a whole number from {lowest} to {highest}"
        return None
    return check


# Every field the registry accepts, with its check. useCaseId, runtime, pipeline,
# knowledgeIndexName, vectorStoreBackend and judgeGroundingMode have checks of
# their own, which need more than the value.
FIELD_CHECKS = {
    "displayName":              _text,
    "description":              _string,
    "category":                 _string,
    "tags":                     _string_list,
    "systemPrompt":             _system_prompt,
    "promptId":                 _text,
    "promptVersion":            _text,
    "judgePromptId":            _text,
    "judgePromptVersion":       _text,
    "modelId":                  _text,
    "guardrailId":              _text,
    "strandsAgentFunctionName": _agent_function,   # empty: the shared Strands container
    "ragTopK":                  _whole(1),
    "judgeConfidenceThreshold": _whole_from_to(1, 6),  # 6 sends every answer to review
    "enableSemanticCache":      _boolean,
    "enableLlmJudge":           _boolean,
    "enableHitlEscalation":     _boolean,
    "active":                   _boolean,
    "allowedGroups":            _allowed_groups,
    "allowedTools":             _allowed_tools,
    **OPTIONAL_SETTINGS,
}
_CHECKED_ELSEWHERE = {"useCaseId", "runtime", "pipeline", "knowledgeIndexName",
                      "vectorStoreBackend", "judgeGroundingMode"}
# Set by the registry; accepted in a request, so a client can send back what it
# read, but never stored from one
READ_ONLY_FIELDS = {"createdAt", "createdBy", "createdByName", "updatedAt", "updatedBy", "updatedByName",
                    "overMaximum"}
KNOWN_FIELDS = set(FIELD_CHECKS) | _CHECKED_ELSEWHERE | READ_ONLY_FIELDS


def _validate_fields(body: dict) -> str | None:
    """Reject a field the registry doesn't know, or one with the wrong type or range.

    A misspelt field would otherwise be ignored without a word, leaving the
    setting the caller meant to change as it was. null is a removal (PUT), so
    it isn't type-checked here.
    """
    unknown = sorted(set(body) - KNOWN_FIELDS)
    if unknown:
        return (f"unknown field{'s' if len(unknown) > 1 else ''}: {', '.join(unknown)}. "
                "The API reference lists the use case fields")
    for name, check in FIELD_CHECKS.items():
        if body.get(name) is not None:
            problem = check(body[name])
            if problem:
                return f"{name} {problem}"
    return None

# Index names every backend accepts (the S3 Vectors rules, which are the strictest)
_INDEX_NAME = re.compile(r"^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$")

# A use case ID goes in URLs, S3 folder names and, by default, the index name
_USE_CASE_ID = re.compile(r"^[a-z0-9][a-z0-9-]{1,61}[a-z0-9]$")


# The most each of these can be, so one question can't use far more tokens than
# expected. The same as SETTING_MAXIMUMS in src/infra/lib/config.ts and the
# console's max for each field, which a test checks.
MAXIMUMS = {"ragTopK": 50, "maxTokens": 8192, "maxConversationTurns": 50}


def _over_maximum(use_case: dict) -> dict[str, int]:
    """The use case's settings above their maximum, each with that maximum."""
    return {name: maximum for name, maximum in MAXIMUMS.items()
            if isinstance(use_case.get(name), (int, Decimal)) and use_case[name] > maximum}


def _maximum_problem(body: dict, stored: dict | None = None) -> str | None:
    """Reject a value above its maximum, unless the use case already has that value.

    A use case saved before the maximums existed keeps working, and can be
    saved again as it is.
    """
    for name, maximum in _over_maximum(body).items():
        if body[name] != (stored or {}).get(name):
            return f"{name} must be at most {maximum}"
    return None


def _validate_index_name(index_name: str) -> str | None:
    """Reject an index name the vector stores can't create."""
    if _INDEX_NAME.match(index_name):
        return None
    return (f"knowledgeIndexName '{index_name}' must be 3-63 lowercase letters, numbers, "
            "hyphens or dots, starting and ending with a letter or number. It defaults "
            "to the useCaseId")


def _validate_backend(body: dict) -> str | None:
    """Reject a vectorStoreBackend this deployment didn't create."""
    backend = body.get("vectorStoreBackend")
    if backend is None:
        return None
    available = available_vector_store_backends()
    if backend not in available:
        return f"vectorStoreBackend must be one of: {', '.join(sorted(available))}"
    return None


def _validate_grounding_mode(body: dict) -> str | None:
    """Reject a judgeGroundingMode the judge doesn't know."""
    mode = body.get("judgeGroundingMode")
    if mode is None or mode in JUDGE_GROUNDING_MODES:
        return None
    return f"judgeGroundingMode must be one of: {', '.join(JUDGE_GROUNDING_MODES)}"


def _table():
    return get_dynamodb_resource().Table(os.environ["USE_CASE_REGISTRY_TABLE"])


def _validate(body: dict) -> str | None:
    """Return an error string if body is invalid, else None."""
    unknown_or_wrong = _validate_fields(body)
    if unknown_or_wrong:
        return unknown_or_wrong
    if not body.get("useCaseId"):
        return "useCaseId is required"
    if not isinstance(body["useCaseId"], str) or not _USE_CASE_ID.match(body["useCaseId"]):
        return ("useCaseId must be 3-63 lowercase letters, numbers or hyphens, "
                "starting and ending with a letter or number, such as hr-assistant")
    if not body.get("runtime") or body["runtime"] not in VALID_RUNTIMES:
        return f"runtime must be one of: {', '.join(sorted(VALID_RUNTIMES))}"
    # strands: strandsAgentFunctionName is optional. Without it the use case
    # runs in the shared Strands container on AgentCore Runtime.
    if body["runtime"] == "pipeline":
        # Field name must match what pipeline-executor reads (useCaseConfig["pipeline"])
        # and what the MultiAgentPipeline CDK construct writes.
        steps = body.get("pipeline")
        if not steps or not isinstance(steps, list) or len(steps) == 0:
            return "pipeline (non-empty list of {stepId, useCaseId, description}) is required for pipeline runtime"
        problem = _validate_step_shape(steps, body["useCaseId"])
        if problem:
            return problem
    return (_validate_index_name(knowledge_index(body)) or _validate_backend(body)
            or _validate_grounding_mode(body) or _validate_settings(body))


def _validate_step_shape(steps: list, use_case_id: str) -> str | None:
    """Reject steps without a stepId and useCaseId, repeated stepIds, or a pipeline that's its own step."""
    seen: set[str] = set()
    for number, step in enumerate(steps, start=1):
        if (not isinstance(step, dict) or not isinstance(step.get("stepId"), str) or not step["stepId"]
                or not isinstance(step.get("useCaseId"), str) or not step["useCaseId"]):
            return f"pipeline step {number} needs a stepId and a useCaseId"
        if step["stepId"] in seen:
            return f"pipeline has two steps with stepId '{step['stepId']}'"
        seen.add(step["stepId"])
        if step["useCaseId"] == use_case_id:
            return f"pipeline step '{step['stepId']}' can't be the pipeline itself"
    return None


@tracer.capture_method
def _check_steps_registered(steps: list) -> str | None:
    """Reject a step whose use case isn't registered and active, or is itself a pipeline.

    Checked when a pipeline is registered or its steps change, so a mistake is
    refused at once instead of failing the first question. A step deregistered
    later still fails at question time, in pipeline-executor.
    """
    table = _table()
    for step in steps:
        item = table.get_item(Key={"useCaseId": step["useCaseId"]}).get("Item")
        if not item or not item.get("active", False):
            return f"pipeline step '{step['stepId']}': use case '{step['useCaseId']}' isn't registered"
        if item.get("runtime") == "pipeline":
            return (f"pipeline step '{step['stepId']}': use case '{step['useCaseId']}' is a pipeline, "
                    "and pipelines can't be steps")
    return None


@tracer.capture_method
def _current_flags() -> dict:
    """The current AppConfig flags, through the circuit breaker.

    {} if they can't be read, so the deploy-time values apply (deployment_defaults,
    allowed_model_ids) and the registry still works.
    """
    try:
        response = get_lambda_client().invoke(FunctionName=os.environ["CIRCUIT_BREAKER_FN"],
                                              InvocationType="RequestResponse", Payload=b"{}")
        return json.loads(response["Payload"].read()) or {}
    except Exception:
        logger.warning("registry_without_flags", exc_info=True)
        return {}


def _check_models(body: dict, runtime: str | None = None) -> str | None:
    """Refuse a modelId or fallbackModelId the deployment doesn't allow, or a router where it can't be used.

    A prompt router (ADR-016) is only ever a simple-rag use case's modelId,
    named prompt-router:<name> from the deployment's promptRouters, and not
    switched off. runtime is the use case's runtime after the change.
    """
    named = {field: body[field] for field in ("modelId", "fallbackModelId") if body.get(field)}
    if not named:
        return None
    flags = _current_flags()
    for field, model in named.items():
        if not is_prompt_router(model):
            continue
        if not model.startswith(PROMPT_ROUTER_PREFIX):
            return (f"{field} can't be a router ARN: choose one of the deployment's prompt routers by name, "
                    f"as {PROMPT_ROUTER_PREFIX}<name>")
        if field == "fallbackModelId":
            return ("fallbackModelId can't be a prompt router: the fallback is tried when the model fails, "
                    "so it's always a plain model")
        problem = prompt_router_problem(model, flags, runtime)
        if problem:
            configured = ", ".join(f"{PROMPT_ROUTER_PREFIX}{n}" for n in sorted(prompt_routers())) or "none"
            return f"modelId {model} can't be used: {problem} (configured routers: {configured})"
    allowed = allowed_model_ids(flags)
    if allowed is None:
        return None
    for field, model in named.items():
        if model not in allowed:
            return (f"{field} {model} isn't one of the models this deployment allows: "
                    f"{', '.join(sorted(m for m in allowed if not is_prompt_router(m)))}. "
                    f"Leave it out to use the deployment's model")
    return None


def _router_after(use_case_id: str, body: dict) -> str | None:
    """Check the models of a use case as a change leaves it, so a runtime change can't strand a router."""
    current = _table().get_item(Key={"useCaseId": use_case_id}).get("Item") or {}
    after = {k: v for k, v in {**current, **body}.items() if v is not None}
    if "runtime" in body and is_prompt_router(after.get("modelId")) and "modelId" not in body:
        problem = prompt_router_problem(after["modelId"], _current_flags(), after.get("runtime"))
        if problem:
            return (f"runtime can't change to {after.get('runtime')} while modelId is {after['modelId']}: "
                    f"{problem}. Choose a plain model, or leave modelId out, in the same change")
    return _check_models({k: v for k, v in body.items() if k in ("modelId", "fallbackModelId") and v},
                         after.get("runtime"))


def _allowed_model_choices(models: list[dict] | None, allowed: frozenset[str] | None) -> list[dict] | None:
    """The models to offer: only the allowed ones, including any Bedrock doesn't list. Routers are listed apart."""
    if allowed is None:
        return models
    listed = {m["id"]: m for m in models or []}
    return sorted((listed.get(m) or {"id": m, "name": m, "kind": "listed"} for m in allowed
                   if not is_prompt_router(m)),
                  key=lambda m: m["name"].lower())


# How the console names the rerank models Bedrock offers; any other is shown by its ID
_RERANK_MODEL_NAMES = {"amazon.rerank-v1:0": "Amazon Rerank 1.0", "cohere.rerank-v3-5:0": "Cohere Rerank 3.5"}


def _rerank_model_choices() -> list[dict] | None:
    """The rerank models a use case may choose, by name; None when the deployment reranks nothing."""
    allowed = allowed_rerank_model_ids()
    if allowed is None:
        return None
    return sorted(({"id": m, "name": _RERANK_MODEL_NAMES.get(m, m)} for m in allowed),
                  key=lambda m: m["name"].lower())


def _router_choices(flags: dict) -> list[dict]:
    """The prompt routers a simple-rag use case can choose now: configured and not switched off."""
    return [{"id": f"{PROMPT_ROUTER_PREFIX}{name}", "name": f"Prompt router {name}",
             "description": " or ".join(router.get("models", [])), "kind": "router"}
            for name, router in sorted(prompt_routers().items())
            if prompt_router_problem(f"{PROMPT_ROUTER_PREFIX}{name}", flags, "simple-rag") is None]


# An agent Lambda is offered as a choice when it has this tag; StrandsUseCase sets it
AGENT_TAG_KEY   = "AcceleratorRole"
AGENT_TAG_VALUE = "agent"
# The choices change rarely, so each warm Lambda reads them at most this often
_CHOICES_SECONDS = 300
_choices_cache: dict = {"at": 0.0, "value": None}


def _client(service: str):
    # service is a variable, so the boto3 type stubs can't tell which client this is
    return boto3.client(service, region_name=os.environ.get("AWS_REGION", "eu-west-1"))  # type: ignore[call-overload]


def _pages(call, items_key: str, token_key: str = "nextToken", **kwargs) -> list:
    """Every item from a paginated AWS list call."""
    items: list = []
    while True:
        response = call(**kwargs)
        items.extend(response.get(items_key, []))
        token = response.get(token_key)
        if not token:
            return items
        kwargs[token_key] = token


def _guardrails() -> list[dict]:
    found = _pages(_client("bedrock").list_guardrails, "guardrails")
    return sorted(({"id": g["id"], "name": g.get("name") or g["id"], "description": g.get("description", "")}
                   for g in found), key=lambda g: g["name"].lower())


def _answers_text(model: dict) -> bool:
    """Whether a model takes text and answers in text, so it can answer questions; not an embedding model."""
    return "TEXT" in (model.get("inputModalities") or []) and "TEXT" in (model.get("outputModalities") or [])


def _models() -> list[dict]:
    """Cross-Region inference profiles, then on-demand foundation models, that answer in text.

    An inference profile doesn't say what its model produces, so it's matched to
    its foundation model, by the model ID at the end of the model's ARN.
    """
    bedrock = _client("bedrock")
    profiles = _pages(bedrock.list_inference_profiles, "inferenceProfileSummaries", typeEquals="SYSTEM_DEFINED")
    models = bedrock.list_foundation_models().get("modelSummaries", [])
    active = [m for m in models if (m.get("modelLifecycle") or {}).get("status", "ACTIVE") == "ACTIVE"]
    text_models = {m["modelId"] for m in active if _answers_text(m)}

    def profile_answers_text(profile: dict) -> bool:
        ids = {(m.get("modelArn") or "").split("/")[-1] for m in profile.get("models") or []}
        return bool(ids) and ids <= text_models

    choices = [{"id": p["inferenceProfileId"], "name": p.get("inferenceProfileName") or p["inferenceProfileId"],
                "kind": "profile"} for p in profiles
               if p.get("status", "ACTIVE") == "ACTIVE" and profile_answers_text(p)]
    choices += [{"id": m["modelId"], "name": f"{m.get('providerName', '')} {m.get('modelName', m['modelId'])}".strip(),
                 "kind": "model"} for m in active
                if _answers_text(m) and "ON_DEMAND" in (m.get("inferenceTypesSupported") or [])]
    return choices


def _prompts() -> list[dict]:
    found = _pages(_client("bedrock-agent").list_prompts, "promptSummaries")
    return sorted(({"id": p["id"], "name": p.get("name") or p["id"], "description": p.get("description", "")}
                   for p in found), key=lambda p: p["name"].lower())


def _agent_functions() -> list[dict]:
    """The deployment's agent Lambdas: named as ones the platform can invoke, and tagged as an agent."""
    found = _pages(_client("resourcegroupstaggingapi").get_resources, "ResourceTagMappingList",
                   token_key="PaginationToken", ResourceTypeFilters=["lambda:function"],
                   TagFilters=[{"Key": AGENT_TAG_KEY, "Values": [AGENT_TAG_VALUE]}])
    prefix = _agent_function_prefix()
    names = sorted({r["ResourceARN"].split(":")[-1] for r in found})
    return [{"id": n, "name": n} for n in names if n.startswith(prefix)]


# How the console names each kind of Gateway target
_TARGET_KINDS = {"MCP_SERVER": "MCP server", "LAMBDA": "Lambda function", "OPEN_API_SCHEMA": "OpenAPI",
                 "SMITHY_MODEL": "Smithy model", "API_GATEWAY": "API Gateway"}
# The Gateway names each target's tools "<target>___<tool>"
_TARGET_SEPARATOR = "___"
_GATEWAY_TOOLS_TIMEOUT_SECONDS = 10


def _gateway_tools(gateway_id: str) -> dict[str, list[dict]]:
    """Each Gateway target's tools (name and description), by target name, or {} if they can't be read.

    The Gateway's own MCP tools/list, signed with the registry's role, is the only
    place an MCP server target's tools can be read: the control API lists only
    Lambda targets' schemas. A failure leaves the console without the tools, not
    without the targets.
    """
    region = os.environ.get("AWS_REGION", "eu-west-1")
    url = f"https://{gateway_id}.gateway.bedrock-agentcore.{region}.amazonaws.com/mcp"
    tools: list[dict] = []
    try:
        found = boto3.Session().get_credentials()
        if found is None:
            raise RuntimeError("no AWS credentials to sign the Gateway request with")
        credentials, cursor = found.get_frozen_credentials(), None
        while True:
            message: dict[str, Any] = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
            if cursor:
                message["params"] = {"cursor": cursor}
            body = json.dumps(message).encode()
            signed = AWSRequest(method="POST", url=url, data=body, headers={
                "Content-Type": "application/json", "Accept": "application/json, text/event-stream"})
            SigV4Auth(credentials, "bedrock-agentcore", region).add_auth(signed)
            request = urllib.request.Request(url, data=body, headers=dict(signed.headers), method="POST")
            with urllib.request.urlopen(request, timeout=_GATEWAY_TOOLS_TIMEOUT_SECONDS) as response:  # nosec B310
                result = json.loads(response.read())["result"]
            tools += result.get("tools", [])
            cursor = result.get("nextCursor")
            if not cursor:
                break
    except Exception:
        logger.warning("registry_gateway_tools_unread", extra=dict(gateway_id=gateway_id), exc_info=True)
        return {}
    by_target: dict[str, list[dict]] = {}
    for tool in tools:
        target, separator, name = str(tool.get("name", "")).partition(_TARGET_SEPARATOR)
        if separator:   # leaves out the Gateway's own search tool
            by_target.setdefault(target, []).append({"name": name, "description": tool.get("description", "")})
    return {target: sorted(listed, key=lambda t: t["name"]) for target, listed in by_target.items()}


def _tool_sources(details: bool = True) -> list[dict]:
    """The Gateway targets and MCP servers an agent can be given.

    Every source is listed, ready or not, so a target still being created can be
    chosen. With details, each says what kind it is, and a Gateway target its
    status and the tools it offers, for the admin console; without, only what
    checking a name needs.
    """
    sources = []
    gateway_id = os.environ.get("AGENTCORE_GATEWAY_ID", "")
    if gateway_id:
        targets = _pages(_client("bedrock-agentcore-control").list_gateway_targets, "items",
                         gatewayIdentifier=gateway_id)
        tools = _gateway_tools(gateway_id) if details else {}
        for target in targets:
            source = {"id": f"gateway:{target['name']}", "name": f"Gateway: {target['name']}",
                      "description": target.get("description", "")}
            if details:
                source["kind"] = _TARGET_KINDS.get(target.get("targetType", ""), "Gateway target")
                source["status"] = target.get("status", "")
                if target["name"] in tools:
                    source["tools"] = tools[target["name"]]
            sources.append(source)
    for server in json.loads(os.environ.get("MCP_SERVER_NAMES") or "[]"):
        source = {"id": f"mcp:{server}", "name": f"MCP: {server}", "description": ""}
        if details:
            # Only the agents' container connects to it, so its tools can't be listed here
            source["kind"] = "MCP server, connected directly"
        sources.append(source)
    return sorted(sources, key=lambda s: s["name"].lower())


_CHOICE_SOURCES = {
    "guardrails": _guardrails,
    "models":     _models,
    "prompts":    _prompts,
    "agentFunctions": _agent_functions,
    "toolSources": _tool_sources,
}


@tracer.capture_method
def _current_choices() -> dict:
    """What the settings that name an AWS resource can be set to, by name.

    Each list is read separately and left out if it can't be read, so the admin
    console falls back to a text input for that setting only.
    """
    if _choices_cache["value"] is not None and time.monotonic() - _choices_cache["at"] < _CHOICES_SECONDS:
        return _choices_cache["value"]
    choices: dict = {}
    for name, source in _CHOICE_SOURCES.items():
        try:
            choices[name] = source()
        except Exception:
            logger.warning("registry_choices_unavailable", extra=dict(choice=name), exc_info=True)
    _choices_cache.update(at=time.monotonic(), value=choices)
    return choices


@tracer.capture_method
def _check_tool_sources(allowed: list[str]) -> str | None:
    """Reject an allowedTools entry naming a Gateway target or MCP server the deployment doesn't have.

    Read afresh when the cached list doesn't have a name, so a target added a
    moment ago can be chosen. If the list can't be read, the names are accepted
    and a warning logged, so administrators aren't blocked by a listing outage.
    """
    named = [t for t in allowed if t != EVERY_TOOL]
    if not named:
        return None
    known = {c["id"] for c in _current_choices().get("toolSources", [])}
    if not set(named) <= known:
        try:
            known = {c["id"] for c in _tool_sources(details=False)}
        except Exception:
            logger.warning("registry_tool_sources_unchecked", extra=dict(allowed=named), exc_info=True)
            return None
    unknown = [t for t in named if t not in known]
    if unknown:
        return (f"allowedTools names {', '.join(unknown)}, which this deployment doesn't have. "
                "Use a target of its AgentCore Gateway (gateway:<target name>) or a server in its "
                "mcpServers config (mcp:<server name>)")
    return None


_TOOLS_REQUIRED = (f'allowedTools is required for an agent in the shared Strands container: the Gateway targets '
                   f'("gateway:<target name>") and MCP servers ("mcp:<server name>") it may use, '
                   f'["{EVERY_TOOL}"] for every tool, or [] for none')


@tracer.capture_method
def list_use_cases(full: bool, groups: frozenset[str] = frozenset(), deregistered: bool = False) -> dict:
    """Return the active use cases, sorted by display name.

    Administrators (full) get every one; anyone else only those they may ask.
    With deregistered, administrators get the deregistered ones too, and the
    record of every use case deleted for good (deletions).

    A scan returns at most 1 MB per call, so it follows LastEvaluatedKey until
    the table is read; otherwise use cases past the first page would be missing.
    """
    table = _table()
    kwargs: dict = {"FilterExpression": "active = :t",
                    "ExpressionAttributeValues": {":t": True}}
    if full and deregistered:
        # Every use case, but not the records of deletions, which share the table
        kwargs = {"FilterExpression": "attribute_exists(active)"}
    items: list = []
    while True:
        resp = table.scan(**kwargs)
        items.extend(resp.get("Items", []))
        if "LastEvaluatedKey" not in resp:
            break
        kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]
    items.sort(key=lambda x: (str(x.get("displayName") or x.get("useCaseId", "")).lower(),
                              x.get("useCaseId", "")))
    if not full:
        mine = [_public(item) for item in items if may_ask(item, groups)]
        return success({"useCases": mine, "count": len(mine)})
    flags = _current_flags()
    choices = dict(_current_choices())
    allowed = allowed_model_ids(flags)
    models = _allowed_model_choices(choices.get("models"), allowed)
    if models is not None:
        choices["models"] = models
    if allowed is not None:
        # Every model that can be saved is listed, so the console offers no others
        choices["closed"] = ["models"]
    rerank_models = _rerank_model_choices()
    if rerank_models is not None:
        choices["rerankModels"] = rerank_models
        # Always every rerank model the registry accepts
        choices["closed"] = [*choices.get("closed", []), "rerankModels"]
    # Who else searches each use case's documents, so the console can say so before a deletion
    everyone = _all_use_cases()
    for item in items:
        sharing = use_cases_on_index(everyone, knowledge_index(item, item["useCaseId"]),
                                     vector_store_backend(item), exclude=item["useCaseId"])
        if sharing:
            item["indexSharedWith"] = sharing
        # Not stored: the console warns about them
        over = _over_maximum(item)
        if over:
            item["overMaximum"] = over
    if prompt_routers():
        choices["promptRouters"] = _router_choices(flags)
        for item in items:
            if is_prompt_router(item.get("modelId")):
                problem = prompt_router_problem(item["modelId"], flags, item.get("runtime"))
                if problem:
                    # Not stored: the console shows it, and says which model answers instead
                    item["promptRouterProblem"] = problem
    listing = {"useCases": items, "count": len(items), "defaults": deployment_defaults(flags), "choices": choices}
    if deregistered:
        listing["deletions"] = _deletions()
    return success(listing)


def _deletions() -> list[dict]:
    """Every use case deleted for good: who deleted it, when, and how it went, newest first."""
    table = _table()
    kwargs: dict = {"FilterExpression": "kind = :k", "ExpressionAttributeValues": {":k": "deletion"},
                    "ProjectionExpression": ("useCaseId, deletedUseCaseId, startedAt, completedAt, requestedBy, "
                                             "requestedByName, #s, counts"),
                    "ExpressionAttributeNames": {"#s": "status"}}
    found: list = []
    while True:
        resp = table.scan(**kwargs)
        found.extend(resp.get("Items", []))
        if "LastEvaluatedKey" not in resp:
            break
        kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]
    listed = [{**{k: v for k, v in d.items() if k != "useCaseId"}, "deletionId": d["useCaseId"]} for d in found]
    return sorted(listed, key=lambda d: d["startedAt"], reverse=True)


def _being_deleted(use_case_id: str) -> bool:
    item = _table().get_item(Key={"useCaseId": use_case_id}).get("Item") or {}
    return isinstance(item.get("deletionId"), str)


_BEING_DELETED = "The use case is being deleted; wait for the deletion to finish, or start it again if it failed"


@tracer.capture_method
def get_use_case(use_case_id: str, full: bool, groups: frozenset[str] = frozenset()) -> dict:
    """One use case: all of it for an administrator; otherwise its public fields, if the caller may ask it."""
    item = _table().get_item(Key={"useCaseId": use_case_id}).get("Item")
    # Not found, rather than forbidden, so an ID says nothing about a use case the caller can't ask
    if not item or (not full and not may_ask(item, groups)):
        return error("Use case not found", 404)
    if not full:
        return success(_public(item))
    sharing = use_cases_on_index(_all_use_cases(), knowledge_index(item, use_case_id),
                                 vector_store_backend(item), exclude=use_case_id)
    over = _over_maximum(item)
    return success({**item, **({"indexSharedWith": sharing} if sharing else {}),
                    **({"overMaximum": over} if over else {})})


# What a change must include for who can reach which documents to change
_INDEX_ACCESS_FIELDS = {"knowledgeIndexName", "vectorStoreBackend", "allowedGroups", "active"}


def _index_access_problem(use_case: dict) -> str | None:
    """Refuse sharing an index with a use case that other groups may ask.

    A deregistered use case can't be asked, so nothing is checked until it's
    active again. That also lets the groups of use cases that share an index
    change: deregister all but one, change it, then turn each one back on with
    the new groups.
    """
    if use_case.get("active", True) is False:
        return None
    index = knowledge_index(use_case)
    others = use_cases_with_other_access(_all_use_cases(), use_case)
    if others:
        return (f"the index {index} is also used by {', '.join(others)}, which different groups may ask, so sharing "
                "it would let each one's callers read the other's documents. Use cases can share an index only if "
                "their allowedGroups are the same")
    return None


@tracer.capture_method
def create_use_case(body: dict, caller: str, name: str | None = None) -> dict:
    err = _validate(body) or _maximum_problem(body)
    # null as well as missing: one with no groups would be open to every caller
    if not err and body.get("allowedGroups") is None:
        err = (f'allowedGroups is required: the groups whose members may ask this use case, '
               f'or ["{EVERY_CALLER}"] for every signed-in caller')
    if not err and runs_in_container(body) and "allowedTools" not in body:
        err = _TOOLS_REQUIRED
    if not err:
        err = managed_agent_problem(body)
    if not err and "allowedTools" in body:
        err = _check_tool_sources(body["allowedTools"])
    if not err:
        err = _check_models(body, body["runtime"])
    if not err and body["runtime"] == "pipeline":
        err = _check_steps_registered(body["pipeline"])
    if not err:
        err = _index_access_problem({**body, "active": True})
    if err:
        return error(err, 400)
    if _being_deleted(body["useCaseId"]):
        return error(_BEING_DELETED, 409)

    now  = datetime.now(UTC).isoformat()
    item = {
        "useCaseId":                body["useCaseId"],
        "displayName":              body.get("displayName", body["useCaseId"]),
        "description":              body.get("description", ""),
        "category":                 body.get("category", ""),
        "tags":                     body.get("tags", []),
        "runtime":                  body["runtime"],
        "allowedGroups":            body["allowedGroups"],
        "allowedTools":             body.get("allowedTools"),
        "knowledgeIndexName":       knowledge_index(body),
        "vectorStoreBackend":       body.get("vectorStoreBackend"),
        "promptId":                body.get("promptId"),
        "promptVersion":            body.get("promptVersion", "1"),
        "systemPrompt":             body.get("systemPrompt"),
        "judgePromptId":            body.get("judgePromptId"),
        "judgePromptVersion":       body.get("judgePromptVersion", "1"),
        "ragTopK":                  body.get("ragTopK"),
        "strandsAgentFunctionName": body.get("strandsAgentFunctionName"),
        "pipeline":                 body.get("pipeline"),
        "modelId":                  body.get("modelId"),
        "judgeConfidenceThreshold": body.get("judgeConfidenceThreshold"),
        "judgeGroundingMode":       body.get("judgeGroundingMode", GROUNDED),
        "enableSemanticCache":      body.get("enableSemanticCache", True),
        "enableLlmJudge":           body.get("enableLlmJudge", True),
        "enableHitlEscalation":     body.get("enableHitlEscalation", True),
        "guardrailId":              body.get("guardrailId"),
        "active":                   True,
        "createdAt":                now,
        "createdBy":                caller,
        "createdByName":            name or caller,
        "updatedAt":                now,
        "updatedBy":                caller,
        "updatedByName":            name or caller,
    }
    item.update({name: body[name] for name in OPTIONAL_SETTINGS if name in body})
    # Remove None values to keep DynamoDB clean
    item = {k: v for k, v in item.items() if v is not None}

    # DELETE is a soft delete (active=false), so registering the same ID again
    # replaces a deregistered entry; only an active one is a conflict
    _table().put_item(Item=item,
                      ConditionExpression=("attribute_not_exists(useCaseId) OR "
                                           "(active = :inactive AND attribute_not_exists(deletionId))"),
                      ExpressionAttributeValues={":inactive": False})

    logger.info("use_case_created", extra=dict(use_case_id=body["useCaseId"],
                                               runtime=body["runtime"], caller=caller))
    metrics.add_metric("UseCaseRegistered", MetricUnit.Count, 1)
    return success(item, 201)


# Settings a change can't remove (send null), because the use case needs them
_NOT_REMOVABLE = ("runtime", "active", "pipeline", "allowedGroups", "allowedTools")


def _needs_tools_now(use_case_id: str, body: dict) -> str | None:
    """Require allowedTools when a change moves a use case into the shared Strands container.

    A use case already there without allowedTools was registered before it
    existed, and keeps every tool until an administrator sets it.
    """
    current = _table().get_item(Key={"useCaseId": use_case_id}).get("Item")
    if not current or runs_in_container(current) or "allowedTools" in current:
        return None
    after = {**current, **body}
    after = {k: v for k, v in after.items() if v is not None}
    return _TOOLS_REQUIRED if runs_in_container(after) else None


def _managed_agent_after(use_case_id: str, body: dict) -> str | None:
    """Check a change that makes, or keeps, the use case a managed-agent one."""
    current = _table().get_item(Key={"useCaseId": use_case_id}).get("Item") or {}
    after = {k: v for k, v in {**current, **body}.items() if v is not None}
    return managed_agent_problem(after)


@tracer.capture_method
def update_use_case(use_case_id: str, body: dict, caller: str, name: str | None = None) -> dict:
    """Change the settings in body; a setting set to null is removed, so the deployment's value applies again."""
    removed = [k for k, v in body.items() if v is None]
    kept_required = [k for k in removed if k in _NOT_REMOVABLE]
    if kept_required:
        return error(f"{kept_required[0]} can't be removed", 400)
    given = {k: v for k, v in body.items() if v is not None}
    err = (_validate_fields(body) or _validate_backend(given) or _validate_grounding_mode(given)
           or _validate_settings(given))
    if not err and _over_maximum(given):
        err = _maximum_problem(given, _table().get_item(Key={"useCaseId": use_case_id}).get("Item"))
    if not err and "runtime" in given and given["runtime"] not in VALID_RUNTIMES:
        err = f"runtime must be one of: {', '.join(sorted(VALID_RUNTIMES))}"
    if not err and "knowledgeIndexName" in given:
        err = _validate_index_name(str(given["knowledgeIndexName"]))
    if not err and "pipeline" in given:
        steps = given["pipeline"]
        if not isinstance(steps, list) or not steps:
            err = "pipeline must be a non-empty list of {stepId, useCaseId, description}"
        else:
            err = _validate_step_shape(steps, use_case_id) or _check_steps_registered(steps)
    # Before the tool names are checked, so a managed-agent use case is told it takes no MCP servers
    if not err and ("runtime" in body or "allowedTools" in body):
        err = _managed_agent_after(use_case_id, body)
    if not err and "allowedTools" in given:
        err = _check_tool_sources(given["allowedTools"])
    if not err:
        err = _router_after(use_case_id, body)
    if not err and ("runtime" in body or "strandsAgentFunctionName" in body) and "allowedTools" not in given:
        err = _needs_tools_now(use_case_id, body)
    if not err and _INDEX_ACCESS_FIELDS & set(body):
        current = _table().get_item(Key={"useCaseId": use_case_id}).get("Item")
        if current:
            after = {k: v for k, v in {**current, **body}.items() if v is not None}
            err = _index_access_problem({**after, "useCaseId": use_case_id})
    if err:
        return error(err, 400)
    if _being_deleted(use_case_id):
        return error(_BEING_DELETED, 409)
    now   = datetime.now(UTC).isoformat()
    table = _table()
    # Where its documents are now, so a change of index or backend can move them
    before = table.get_item(Key={"useCaseId": use_case_id}).get("Item") or {}

    # Build update expression dynamically from provided fields
    updatable = ["displayName", "description", "category", "tags",
                 "runtime", "knowledgeIndexName", "vectorStoreBackend",
                 "promptId", "promptVersion", "systemPrompt",
                 "judgePromptId", "judgePromptVersion",
                 "ragTopK",
                 "strandsAgentFunctionName", "pipeline", "modelId", "judgeConfidenceThreshold",
                 "judgeGroundingMode",
                 "enableSemanticCache", "enableLlmJudge", "enableHitlEscalation",
                 "guardrailId", "active", "allowedGroups", "allowedTools", *OPTIONAL_SETTINGS]

    expr_parts, remove_parts, names, values = [], [], {}, {":now": now}
    for field in updatable:
        if field not in body:
            continue
        names[f"#{field}"] = field
        if body[field] is None:
            remove_parts.append(f"#{field}")
        else:
            expr_parts.append(f"#{field} = :{field}")
            values[f":{field}"] = body[field]

    if not expr_parts and not remove_parts:
        return error("No updatable fields provided", 400)

    expr_parts.append("#updatedAt = :now")
    names["#updatedAt"] = "updatedAt"
    expr_parts.append("#updatedBy = :caller")
    names["#updatedBy"] = "updatedBy"
    values[":caller"] = caller
    expr_parts.append("#updatedByName = :callerName")
    names["#updatedByName"] = "updatedByName"
    values[":callerName"] = name or caller

    table.update_item(
        Key={"useCaseId": use_case_id},
        UpdateExpression="SET " + ", ".join(expr_parts)
                         + (" REMOVE " + ", ".join(remove_parts) if remove_parts else ""),
        ExpressionAttributeNames=names,
        ExpressionAttributeValues=values,
        ConditionExpression="attribute_exists(useCaseId)",
    )

    logger.info("use_case_updated", extra=dict(use_case_id=use_case_id, caller=caller,
                                               fields=[f for f in updatable if f in body],
                                               removed=[f for f in updatable if f in removed]))
    result: dict[str, Any] = {"useCaseId": use_case_id, "updatedAt": now, "updatedBy": caller}
    move = _start_index_move(use_case_id, before, body)
    if move:
        result["indexMove"] = move
    return success(result)


def _all_use_cases() -> list[dict]:
    """Every registered use case, active or deregistered, without the deletion records beside them."""
    table, found = _table(), []
    kwargs: dict[str, Any] = {}
    while True:
        page = table.scan(**kwargs)
        found += [i for i in page.get("Items", []) if not str(i.get("useCaseId", "")).startswith(DELETION_PREFIX)]
        if "LastEvaluatedKey" not in page:
            return found
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def _start_index_move(use_case_id: str, before: dict, body: dict) -> dict | None:
    """Move the use case's documents if the change gave it another index or backend; the move, or None.

    The knowledge-index Lambda does the work in the background: it clears the
    old index (deleting it if no other use case uses it), sends the use case's
    documents back to ingestion and replays its reviewed answers.
    """
    if not before or not ({"knowledgeIndexName", "vectorStoreBackend"} & set(body)):
        return None
    after = {k: v for k, v in {**before, **body}.items() if v is not None}
    old = (knowledge_index(before, use_case_id), vector_store_backend(before))
    new = (knowledge_index(after, use_case_id), vector_store_backend(after))
    if old == new:
        return None
    job = {"useCaseId": use_case_id, "fromIndex": old[0], "fromBackend": old[1],
           "toIndex": new[0], "toBackend": new[1]}
    get_lambda_client().invoke(FunctionName=os.environ["KNOWLEDGE_INDEX_FN"], InvocationType="Event",
                               Payload=json.dumps({"move": job}).encode())
    logger.info("index_move_started", extra=job)
    metrics.add_metric("KnowledgeIndexMoveStarted", MetricUnit.Count, 1)
    return {k: v for k, v in job.items() if k != "useCaseId"}


@tracer.capture_method
def deregister_use_case(use_case_id: str, caller: str, name: str | None = None) -> dict:
    """Soft-delete — sets active=false rather than deleting the item."""
    now = datetime.now(UTC).isoformat()
    _table().update_item(
        Key={"useCaseId": use_case_id},
        UpdateExpression="SET active = :f, updatedAt = :now, updatedBy = :caller, updatedByName = :callerName",
        ExpressionAttributeValues={":f": False, ":now": now, ":caller": caller, ":callerName": name or caller},
        ConditionExpression="attribute_exists(useCaseId)",
    )
    logger.info("use_case_deregistered", extra=dict(use_case_id=use_case_id, caller=caller))
    metrics.add_metric("UseCaseDeregistered", MetricUnit.Count, 1)
    return success({"useCaseId": use_case_id, "active": False})


@tracer.capture_lambda_handler
@logger.inject_lambda_context
@metrics.log_metrics(capture_cold_start_metric=True)
def handler(event: dict, context: LambdaContext) -> dict:
    method      = event.get("httpMethod", "GET")
    path_params = event.get("pathParameters") or {}
    use_case_id = path_params.get("useCaseId")

    try:
        if method == "GET":
            refused = require_platform_user(event)
            if refused:
                return refused
            full   = ADMIN in caller_roles(event)
            groups = caller_groups(event)
            if use_case_id:
                return get_use_case(use_case_id, full, groups)
            query = event.get("queryStringParameters") or {}
            return list_use_cases(full, groups, deregistered=query.get("includeDeregistered") == "true")

        refused = require_role(event, ADMIN)
        if refused:
            return refused
        caller, name = caller_id(event), caller_name(event)

        body: dict = {}
        if method in ("POST", "PUT"):
            # Decimals, not floats: DynamoDB rejects floats (similarityThreshold)
            body, refused = json_body(event, parse_float=Decimal)
            if refused:
                return refused

        if method == "POST":
            return create_use_case(body, caller, name)
        if method == "PUT" and use_case_id:
            return update_use_case(use_case_id, body, caller, name)
        if method == "DELETE" and use_case_id:
            return deregister_use_case(use_case_id, caller, name)

        return error("Not found", 404)

    except Exception as exc:
        # By its code: looking the exception class up on the table can itself fail
        if isinstance(exc, ClientError) and exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return error("Use case already exists or not found", 409)
        logger.exception("registry_unhandled_error")
        return internal_error(event)
