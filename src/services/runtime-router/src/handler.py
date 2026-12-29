"""
Runtime Router Lambda — entry point for every POST /query request.

Runs the shared request pipeline, then dispatches to the use case's runtime:
  - Guards: idempotency, circuit breaker, cost and per-use-case token budgets,
    use case access (allowedGroups, and every step of a pipeline), pre-validation
  - Context: use-case registry lookup, the caller's own session (a new one per
    conversation), conversation memory (ConversationStore),
    semantic cache lookup
  - Dispatch: simple-rag runs synchronously; strands, pipeline and managed-agent start the agent execution Step Functions workflow and return 202
  - After a sync answer: LLM-as-Judge, HITL escalation below the confidence
    threshold, cache write, audit log. A guardrail block skips the judge, HITL,
    cache and conversation history, and is recorded in the audit log

Per-use-case X-Ray annotations are added for observability, and the streaming
flag is passed through to runtimes.
"""

import hashlib
import json
import os
import sys
import time
import uuid
from datetime import UTC, datetime

import boto3
from botocore.exceptions import ClientError

sys.path.insert(0, "/opt/python")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../shared/src"))

from aws_lambda_powertools.metrics import MetricUnit
from aws_lambda_powertools.utilities.typing import LambdaContext
from utils import (
    ESCALATED_ANSWER,
    MODEL_FLAGS,
    SESSION_ID_PATTERN,
    AgentCoreMemoryStore,
    BudgetUncheckedError,
    ConversationStore,
    CostEnforcer,
    answer_settings,
    caller_groups,
    caller_id,
    count_platform_wide,
    deployment_defaults,
    error,
    from_dynamodb,
    get_dynamodb_resource,
    get_lambda_client,
    get_runtime_agentcore_client,
    get_sfn_client,
    internal_error,
    invoke_agentcore_runtime,
    invoke_runtime_lambda,
    json_body,
    judge_grounding_mode,
    judge_models,
    knowledge_index,
    logger,
    may_ask,
    metrics,
    require_platform_user,
    resolve_models,
    runtime_failure_message,
    save_turn,
    success,
    tokens_used,
    tracer,
    write_audit_record,
)

_lambda_client = get_lambda_client()
_cost_enforcer = CostEnforcer()

# Lambda-backed runtimes (simple-rag always uses Lambda)
RUNTIME_FN_MAP = {
    "simple-rag": lambda: os.environ["RUNTIME_SIMPLE_RAG_FN"],
    "strands":    lambda: os.environ.get("RUNTIME_STRANDS_FN"),  # Lambda fallback
}

# Runtimes that exceed the 29-second API GW timeout — executed asynchronously
# via the Agent Execution SFN. Client polls GET /query/{requestId} for the result.
# pipeline is async-only: agent-dispatcher invokes pipeline-executor inside the SFN,
# so it has no Lambda in RUNTIME_FN_MAP and no sync fallback.
ASYNC_RUNTIMES = {"strands", "pipeline", "managed-agent"}

# Agent runtimes that add the user's long-term memories to the agent's instructions
MEMORY_RUNTIMES = {"strands", "managed-agent"}


class LambdaFailedError(Exception):
    """A Lambda the router called failed with an unhandled error or timed out."""


def _invoke(fn_name: str, payload: dict) -> dict:
    """Invoke one of the platform's Lambdas and return its result.

    Raises LambdaFailedError if the function crashed or timed out. Its error
    payload would otherwise be read as an answer, so a safety check that never
    ran (the circuit breaker, pre-validation) would count as passed.
    """
    resp = _lambda_client.invoke(
        FunctionName=fn_name,
        InvocationType="RequestResponse",
        Payload=json.dumps(payload).encode(),
    )
    raw = resp["Payload"].read()
    result = json.loads(raw) if raw else {}
    if resp.get("FunctionError"):
        logger.error("lambda_failed", extra=dict(
            function_name=fn_name,
            error_type=result.get("errorType") if isinstance(result, dict) else None,
            error_message=result.get("errorMessage") if isinstance(result, dict) else None))
        raise LambdaFailedError(fn_name)
    return result



def _invoke_runtime(fn_name: str, payload: dict) -> dict:
    """Invoke a runtime Lambda; a crash comes back as a runtime error."""
    return invoke_runtime_lambda(_lambda_client, fn_name, payload)


@tracer.capture_method
def _write_async_pending(request_id: str, use_case_id: str, session_id: str | None,
                          started_at: str, user_id: str) -> None:
    """Write a RUNNING record so the polling endpoint responds immediately with 202.

    userId records who asked, so only they can poll for the answer.
    """
    import time
    table = get_dynamodb_resource().Table(os.environ["ASYNC_RESULTS_TABLE"])
    table.put_item(Item={
        "requestId":  request_id,
        "userId":     user_id,
        "useCaseId":  use_case_id,
        "sessionId":  session_id or "",
        "status":     "RUNNING",
        "startedAt":  started_at,
        "ttl":        int(time.time()) + 86400,
    })


