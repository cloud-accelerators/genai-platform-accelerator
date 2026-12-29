"""
Async Postprocessor Lambda — Step Functions task.

Called by the Agent Execution SFN PostProcess state after the agent runtime
has returned a result. Handles all steps that were previously in the router's
synchronous post-processing path (steps 8–13):

  1. Record token usage
  2. Save conversation turn
  3. LLM-as-Judge validation
  4. HITL escalation (start HITL SFN if judge score < threshold)
  5. Semantic cache write (on pass, and only if no tool other than document search ran)
  6. Audit log
  7. Write final result to accelerator-async-results DynamoDB table

The SFN input carries the full runtime_request payload plus $.runtimeResult
appended by the DispatchAgent state.
"""

import json
import os
import sys
import time
from datetime import UTC, datetime

import boto3

sys.path.insert(0, "/opt/python")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../../shared/src"))

from aws_lambda_powertools.metrics import MetricUnit
from aws_lambda_powertools.utilities.typing import LambdaContext
from utils import (
    ESCALATED_ANSWER,
    AgentCoreMemoryStore,
    ConversationStore,
    CostEnforcer,
    count_platform_wide,
    get_dynamodb_resource,
    get_lambda_client,
    get_sfn_client,
    judge_grounding_mode,
    knowledge_index,
    logger,
    metrics,
    runtime_failure_message,
    save_turn,
    tokens_used,
    tracer,
    used_tools_beyond_search,
    write_audit_record,
)

_lambda_client = get_lambda_client()
_cost_enforcer = CostEnforcer()


class AgentRunCrashedError(Exception):
    """The Strands container's agent run failed unexpectedly."""


def _invoke(fn_name: str, payload: dict) -> dict:
    resp = _lambda_client.invoke(
        FunctionName=fn_name,
        InvocationType="RequestResponse",
        Payload=json.dumps(payload).encode(),
    )
    return json.loads(resp["Payload"].read())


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


@tracer.capture_method
def _write_result(request_id: str, status: str, user_id: str, **fields) -> None:
    """Replace the request's result; userId keeps it readable only by who asked."""
    table = get_dynamodb_resource().Table(os.environ["ASYNC_RESULTS_TABLE"])
    item = {
        "requestId":   request_id,
        "userId":      user_id,
        "status":      status,
        "completedAt": datetime.now(UTC).isoformat(),
        "ttl":         int(time.time()) + 86400,
        **fields,
    }
    table.put_item(Item=item)


