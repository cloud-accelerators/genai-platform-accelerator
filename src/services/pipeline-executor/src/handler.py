"""
Pipeline Executor Lambda — runs a multi-agent pipeline.

Called by agent-dispatcher when runtime="pipeline". Executes a sequence of
use case steps where each step's answer becomes context for the next step.

Pipeline definition (from useCaseConfig["pipeline"]):
  [
    {"stepId": "research",  "useCaseId": "research-assistant", "description": "Find info"},
    {"stepId": "analyse",   "useCaseId": "it-helpdesk",    "description": "Analyse findings"},
    {"stepId": "summarise", "useCaseId": "hr-assistant",       "description": "Write summary"},
  ]

Each step runs on its use case's runtime: simple-rag and a strands use case with
its own agent Lambda (strandsAgentFunctionName) through their runtime Lambdas, and
any other strands use case in the shared Strands container on AgentCore Runtime,
as the agent dispatcher runs it when the use case is asked directly. A managed-agent
step runs through agent-dispatcher, which calls the deployment's AgentCore Harness.

Each step runs with its own settings, as if it were asked directly: its model,
fallback model, answer length, guardrail and passages retrieved come from its
registry record, or the deployment's defaults where it sets none. Only the
judge, human review, cache, conversation and budget settings are the
pipeline's, since they apply to the final answer.

All chunks from all steps are collected and returned, so the LLM-as-Judge
checks the final answer against everything the steps retrieved. It runs once,
in the async postprocessor, with the pipeline use case's settings.
"""

import os
import sys

sys.path.insert(0, "/opt/python")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../shared/src"))

from aws_lambda_powertools.metrics import MetricUnit
from aws_lambda_powertools.utilities.typing import LambdaContext
from utils import (
    DataTags,
    deployment_defaults,
    from_dynamodb,
    get_dynamodb_resource,
    get_runtime_agentcore_client,
    get_runtime_lambda_client,
    invoke_agentcore_runtime,
    invoke_runtime_lambda,
    logger,
    metrics,
    resolve_models,
    tracer,
    with_caller_assertion,
)

_lambda_client = get_runtime_lambda_client()

RUNTIME_FN_MAP = {
    "simple-rag": os.environ["SIMPLE_RAG_FN"],
    "strands":    os.environ["STRANDS_FN"],
    # managed-agent runs in agent-dispatcher, which holds its AgentCore Harness adapter
    "managed-agent": os.environ.get("AGENT_DISPATCHER_FN", ""),
}

# The shared Strands container, for strands steps without their own agent Lambda
AGENTCORE_RUNTIME_ARN = os.environ.get("RUNTIME_STRANDS_RUNTIME_ARN", "")


def _runs_in_container(use_case: dict) -> bool:
    return use_case.get("runtime") == "strands" and not use_case.get("strandsAgentFunctionName")


@tracer.capture_method
def _resolve_use_case(use_case_id: str) -> dict:
    """Resolve a use case from DynamoDB registry."""
    table = get_dynamodb_resource().Table(os.environ["USE_CASE_REGISTRY_TABLE"])
    item = table.get_item(Key={"useCaseId": use_case_id}).get("Item")
    if not item or not item.get("active", False):
        raise ValueError(f"Use case '{use_case_id}' not found or inactive")
    # The use case goes into JSON payloads for runtimes and workflows
    return from_dynamodb(item)


@tracer.capture_method
def _invoke_step_runtime(fn_name: str, payload: dict) -> dict:
    """Invoke a step's runtime Lambda; a crash comes back as a step error."""
    return invoke_runtime_lambda(_lambda_client, fn_name, payload)


def _steps_so_far(earlier: list | None, step_runtime: str, step_result: dict) -> list | None:
    """The tool calls of the finished steps and the one that failed; None if an agent step didn't say."""
    if step_runtime == "simple-rag":
        return earlier
    reported = step_result.get("steps")
    if earlier is None or not isinstance(reported, list):
        return None
    return [*earlier, *reported]


@tracer.capture_method
def _invoke_step_container(payload: dict, session_id: str) -> dict:
    """Run a step in the shared Strands container on AgentCore Runtime."""
    return invoke_agentcore_runtime(
        get_runtime_agentcore_client(), AGENTCORE_RUNTIME_ARN, payload, session_id,
        user_id=payload.get("userId"),
    )