@tracer.capture_method
def _start_sfn(state_machine_arn: str, input_data: dict) -> str:
    """Start a Step Functions execution (fire-and-forget). Returns the execution ARN.

    It's named after the request, so if boto3 repeats a start whose reply was
    lost, Step Functions doesn't run it twice.
    """
    sfn = get_sfn_client()
    try:
        response = sfn.start_execution(
            stateMachineArn=state_machine_arn,
            name=input_data["requestId"],
            input=json.dumps(input_data),
        )
    except ClientError as exc:
        # An earlier try started it, and it has already finished
        if exc.response["Error"]["Code"] != "ExecutionAlreadyExists":
            raise
        logger.info("execution_already_started")
        return ""
    return response["executionArn"]


# ── Idempotency (X-Idempotency-Key) ───────────────────────────────────────────
# How long a repeated key gets the first request's response
IDEMPOTENCY_SECONDS = 300
# How long a claim outlasts the router's time limit, in case the router crashes
_CLAIM_MARGIN_SECONDS = 10


def _header(event: dict, name: str) -> str:
    """A request header's value, or "". Header names can be in upper or lower case."""
    return next((value or "" for key, value in (event.get("headers") or {}).items()
                 if key.lower() == name.lower()), "")


class _Claim:
    """This request's claim on its idempotency key, so a duplicate can't run beside it."""

    def __init__(self, table, key: str, owner: str, fingerprint: str):
        self._table, self._key = table, key
        self._owner, self._fingerprint = owner, fingerprint
        self._held = False

    def hold(self) -> None:
        """Keep the key for the full time, whatever happens next.

        Call it before starting anything that mustn't happen twice, such as an
        agent run, so a retry can't repeat it even if this request then fails or
        crashes. Raises if the claim is no longer this request's.
        """
        self._table.update_item(
            Key={"requestId": self._key},
            UpdateExpression="SET #ttl = :ttl",
            ConditionExpression="claimedBy = :me",
            ExpressionAttributeNames={"#ttl": "ttl"},
            ExpressionAttributeValues={":me": self._owner, ":ttl": int(time.time()) + IDEMPOTENCY_SECONDS},
        )
        self._held = True

    def finish(self, response: dict) -> None:
        """Save the response for duplicates, or release the key so the request can be retried.

        A failure is only saved once the claim is held. Never raises: the work is
        done, so the caller still gets their response.
        """
        mine: dict = {"ConditionExpression": "claimedBy = :me",
                      "ExpressionAttributeValues": {":me": self._owner}}
        try:
            if self._held or response["statusCode"] < 300:
                self._table.put_item(Item={
                    "requestId":      self._key,
                    "status":         "IDEMPOTENT",
                    "claimedBy":      self._owner,
                    "fingerprint":    self._fingerprint,
                    "cachedResponse": json.dumps(response),
                    "ttl":            int(time.time()) + IDEMPOTENCY_SECONDS,
                }, **mine)
            else:
                self._table.delete_item(Key={"requestId": self._key}, **mine)
        except Exception:
            logger.exception("idempotency_finish_failed")


def _claim_key(key: str, user_id: str, request: list, request_id: str,
               context: LambdaContext) -> tuple[_Claim | None, dict | None]:
    """Claim an idempotency key for this request.

    Returns:
        The claim and None; or None and the response to give instead, when the
        key is already in use.
    """
    table = get_dynamodb_resource().Table(os.environ["ASYNC_RESULTS_TABLE"])
    store_key = "idem:" + hashlib.sha256(f"{user_id}:{key}".encode()).hexdigest()
    fingerprint = hashlib.sha256(json.dumps(request).encode()).hexdigest()
    now = int(time.time())
    try:
        # In one step, so only one of two requests sent together gets the key. It
        # checks the expiry itself: DynamoDB can take days to delete an expired record
        table.put_item(
            Item={
                "requestId":   store_key,
                "status":      "IN_PROGRESS",
                "claimedBy":   request_id,
                "fingerprint": fingerprint,
                "ttl": now + int(context.get_remaining_time_in_millis()) // 1000 + _CLAIM_MARGIN_SECONDS,
            },
            ConditionExpression="attribute_not_exists(requestId) OR #ttl <= :now",
            ExpressionAttributeNames={"#ttl": "ttl"},
            ExpressionAttributeValues={":now": now},
        )
        return _Claim(table, store_key, request_id, fingerprint), None
    except ClientError as exc:
        if exc.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise

    existing = table.get_item(Key={"requestId": store_key}, ConsistentRead=True).get("Item") or {}
    # A response saved before fingerprints were has none
    if existing.get("fingerprint", fingerprint) != fingerprint:
        metrics.add_metric("IdempotencyKeyReused", MetricUnit.Count, 1)
        return None, error("This X-Idempotency-Key was used for a different request. "
                           "Use a new key for each request", 400)
    if existing.get("status") == "IDEMPOTENT":
        metrics.add_metric("IdempotentRequestReturned", MetricUnit.Count, 1)
        logger.info("idempotent_request_returned")
        return None, json.loads(existing["cachedResponse"])
    metrics.add_metric("IdempotentRequestInProgress", MetricUnit.Count, 1)
    return None, error("This request is already being processed. "
                       "Try again shortly with the same X-Idempotency-Key", 409)