@tracer.capture_lambda_handler
@logger.inject_lambda_context(log_event=False)
@metrics.log_metrics(capture_cold_start_metric=True)
def handler(event: dict, context: LambdaContext) -> dict:
    request_id  = event["requestId"]
    query       = event["query"]
    user_id     = event["userId"]
    use_case_id = event["useCaseId"]
    runtime     = event.get("runtime", "")
    session_id     = event.get("sessionId")
    connection_id  = event.get("connectionId")
    ws_callback_url = os.environ.get("WS_CALLBACK_URL", "")
    use_case    = event.get("useCaseConfig", {})
    started_at  = event.get("startedAt", "")

    flags = {
        "activeModel":              event.get("activeModel", ""),
        "judgeConfidenceThreshold": int(event.get("judgeConfidenceThreshold", 3)),
        "enableLlmJudge":           event.get("enableLlmJudge", True),
        "enableHitlEscalation":     event.get("enableHitlEscalation", True),
        "enableSemanticCache":      event.get("enableSemanticCache", True),
        "enableConversationMemory": event.get("enableConversationMemory", True),
        "similarityThreshold":      float(event.get("similarityThreshold", 0.92)),
        "useCache":                 event.get("useCache", False),
    }

    runtime_result = event.get("runtimeResult", {})
    answer  = runtime_result.get("answer", "")
    sources = runtime_result.get("sources", [])
    chunks  = runtime_result.get("chunks", [])

    logger.append_keys(request_id=request_id, use_case_id=use_case_id, user_id=user_id, runtime=runtime)
    # Per-use-case metrics, like the router's. quality-exception publishes the
    # platform-wide HitlEscalationCount, so this copy mustn't share its series.
    metrics.add_dimension(name="UseCaseId", value=use_case_id)

    # ── 1. Record token usage ────────────────────────────────────────────────
    # First, so a failed run's reported tokens count too
    _cost_enforcer.record_usage(user_id, tokens_used(runtime_result), use_case_id)

    # Raised once its tokens are recorded, so the execution fails and its alarm
    # fires. The state machine then tells the user, and never repeats this task.
    if runtime_result.get("crashed"):
        logger.error("agent_run_crashed", extra=dict(runtime_error=runtime_result.get("error")))
        raise AgentRunCrashedError("The agent run failed unexpectedly")

    if runtime_result.get("error"):
        shown = runtime_failure_message(runtime_result, request_id, runtime)
        _write_result(request_id, "FAILED", user_id,
                      error=shown,
                      useCaseId=use_case_id, sessionId=session_id or "")
        count_platform_wide("AsyncAgentFailed")
        if connection_id and ws_callback_url:
            _push_ws_result(connection_id, ws_callback_url,
                            {"requestId": request_id, "status": "FAILED",
                             "error": shown})
        return {"requestId": request_id, "status": "FAILED"}

    # A guardrail block's answer is the blocked message: as on the sync path,
    # don't judge, escalate, cache or remember it
    guardrail_intervened = bool(runtime_result.get("guardrailIntervened"))
    if guardrail_intervened:
        logger.warning("guardrail_intervened", extra=dict(use_case_id=use_case_id))
        metrics.add_metric("GuardrailIntervened", MetricUnit.Count, 1)
        count_platform_wide("GuardrailIntervened")

    # ── 2. Conversation turn ─────────────────────────────────────────────────
    # Saved once the judge has decided whether the answer goes to review
    conv_store = None
    if flags["enableConversationMemory"] and session_id and answer and not guardrail_intervened:
        conv_store = ConversationStore(
            session_id=session_id,
            # The use case's value, or the deployment's for a run started before the router sent it
            max_turns=int(event.get("maxConversationTurns") or os.environ.get("MAX_CONVERSATION_TURNS", "20")),
        )
    memory_store = AgentCoreMemoryStore() if conv_store else None

    # ── 3. LLM-as-Judge ─────────────────────────────────────────────────────
    # An answer the judge didn't score (judge off, or blocked by the guardrail)
    # has judged False and no score, never a made-up one
    judged = False
    judge_score: int | None = None
    judge_reasoning = "Judge disabled"
    # A "the documents don't say" answer isn't cached (see the router)
    answers_question = True
    judge_result: dict = {}

    if flags["enableLlmJudge"] and not guardrail_intervened:
        with tracer.provider.in_subsegment("llm-judge"):
            judge_result = _invoke(os.environ["LLM_JUDGE_FN"], {
                "requestId":          request_id,
                "query":              query,
                "answer":             answer,
                "contextChunks":      chunks,
                "useCaseId":          use_case_id,
                "judgePromptId":      use_case.get("judgePromptId"),
                "judgePromptVersion": use_case.get("judgePromptVersion", "1"),
                "judgeGroundingMode": judge_grounding_mode(use_case),
                # The deployment's judge models, from AppConfig via the router
                "judgeModel":         event.get("judgeModel"),
                "judgeFallbackModel": event.get("judgeFallbackModel"),
                # Scope Knowledge Base grounding to the use case's documents
                "knowledgeIndexName": knowledge_index(use_case, use_case_id),
                "vectorStoreBackend": use_case.get("vectorStoreBackend"),
            })
        _cost_enforcer.record_usage(user_id, tokens_used(judge_result), use_case_id)
        judged          = True
        judge_score     = judge_result.get("score", 0)
        judge_reasoning = judge_result.get("reasoning", "")
        answers_question = judge_result.get("answersQuestion") is not False
        metrics.add_metric("JudgeScore", MetricUnit.Count, judge_score)

    # Every request is audited, escalated or not; "answer" is the agent's answer
    audit_record = {
        "requestId":  request_id, "userId": user_id,
        "useCaseId":  use_case_id, "runtime": runtime,
        "sessionId":  session_id,
        "query":      query, "answer": answer, "sources": sources,
        "judged":     judged, "judgeScore": judge_score, "cacheHit": False,
        "guardrailIntervened": guardrail_intervened,
        "modelId":    flags["activeModel"],
        "inputTokens":  runtime_result.get("inputTokens", 0),
        "outputTokens": runtime_result.get("outputTokens", 0),
        "judgeInputTokens":  judge_result.get("inputTokens", 0),
        "judgeOutputTokens": judge_result.get("outputTokens", 0),
        "startedAt":  started_at,
    }

    # ── 4. HITL escalation ───────────────────────────────────────────────────
    threshold = flags["judgeConfidenceThreshold"]
    if flags["enableHitlEscalation"] and judged and judge_score < threshold:
        logger.warning("async_hitl_escalated",
                       extra=dict(judge_score=judge_score, use_case_id=use_case_id))
        metrics.add_metric("HitlEscalationCount", MetricUnit.Count, 1)

        hitl_sfn_arn = os.environ.get("HITL_SFN_ARN", "")
        if hitl_sfn_arn:
            sfn = get_sfn_client()
            sfn.start_execution(
                stateMachineArn=hitl_sfn_arn,
                input=json.dumps({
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
                }),
            )

        write_audit_record({**audit_record, "escalated": True})
        save_turn(conv_store, memory_store, session_id, user_id, use_case_id, query, answer,
                  request_id, in_review=True)
        _write_result(request_id, "ESCALATED", user_id,
                      useCaseId=use_case_id, sessionId=session_id or "",
                      answer=ESCALATED_ANSWER,
                      escalated=True)
        if connection_id and ws_callback_url:
            _push_ws_result(connection_id, ws_callback_url, {
                "requestId": request_id, "status": "ESCALATED",
                "answer": ESCALATED_ANSWER, "escalated": True,
            })
        return {"requestId": request_id, "status": "ESCALATED"}

    # ── 5. Cache write ───────────────────────────────────────────────────────
    if not answers_question:
        metrics.add_metric("CacheSkippedNoAnswer", MetricUnit.Count, 1)
    # A tool other than document search may have acted for this user or read
    # live data, so its answer mustn't be given to the next person who asks
    used_tools = used_tools_beyond_search(runtime_result.get("steps"))
    if used_tools and flags["useCache"]:
        metrics.add_metric("CacheSkippedToolUsed", MetricUnit.Count, 1)
        logger.info("cache_store_skipped_tool_used",
                    extra=dict(tools=sorted({str(s.get("tool", "")) for s in runtime_result.get("steps") or []
                                             if isinstance(s, dict)})))
    if (flags["useCache"] and not guardrail_intervened and (not judged or judge_score >= threshold)
            and answers_question and not used_tools):
        _invoke(os.environ["SEMANTIC_CACHE_FN"], {
            "action": "store", "query": query, "answer": answer,
            "sources": sources, "judgeScore": judge_score,
            "namespace": use_case_id,
            "requestId": request_id, "useCaseId": use_case_id,
        })

    save_turn(conv_store, memory_store, session_id, user_id, use_case_id, query, answer, request_id)

    # ── 6. Audit log ─────────────────────────────────────────────────────────
    metrics.add_metric("SuccessfulInference", MetricUnit.Count, 1)
    write_audit_record({**audit_record, "escalated": False})

    # ── 7. Write result for polling ──────────────────────────────────────────
    completed_payload = {
        "requestId": request_id, "status": "COMPLETED",
        "useCaseId": use_case_id, "sessionId": session_id or "",
        "answer": answer, "sources": sources, "judged": judged, "judgeScore": judge_score,
        "guardrailIntervened": guardrail_intervened,
    }
    _write_result(
        request_id, "COMPLETED", user_id,
        useCaseId=use_case_id, sessionId=session_id or "",
        answer=answer, sources=sources, judged=judged, judgeScore=judge_score,
        guardrailIntervened=guardrail_intervened,
    )

    # ── 8. WebSocket push ────────────────────────────────────────────────────
    if connection_id and ws_callback_url:
        _push_ws_result(connection_id, ws_callback_url, completed_payload)

    metrics.add_metric("AsyncAgentCompleted", MetricUnit.Count, 1)
    logger.info("async_result_completed", extra=dict(judged=judged, judge_score=judge_score))
    return {"requestId": request_id, "status": "COMPLETED"}