def _step_settings(step_use_case: dict, defaults: dict, model_flags: dict) -> dict:
    """A step's model, fallback, answer length, guardrail and passages: its own, else the deployment's.

    So a step behaves the same in a pipeline as when it's asked directly, and its
    guardrail always applies. Its models are worked out as the router does for a
    use case asked directly (resolve_models): its own only if allowed, then any
    operator override, then the circuit.
    """
    model, fallback = resolve_models(step_use_case, {
        "activeModel": defaults["modelId"], "fallbackModel": defaults["fallbackModelId"], **model_flags})
    return {
        "activeModel":   model,
        "fallbackModel": fallback,
        "maxTokens":     int(step_use_case.get("maxTokens") or defaults["maxTokens"]),
        "guardrailId":   step_use_case.get("guardrailId") or defaults["guardrailId"],
        "ragTopK":       int(step_use_case.get("ragTopK") or defaults["ragTopK"]),
    }


def _build_step_context(step: dict, step_context: list, tags: DataTags) -> str:
    """The previous steps' answers and this step's task, for the next step.

    An earlier step may have repeated text from a document or a tool that was
    written to steer a model, so each answer goes in `tags`. Their rule goes to
    the runtime separately, as stepContextRule, for its system prompt: a use
    case's own agent Lambda gets this text in its question, where the guardrail
    would block the rule.
    """
    if not step_context:
        return ""
    context_block = "\n".join(
        f"[{ctx['stepId']}: {ctx['description']}]\n{tags.wrap('step-answer', ctx['answer'])}" for ctx in step_context
    )
    return (
        f"--- Context from previous steps ---\n"
        f"{context_block}\n"
        f"---\n\n"
        f"Your task for this step: {step['description']}"
    )


def _build_step_query(original_query: str, step: dict, step_context: list, tags: DataTags) -> str:
    """The question with the step context appended, for a use case's own agent Lambda."""
    context = _build_step_context(step, step_context, tags)
    return f"{original_query}\n\n{context}" if context else original_query