def _owned_connection(connection_id: str | None, user_id: str) -> str | None:
    """The connection ID if it's this user's open WebSocket connection, else None.

    Results are only pushed to a connection the requesting user opened, so a
    caller can't direct answers to someone else's connection. Without one the
    client still gets the result (sync) or polls GET /query/{requestId} (async).
    """
    if not connection_id:
        return None
    if not os.environ.get("WS_CALLBACK_URL"):
        return None   # the deployment has no WebSocket API
    item = (get_dynamodb_resource().Table(os.environ["WS_CONNECTIONS_TABLE"])
            .get_item(Key={"connectionId": connection_id}).get("Item"))
    if not item or item.get("userId") != user_id:
        logger.warning("ws_connection_not_owned", extra=dict(connection_id=connection_id))
        metrics.add_metric("WsConnectionRejected", MetricUnit.Count, 1)
        return None
    return connection_id


@tracer.capture_method
def _push_ws_result(connection_id: str, ws_callback_url: str, payload: dict) -> None:
    """Push a result payload to a WebSocket client via API Gateway Management API."""
    client = boto3.client("apigatewaymanagementapi", endpoint_url=ws_callback_url)
    try:
        client.post_to_connection(
            ConnectionId=connection_id,
            Data=json.dumps(payload).encode(),
        )
    except Exception as exc:
        if hasattr(exc, "response") and exc.response.get("Error", {}).get("Code") == "GoneException":
            logger.info("ws_connection_gone", extra=dict(connection_id=connection_id))
        else:
            logger.warning("ws_push_failed", extra=dict(error=str(exc)))


# Far above any real question, and far below what the models accept; a longer
# one is a mistake or an attempt to run up the token bill
MAX_QUERY_CHARS = 10_000


def _request_problem(body: dict) -> str | None:
    """Why a question's body can't be used, or None. A missing query is checked by the caller."""
    query = body.get("query")
    if query is not None and not isinstance(query, str):
        return "query must be a string"
    if isinstance(query, str) and len(query) > MAX_QUERY_CHARS:
        return f"query must be at most {MAX_QUERY_CHARS:,} characters"
    for name in ("useCaseId", "sessionId", "connectionId"):
        if body.get(name) is not None and not isinstance(body[name], str):
            return f"{name} must be a string"
    if body.get("sessionId") and not SESSION_ID_PATTERN.match(body["sessionId"]):
        return ("sessionId must be 1 to 64 letters, digits, hyphens and underscores, "
                "starting with a letter or digit")
    return None


@tracer.capture_method
def _session_problem(session_id: str, user_id: str, use_case_id: str, query: str) -> dict | None:
    """A refusal if the session is someone else's or another use case's, or None.

    A session nobody has used yet becomes the caller's, so a client may choose its own ID.
    """
    record = ConversationStore(session_id).claim(user_id, use_case_id, query)
    if record.get("userId") != user_id:
        # Not found, rather than forbidden, so an ID says nothing about someone else's sessions
        logger.warning("session_refused", extra=dict(session_id=session_id, reason="owner"))
        metrics.add_metric("SessionRefused", MetricUnit.Count, 1)
        return error("Conversation not found", 404)
    if record.get("useCaseId") != use_case_id:
        return error("This conversation is with another use case; start a new one", 400)
    return None


@tracer.capture_method
def _resolve_use_case(use_case_id: str) -> dict:
    table = get_dynamodb_resource().Table(os.environ["USE_CASE_REGISTRY_TABLE"])
    item  = table.get_item(Key={"useCaseId": use_case_id}).get("Item")
    if not item or not item.get("active", False):
        raise ValueError(f"Use case '{use_case_id}' not found or inactive")
    # The use case goes into JSON payloads for runtimes and workflows
    return from_dynamodb(item)


@tracer.capture_method
def _access_problem(use_case: dict, groups: frozenset[str], user_id: str) -> dict | None:
    """A 403 unless the caller may ask the use case and, for a pipeline, every one of its steps.

    A pipeline's steps are other use cases, so an open pipeline would otherwise
    reach a restricted step's documents. Checked on every question, so a step
    restricted after the pipeline was registered is covered too. A step that's
    no longer registered is left for the pipeline to report when it runs.
    """
    refused_id = None
    if not may_ask(use_case, groups):
        refused_id = use_case["useCaseId"]
    else:
        for step in use_case.get("pipeline") or []:
            try:
                step_use_case = _resolve_use_case(step.get("useCaseId", ""))
            except ValueError:
                continue
            if not may_ask(step_use_case, groups):
                refused_id = step_use_case["useCaseId"]
                break
    if refused_id is None:
        return None
    logger.warning("caller_refused", extra=dict(caller=user_id, needs="allowedGroups",
                                                use_case_id=use_case["useCaseId"],
                                                refused_by=refused_id))
    return error("You don't have access to this use case", 403)


def _on_for_both(name: str, use_case: dict, global_flags: dict) -> bool:
    """On only when it's on for the deployment and for the use case.

    The deployment's value (AppConfig, from env.<env>.json) is a master switch,
    so turning it off reaches every use case at once, such as during a judge
    outage; a use case can turn the feature off for itself, never back on.
    """
    return (global_flags.get(name, True) is not False
            and use_case.get(name, True) is not False)


def _effective_flags(use_case: dict, global_flags: dict) -> dict:
    judge = dict(zip(("judgeModel", "judgeFallbackModel"), judge_models(global_flags), strict=True))
    answer = answer_settings(use_case)
    return {
        "enableSemanticCache":      _on_for_both("enableSemanticCache", use_case, global_flags),
        "enableLlmJudge":           _on_for_both("enableLlmJudge", use_case, global_flags),
        "enableHitlEscalation":     _on_for_both("enableHitlEscalation", use_case, global_flags),
        # Each use case's own choice: the deployment has no streaming setting
        "enableStreaming":          use_case.get("enableStreaming") is True,
        "enableConversationMemory": use_case.get("enableConversationMemory",
                                    global_flags.get("enableConversationMemory", True)),
        "maxConversationTurns":     int(use_case.get("maxConversationTurns",
                                    os.environ.get("MAX_CONVERSATION_TURNS", "20"))),
        "activeModel":              (use_case.get("modelId") or
                                    global_flags.get("activeModel", os.environ["BEDROCK_MODEL_ID"])),
        # Per-use-case fallback: use-case value > AppConfig global > env var
        "fallbackModel":            (use_case.get("fallbackModelId") or
                                    global_flags.get("fallbackModel",
                                    os.environ.get("FALLBACK_MODEL_ID", ""))),
        # The judge checks their circuit when it runs
        "judgeModel":               judge["judgeModel"],
        "judgeFallbackModel":       judge["judgeFallbackModel"],
        "judgeConfidenceThreshold": int(use_case.get("judgeConfidenceThreshold") or
                                    os.environ.get("JUDGE_CONFIDENCE_THRESHOLD", "3")),
        # Per-use-case guardrail and output length (higher for summarisation, lower for Q&A)
        "guardrailId":              answer["guardrailId"],
        "maxTokens":                answer["maxTokens"],
        "ragTopK":                  answer["ragTopK"],
        # Per-use-case cache strictness — legal/contract should be ≥0.97
        "similarityThreshold":      float(use_case.get("similarityThreshold") or
                                    os.environ.get("SIMILARITY_THRESHOLD", "0.92")),
    }


@tracer.capture_lambda_handler
@logger.inject_lambda_context(log_event=False)
@metrics.log_metrics(capture_cold_start_metric=True)
def handler(event: dict, context: LambdaContext) -> dict:
    request_id = str(uuid.uuid4())
    started_at = datetime.now(UTC).isoformat()
    logger.append_keys(request_id=request_id)
    claim: _Claim | None = None

    try:
        user_id = caller_id(event)

        # userGroups: refuse callers outside it before a use case is even looked up
        refused = require_platform_user(event)
        if refused:
            return refused

        body, refused = json_body(event)
        if refused:
            return refused
        problem = _request_problem(body)
        if problem:
            return error(problem, 400)
        query = (body.get("query") or "").strip()

        use_case_id = (
            (event.get("queryStringParameters") or {}).get("useCaseId") or
            _header(event, "X-Use-Case-Id") or
            body.get("useCaseId") or ""
        )
        session_id    = body.get("sessionId")  # client-provided session for multi-turn
        if not query:
            return error("query is required", 400)
        # Every question goes to a registered use case, whose allowedGroups decide who may ask
        if not use_case_id:
            return error("useCaseId is required", 400)

        # Optional WebSocket connection for pushed results; only the caller's own
        connection_id = _owned_connection(body.get("connectionId"), user_id)

        logger.append_keys(use_case_id=use_case_id, user_id=user_id)

        # ── 0. Idempotency ───────────────────────────────────────────────────
        # A client retrying with the same X-Idempotency-Key gets the first
        # response. connectionId isn't compared: a retry may be on a new connection.
        idempotency_key = _header(event, "X-Idempotency-Key")
        if idempotency_key:
            claim, instead = _claim_key(idempotency_key, user_id, [use_case_id, query, session_id],
                                        request_id, context)
            if instead:
                return instead

        response = _answer(event, request_id, started_at, user_id, use_case_id, query,
                           session_id, connection_id, claim)

    except BudgetUncheckedError:
        # 503, not 429: the budget may not be used up. The enforcer logs and counts it
        response = error("Your question can't be answered because its token budget can't be checked. "
                         "Please try again shortly.", 503)
    except LambdaFailedError:
        # A check that can't run refuses the question rather than letting it through
        response = error("Your question can't be answered because one of the platform's checks couldn't run. "
                         "Please try again shortly.", 503)
    except Exception:
        logger.exception("router_unhandled_error")
        metrics.add_metric("UnhandledErrors", MetricUnit.Count, 1)
        response = internal_error(event, request_id=request_id)

    if claim:
        claim.finish(response)
    return response