@tracer.capture_lambda_handler
@logger.inject_lambda_context(log_event=False)
@metrics.log_metrics(capture_cold_start_metric=True)
def handler(event: dict, context: LambdaContext) -> dict:
    request_id  = event.get("requestId", "")
    query       = event.get("query", "")
    _user_id    = event.get("userId", "anonymous")
    use_case_id = event.get("useCaseId", "")
    session_id  = event.get("sessionId")

    logger.append_keys(request_id=request_id, use_case_id=use_case_id)

    pipeline_steps = event.get("useCaseConfig", {}).get("pipeline", [])
    # The router sends the deployment's current defaults; without them (a request
    # started before it did), the deploy-time values
    defaults = event.get("deploymentDefaults") or deployment_defaults({})
    # The AppConfig flags the router read: allowed models and overrides
    model_flags = event.get("modelFlags") or {}
    if not pipeline_steps:
        return {
            "error": "pipeline-executor: no pipeline steps defined in useCaseConfig",
            "answer": "", "sources": [], "chunks": [],
        }

    # Validate: no nested pipelines allowed
    for step in pipeline_steps:
        step_use_case_id = step.get("useCaseId", "")
        try:
            step_use_case = _resolve_use_case(step_use_case_id)
        except ValueError as exc:
            return {
                "error": f"pipeline-executor: {exc}",
                "answer": "", "sources": [], "chunks": [],
            }
        if step_use_case.get("runtime") == "pipeline":
            return {
                "error": (f"pipeline-executor: nested pipeline not allowed "
                          f"(step '{step.get('stepId')}' references pipeline runtime)"),
                "answer": "", "sources": [], "chunks": [],
            }
        if _runs_in_container(step_use_case) and not AGENTCORE_RUNTIME_ARN:
            return {
                "error": (f"pipeline-executor: step '{step.get('stepId')}' runs in the Strands "
                          "container, but no AgentCore Runtime is configured"),
                "answer": "", "sources": [], "chunks": [],
            }

    # Execute pipeline steps sequentially
    step_context: list[dict] = []
    all_chunks: list = []
    all_sources: list = []
    final_answer = ""
    total_input_tokens = 0
    total_output_tokens = 0
    # Every step's tool calls; None once an agent step doesn't say what it did
    all_tool_steps: list | None = []

    for step in pipeline_steps:
        step_id      = step.get("stepId", "")
        step_uc_id   = step.get("useCaseId", "")
        step_desc    = step.get("description", "")

        logger.info("pipeline_step_start", extra=dict(step_id=step_id, step_use_case_id=step_uc_id))

        try:
            step_use_case = _resolve_use_case(step_uc_id)
        except ValueError as exc:
            return {
                "error": f"pipeline-executor: step '{step_id}' failed: {exc}",
                "answer": "", "sources": [], "chunks": [], "steps": all_tool_steps,
            }

        step_runtime = step_use_case.get("runtime", "simple-rag")
        fn_name = RUNTIME_FN_MAP.get(step_runtime)
        if not fn_name:
            return {
                "error": (f"pipeline-executor: step '{step_id}' has unsupported "
                          f"runtime '{step_runtime}'"),
                "answer": "", "sources": [], "chunks": [], "steps": all_tool_steps,
            }

        # The platform's runtimes take the step context separately and send it as
        # context rather than as the user's question. Otherwise the guardrail
        # checks the platform's own instructions as user input, and its
        # prompt-attack filter blocks them. A use case's own agent Lambda gets
        # it inside the question.
        tags = DataTags()
        if step_runtime != "strands" or _runs_in_container(step_use_case):
            step_query, step_ctx = query, _build_step_context(step, step_context, tags)
        else:
            step_query, step_ctx = _build_step_query(query, step, step_context, tags), ""

        step_payload = {
            **event,
            **_step_settings(step_use_case, defaults, model_flags),
            "query":         step_query,
            "stepContext":   step_ctx,
            # For the runtime's system prompt; the first step has no earlier answers
            "stepContextRule": tags.answer_rule if step_context else "",
            "useCaseId":     step_uc_id,
            "useCaseConfig": step_use_case,
            "runtime":       step_runtime,
            "sessionId":     session_id,
        }
        # A strands step's tools get a caller assertion for the step's own use
        # case; a managed-agent step gets one from agent-dispatcher (ADR-025)
        if step_runtime == "strands":
            step_payload = with_caller_assertion(step_payload, context.get_remaining_time_in_millis() // 1000)

        with tracer.provider.in_subsegment(f"pipeline-step-{step_id}"):
            if _runs_in_container(step_use_case):
                step_result = _invoke_step_container(step_payload, session_id or request_id)
            else:
                step_result = _invoke_step_runtime(fn_name, step_payload)

        if step_result.get("error"):
            logger.warning("pipeline_step_error",
                           extra=dict(step_id=step_id, error=step_result["error"]))
            return {
                # The earlier steps' tool calls and this one's, so the user is warned
                # if one of them may have made a change; None if a step didn't say
                "steps": _steps_so_far(all_tool_steps, step_runtime, step_result),
                "error": f"pipeline-executor: step '{step_id}' returned error: {step_result['error']}",
                # Such as a warning that the step may already have made a change
                **({"userError": step_result["userError"]} if step_result.get("userError") else {}),
                "answer": "", "sources": [], "chunks": [],
                # What the finished steps used, and what this one reports, still counts
                "inputTokens":  total_input_tokens + int(step_result.get("inputTokens") or 0),
                "outputTokens": total_output_tokens + int(step_result.get("outputTokens") or 0),
            }

        step_answer = step_result.get("answer", "")

        # A guardrail block ends the pipeline: its answer is the blocked message,
        # which the postprocessor must not judge, escalate, cache or remember
        if step_result.get("guardrailIntervened"):
            logger.warning("pipeline_step_guardrail_intervened", extra=dict(step_id=step_id))
            return {
                "answer":              step_answer,
                "sources":             [],
                "chunks":              [],
                "inputTokens":         total_input_tokens + step_result.get("inputTokens", 0),
                "outputTokens":        total_output_tokens + step_result.get("outputTokens", 0),
                "guardrailIntervened": True,
            }
        # simple-rag uses no tools; an agent step reports its own in "steps"
        if step_runtime != "simple-rag":
            reported = step_result.get("steps")
            if all_tool_steps is not None and isinstance(reported, list):
                all_tool_steps.extend(reported)
            else:
                all_tool_steps = None
        all_chunks.extend(step_result.get("chunks", []))
        all_sources.extend(step_result.get("sources", []))
        total_input_tokens  += step_result.get("inputTokens", 0)
        total_output_tokens += step_result.get("outputTokens", 0)
        final_answer = step_answer  # last step's answer is the pipeline answer

        step_context.append({
            "stepId":      step_id,
            "description": step_desc,
            "answer":      step_answer,
        })

        metrics.add_metric("PipelineStepCompleted", MetricUnit.Count, 1)
        logger.info("pipeline_step_complete",
                    extra=dict(step_id=step_id, answer_len=len(step_answer)))

    metrics.add_metric("PipelineExecutorCompleted", MetricUnit.Count, 1)
    logger.info("pipeline_complete", extra=dict(steps=len(pipeline_steps)))

    return {
        "answer":        final_answer,
        "sources":       all_sources,
        "chunks":        all_chunks,
        "steps":         all_tool_steps,
        "inputTokens":   total_input_tokens,
        "outputTokens":  total_output_tokens,
    }