def _answer(event: dict, request_id: str, started_at: str, user_id: str, use_case_id: str, query: str,
            session_id: str | None, connection_id: str | None, claim: _Claim | None) -> dict:
    """Check and answer a question, or start its agent run, and return the response.

    `claim` is the request's hold on its idempotency key, if it sent one.
    """
    # ── 1. Circuit Breaker ───────────────────────────────────────────────
    with tracer.provider.in_subsegment("circuit-breaker"):
        global_flags = _invoke(os.environ["CIRCUIT_BREAKER_FN"], {})

    if not global_flags.get("enableAI", True):
        metrics.add_metric("CircuitBreakerTriggered", MetricUnit.Count, 1)
        return error("AI service is temporarily unavailable.", 503)

    # ── 2. Cost Enforcement ──────────────────────────────────────────────
    # Set during an incident to answer questions whose budgets can't be
    # checked. Only true counts, so a mistyped value keeps them refused.
    allow_unchecked = global_flags.get("allowUncheckedBudgets") is True
    with tracer.provider.in_subsegment("cost-check"):
        # Budgets in the AppConfig flags win over the deploy-time env vars,
        # so they can be raised during an incident without a deploy
        allowed, reason = _cost_enforcer.check_budget(
            user_id,
            global_budget=global_flags.get("globalDailyTokenBudget"),
            per_user_budget=global_flags.get("perUserDailyTokenBudget"),
            allow_unchecked=allow_unchecked,
        )
    if not allowed:
        metrics.add_metric("BudgetBlocked", MetricUnit.Count, 1)
        return error(reason, 429)

    # ── 3. Resolve use case and check access ─────────────────────────────
    # Before pre-validation, the cache or any model call, so a caller who
    # may not ask the use case gets nothing from it, not even a cached answer
    try:
        use_case = _resolve_use_case(use_case_id)
    except ValueError as exc:
        return error(str(exc), 404)
    refused = _access_problem(use_case, caller_groups(event), user_id)
    if refused:
        return refused

    # ── 3.5. Pre-Validation ──────────────────────────────────────────────
    # Checked against circuit-breaker flags first (runtime toggle), then
    # the deploy-time env var. False = skip Rekognition + Comprehend gates.
    pre_validation_enabled = global_flags.get(
        "enablePreValidation",
        os.environ.get("ENABLE_PRE_VALIDATION", "true").lower() != "false",
    )
    if pre_validation_enabled:
        with tracer.provider.in_subsegment("pre-validation"):
            validation = _invoke(os.environ["PRE_VALIDATION_FN"],
                                 {"query": query, "userId": user_id,
                                  "requestId": request_id, "useCaseId": use_case_id})
        if not validation.get("valid", True):
            metrics.add_metric("PreValidationRejected", MetricUnit.Count, 1)
            return error(validation.get("message", "Request rejected."), 400)
    else:
        metrics.add_metric("PreValidationSkipped", MetricUnit.Count, 1)

    runtime = use_case.get("runtime", "simple-rag")
    flags   = _effective_flags(use_case, global_flags)

    # ── 4.5. Per-use-case token budget ──────────────────────────────────
    uc_budget = int(use_case.get("dailyTokenBudget") or 0)
    if uc_budget > 0:
        with tracer.provider.in_subsegment("use-case-budget-check"):
            uc_allowed, uc_reason = _cost_enforcer.check_use_case_budget(
                use_case_id, uc_budget, allow_unchecked=allow_unchecked
            )
        if not uc_allowed:
            metrics.add_metric("UseCaseBudgetBlocked", MetricUnit.Count, 1)
            return error(uc_reason, 429)

    # Annotate X-Ray segment with use-case context
    tracer.put_annotation(key="UseCaseId", value=use_case_id)
    tracer.put_annotation(key="Runtime",   value=runtime)
    tracer.put_metadata(key="flags",       value=flags)

    metrics.add_metric(f"RuntimeDispatched_{runtime.replace('-','_')}",
                       MetricUnit.Count, 1)
    metrics.add_dimension(name="UseCaseId", value=use_case_id)

    # ── 5. Conversation Memory ───────────────────────────────────────────
    conversation_history = []
    long_term_memories: list[str] = []
    conv_store = None
    memory_store = AgentCoreMemoryStore()

    # Each conversation is its own session: a new one unless the client continues
    # one, which must be the caller's own, with this use case
    if session_id:
        with tracer.provider.in_subsegment("check-session"):
            refused = _session_problem(session_id, user_id, use_case_id, query)
        if refused:
            return refused
    elif flags["enableConversationMemory"]:
        session_id = ConversationStore.new_session_id()
        ConversationStore(session_id).claim(user_id, use_case_id, query)

    # session_id is always set here: the client's, or a new one from just above
    if flags["enableConversationMemory"] and session_id:
        conv_store = ConversationStore(
            session_id=session_id,
            max_turns=flags["maxConversationTurns"],
        )
        with tracer.provider.in_subsegment("load-conversation"):
            conversation_history = conv_store.get_history()
        logger.info("conversation_loaded",
                    extra=dict(turns=len(conversation_history),
                               session_id=session_id))

        # AgentCore Memory: retrieve long-term extracted memories on first turn
        # of a new session (conversation_history empty = no prior DynamoDB turns).
        if not conversation_history and memory_store.is_enabled():
            with tracer.provider.in_subsegment("agentcore-memory-retrieve"):
                long_term_memories = memory_store.retrieve_memories(user_id, use_case_id, query)
            if long_term_memories:
                metrics.add_metric("AgentCoreMemoriesInjected", MetricUnit.Count,
                                   len(long_term_memories))
                logger.info("agentcore_memories_retrieved",
                            extra=dict(count=len(long_term_memories)))

    # ── 6. Semantic Cache lookup ─────────────────────────────────────────
    # Skip cache for multi-turn — context matters, cached answer may be wrong
    use_cache = flags["enableSemanticCache"] and not conversation_history
    if use_cache:
        with tracer.provider.in_subsegment("semantic-cache-lookup"):
            try:
                cache_result = _invoke(os.environ["SEMANTIC_CACHE_FN"],
                                       {"action": "lookup", "query": query,
                                        "namespace": use_case_id,
                                        "requestId": request_id, "useCaseId": use_case_id,
                                        "similarityThreshold": flags["similarityThreshold"]})
            except LambdaFailedError:
                cache_result = {}   # A miss: the question is answered as usual
        if cache_result.get("hit"):
            metrics.add_metric("CacheHitCount", MetricUnit.Count, 1)
            write_audit_record({
                "requestId": request_id, "userId": user_id,
                "useCaseId": use_case_id, "runtime": runtime,
                "sessionId": session_id,
                "query": query, "answer": cache_result["answer"],
                "sources": cache_result.get("sources", []),
                "cacheHit": True, "startedAt": started_at,
            })
            cached_payload = {
                "requestId": request_id, "useCaseId": use_case_id,
                "sessionId": session_id,
                "answer":    cache_result["answer"],
                "sources":   cache_result.get("sources", []),
                "cached":    True,
            }
            # Push it too, like an answer that wasn't cached, so a client
            # waiting on its WebSocket gets every answer the same way
            if connection_id and os.environ.get("WS_CALLBACK_URL"):
                _push_ws_result(connection_id, os.environ["WS_CALLBACK_URL"], cached_payload)
            # Keep it in the conversation, so a follow-up has the context
            save_turn(conv_store, memory_store, session_id, user_id, use_case_id,
                       query, cache_result["answer"], request_id)
            return success(cached_payload)
        metrics.add_metric("CacheMissCount", MetricUnit.Count, 1)

    # ── 7. Dispatch runtime ──────────────────────────────────────────────
    all_runtimes = set(RUNTIME_FN_MAP) | ASYNC_RUNTIMES
    if runtime not in all_runtimes:
        logger.error("unknown_runtime", extra=dict(runtime=runtime))
        return internal_error(event, request_id=request_id)

    # Whether the judge could send this answer for review. Streaming and the
    # escalation both use it, so a streamed answer is never escalated
    can_escalate = flags["enableLlmJudge"] and flags["enableHitlEscalation"]

    # An agent shapes its answer with the user's long-term memories
    personalised = bool(long_term_memories) and runtime in MEMORY_RUNTIMES
    if personalised and use_cache:
        metrics.add_metric("CacheSkippedPersonalised", MetricUnit.Count, 1)
        logger.info("cache_store_skipped_personalised", extra=dict(memories=len(long_term_memories)))

    # The model to call first and its fallback: the use case's own if
    # allowed, else the deployment's; then any operator override, switched
    # round while the model's circuit is open. A pipeline's steps each
    # choose their own in the pipeline executor, with the same flags.
    if runtime != "pipeline":
        flags["activeModel"], flags["fallbackModel"] = resolve_models(use_case, global_flags)

    runtime_request = {
        "requestId":              request_id,
        "query":                  query,
        "userId":                 user_id,
        # For the caller assertion signed for an agent's tools (ADR-025)
        "callerGroups":           sorted(caller_groups(event)),
        "useCaseId":              use_case_id,
        "runtime":                runtime,
        "useCaseConfig":          use_case,
        "activeModel":            flags["activeModel"],
        "fallbackModel":          flags["fallbackModel"],
        "guardrailId":            flags["guardrailId"],
        "ragTopK":                flags["ragTopK"],
        "maxTokens":              flags["maxTokens"],
        "conversationHistory":    conversation_history,
        "longTermMemories":       long_term_memories,
        # Streamed text can't be taken back, so an answer the judge could send
        # for review isn't streamed: it's sent whole once the judge passes it
        "enableStreaming":        flags["enableStreaming"] and not can_escalate,
        "sessionId":              session_id,
        "connectionId":           connection_id,
        # Post-processing controls (used by async-postprocessor)
        "judgeConfidenceThreshold": flags["judgeConfidenceThreshold"],
        "judgeModel":             flags["judgeModel"],
        "judgeFallbackModel":     flags["judgeFallbackModel"],
        "enableLlmJudge":         flags["enableLlmJudge"],
        "enableHitlEscalation":   flags["enableHitlEscalation"],
        "enableSemanticCache":    flags["enableSemanticCache"],
        "enableConversationMemory": flags["enableConversationMemory"],
        # Whether the post-processor may store the answer. Not an answer
        # shaped by the user's long-term memories: the cache is shared by
        # everyone who asks the use case, so it would hand one person's
        # circumstances to another. Only the MEMORY_RUNTIMES use the memories.
        "useCache":               use_cache and not personalised,
        "similarityThreshold":    flags["similarityThreshold"],
        "maxConversationTurns":   flags["maxConversationTurns"],
        "startedAt":              started_at,
    }
    if runtime == "pipeline":
        # Each step runs with its own settings, and these where it has none:
        # the deployment's default models, as configured in AppConfig
        runtime_request["deploymentDefaults"] = deployment_defaults(global_flags)
        runtime_request["modelFlags"] = {name: global_flags[name] for name in MODEL_FLAGS
                                         if name in global_flags}

    # ── 7a. Async path — agent runtimes ──────────────────────────────────
    # strands, pipeline and managed-agent can take longer than the 29-second
    # API GW integration timeout. Start the Agent Execution SFN and return 202.
    # The async-postprocessor SFN task handles judge/cache/audit/result.
    if runtime in ASYNC_RUNTIMES:
        agent_sfn_arn = os.environ.get("AGENT_EXECUTION_SFN_ARN", "")
        if not agent_sfn_arn:
            # Fallback: synchronous dispatch if SFN ARN not configured
            logger.warning("agent_sfn_arn_not_configured_falling_back_to_sync")
            if claim:
                claim.hold()
        else:
            # Write a pending record so the polling endpoint can respond immediately
            _write_async_pending(request_id, use_case_id, session_id, started_at, user_id)
            if claim:
                claim.hold()
            with tracer.provider.in_subsegment("start-agent-sfn"):
                _start_sfn(agent_sfn_arn, runtime_request)
            metrics.add_metric("AsyncAgentDispatched", MetricUnit.Count, 1)
            logger.info("async_agent_started",
                        extra=dict(runtime=runtime, sfn_arn=agent_sfn_arn))
            return success(
                {
                    "requestId":  request_id,
                    "useCaseId":  use_case_id,
                    "sessionId":  session_id,
                    "status":     "running",
                    "message":    "Your request is being processed. Poll GET /query/{requestId} for the result.",
                },
                status_code=202,
            )

    # ── 7b. Sync path — simple-rag (and agent fallback if SFN not configured;
    #        pipeline has no sync fallback and returns "No deployment configured")
    #        A strands use case without its own agent Lambda runs in the
    #        Strands container on AgentCore Runtime, as in agent-dispatcher.
    agentcore_arn = os.environ.get("RUNTIME_STRANDS_RUNTIME_ARN")
    if (runtime == "strands" and agentcore_arn
            and not use_case.get("strandsAgentFunctionName")):
        metrics.add_metric("AgentCoreRuntimeDispatched", MetricUnit.Count, 1)
        with tracer.provider.in_subsegment(f"agentcore-{runtime}"):
            runtime_result = invoke_agentcore_runtime(
                get_runtime_agentcore_client(), agentcore_arn, runtime_request,
                session_id or request_id, user_id=user_id,
            )
    else:
        fn_name = RUNTIME_FN_MAP.get(runtime, lambda: None)()
        if not fn_name:
            logger.error("runtime_not_deployed", extra=dict(runtime=runtime))
            return internal_error(event, request_id=request_id)
        with tracer.provider.in_subsegment(f"runtime-{runtime}"):
            runtime_result = _invoke_runtime(fn_name, runtime_request)

    if runtime_result.get("error"):
        # A failed run's tokens are paid for too, when it reports them
        _cost_enforcer.record_usage(user_id, tokens_used(runtime_result), use_case_id)
        metrics.add_metric("RuntimeErrors", MetricUnit.Count, 1)
        return internal_error(event, runtime_failure_message(runtime_result, request_id, runtime), request_id)

    answer  = runtime_result.get("answer", "")
    sources = runtime_result.get("sources", [])
    chunks  = runtime_result.get("chunks", [])
    # A guardrail block's answer is the blocked message: don't judge,
    # escalate, cache or remember it, or similar questions get the refusal
    guardrail_intervened = bool(runtime_result.get("guardrailIntervened"))
    if guardrail_intervened:
        logger.warning("guardrail_intervened", extra=dict(use_case_id=use_case_id))
        metrics.add_metric("GuardrailIntervened", MetricUnit.Count, 1)
        count_platform_wide("GuardrailIntervened")

    # ── 8. Record token usage ────────────────────────────────────────────
    # Before the judge, whose own tokens are recorded after it, so they
    # still count if the judge can't be called
    _cost_enforcer.record_usage(user_id, tokens_used(runtime_result), use_case_id)

    # The conversation turn is saved once the judge has decided whether the
    # answer goes to review (step 11, or step 13 when it doesn't)
    keep_turn = bool(answer) and not guardrail_intervened

    # ── 10. LLM-as-Judge ─────────────────────────────────────────────────
    # An answer the judge didn't score (judge off, or blocked by the
    # guardrail) has judged False and no score, never a made-up one
    judged          = False
    judge_score     = None
    judge_reasoning = "Judge disabled"
    # The judge says whether the answer gives what was asked; a "the
    # documents don't say" answer isn't cached, so a document uploaded
    # later is used straight away
    answers_question = True
    judge_result: dict = {}

    if guardrail_intervened:
        judge_reasoning = "Blocked by guardrail"
    elif flags["enableLlmJudge"]:
        with tracer.provider.in_subsegment("llm-judge"):
            try:
                judge_result = _invoke(os.environ["LLM_JUDGE_FN"], {
                    "requestId":          request_id,
                    "query":              query,
                    "answer":             answer,
                    "contextChunks":      chunks,
                    "useCaseId":          use_case_id,
                    "judgePromptId":      use_case.get("judgePromptId"),
                    "judgePromptVersion": use_case.get("judgePromptVersion", "1"),
                    "judgeGroundingMode": judge_grounding_mode(use_case),
                    "judgeModel":         flags["judgeModel"],
                    "judgeFallbackModel": flags["judgeFallbackModel"],
                    # Scope Knowledge Base grounding to the use case's documents
                    "knowledgeIndexName": knowledge_index(use_case, use_case_id),
                    "vectorStoreBackend": use_case.get("vectorStoreBackend"),
                })
            except LambdaFailedError:
                judge_result = {}   # No score counts as 0, so the answer goes to review
        _cost_enforcer.record_usage(user_id, tokens_used(judge_result), use_case_id)
        judged          = True
        judge_score     = judge_result.get("score", 0)
        judge_reasoning = judge_result.get("reasoning", "")
        answers_question = judge_result.get("answersQuestion") is not False
        metrics.add_metric("JudgeScore", MetricUnit.Count, judge_score)

    # Every request is audited, escalated or not; "answer" is the model's answer
    audit_record = {
        "requestId":  request_id, "userId": user_id,
        "useCaseId":  use_case_id, "runtime": runtime,
        "sessionId":  session_id,
        "query":      query, "answer": answer, "sources": sources,
        "judged":     judged, "judgeScore": judge_score, "cacheHit": False,
        "guardrailIntervened": guardrail_intervened,
        "modelId":    runtime_result.get("modelUsed", flags["activeModel"]),
        "inputTokens":  runtime_result.get("inputTokens", 0),
        "outputTokens": runtime_result.get("outputTokens", 0),
        "judgeInputTokens":  judge_result.get("inputTokens", 0),
        "judgeOutputTokens": judge_result.get("outputTokens", 0),
        "startedAt":  started_at,
    }

    # ── 11. Quality Exception → HITL SFN ─────────────────────────────────
    threshold = flags["judgeConfidenceThreshold"]
    if can_escalate and judged and judge_score < threshold:
        logger.warning("hitl_escalated",
                       extra=dict(judge_score=judge_score, use_case_id=use_case_id))
        metrics.add_metric("HitlEscalationCount", MetricUnit.Count, 1)
        if claim:
            claim.hold()
        hitl_sfn_arn = os.environ.get("HITL_SFN_ARN", "")
        if hitl_sfn_arn:
            with tracer.provider.in_subsegment("start-hitl-sfn"):
                _start_sfn(hitl_sfn_arn, {
                    "requestId":      request_id,
                    "sessionId":      session_id or "",
                    "userId":         user_id,
                    "useCaseId":      use_case_id,
                    "runtime":        runtime,
                    "query":          query,
                    "draftAnswer":    answer,
                    "judgeScore":     judge_score,
                    "judgeReasoning": judge_reasoning,
                    "sources":        sources,
                })
        else:
            # Fallback: direct Lambda call if SFN not yet deployed
            _invoke(os.environ["QUALITY_EXCEPTION_FN"], {
                "requestId": request_id, "sessionId": session_id or "", "userId": user_id,
                "useCaseId": use_case_id, "runtime": runtime,
                "query": query, "draftAnswer": answer,
                "judgeScore": judge_score, "judgeReasoning": judge_reasoning,
                "sources": sources,
            })
        write_audit_record({**audit_record, "escalated": True})
        if keep_turn:
            save_turn(conv_store, memory_store, session_id, user_id, use_case_id, query, answer,
                       request_id, in_review=True)
        escalated_payload = {
            "requestId": request_id, "useCaseId": use_case_id,
            "sessionId": session_id,
            "answer": ESCALATED_ANSWER,
            "escalated": True, "estimatedResponseTime": "15 minutes",
        }
        # Never the draft. The status is the one async results have
        if connection_id and os.environ.get("WS_CALLBACK_URL"):
            _push_ws_result(connection_id, os.environ["WS_CALLBACK_URL"],
                            {**escalated_payload, "status": "ESCALATED"})
        return success(escalated_payload)

    # ── 12. Cache write ───────────────────────────────────────────────────
    if not answers_question:
        metrics.add_metric("CacheSkippedNoAnswer", MetricUnit.Count, 1)
    if (use_cache and not guardrail_intervened and (not judged or judge_score >= threshold)
            and answers_question):
        try:
            _invoke(os.environ["SEMANTIC_CACHE_FN"], {
                "action": "store", "query": query, "answer": answer,
                "sources": sources, "judgeScore": judge_score,
                "namespace": use_case_id,
                "requestId": request_id, "useCaseId": use_case_id,
            })
        except LambdaFailedError:
            pass   # Logged by _invoke; the answer is still returned, just not cached

    if keep_turn:
        save_turn(conv_store, memory_store, session_id, user_id, use_case_id, query, answer, request_id)

    # ── 13. Audit log ─────────────────────────────────────────────────────
    if not guardrail_intervened:
        metrics.add_metric("SuccessfulInference", MetricUnit.Count, 1)
    write_audit_record({**audit_record, "escalated": False})

    sync_payload = {
        "requestId":  request_id,
        "useCaseId":  use_case_id,
        "sessionId":  session_id,
        "runtime":    runtime,
        "answer":     answer,
        "sources":    sources,
        "judged":     judged,
        "judgeScore": judge_score,
        "cached":     False,
        "guardrailIntervened": guardrail_intervened,
    }

    # WS push on sync path (simple-rag)
    if connection_id and os.environ.get("WS_CALLBACK_URL"):
        _push_ws_result(connection_id, os.environ["WS_CALLBACK_URL"], sync_payload)

    return success(sync_payload)
