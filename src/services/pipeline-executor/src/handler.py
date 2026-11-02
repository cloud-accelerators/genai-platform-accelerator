"""
Pipeline Executor Lambda — runs a multi-agent pipeline.

Called by agent-dispatcher when runtime="pipeline". Executes a sequence of
use case steps where each step's answer becomes context for the next step.

Pipeline definition (from useCaseConfig["pipeline"]):
  [
    {"stepId": "research",  "useCaseId": "research-assistant", "description": "Find info"},
    {"stepId": "analyse",   "useCaseId": "it-service-desk",    "description": "Analyse findings"},
    {"stepId": "summarise", "useCaseId": "hr-assistant",       "description": "Write summary"},
  ]

All chunks from all steps are collected and returned so the LLM-as-Judge can
verify grounding across the full pipeline.
"""

import json
import os
import sys

sys.path.insert(0, "/opt/python")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../shared/src"))

from aws_lambda_powertools.metrics import MetricUnit
from aws_lambda_powertools.utilities.typing import LambdaContext
from utils import from_dynamodb, get_dynamodb_resource, get_lambda_client, logger, metrics, tracer

_lambda_client = get_lambda_client()

RUNTIME_FN_MAP = {
    "simple-rag":    os.environ.get("SIMPLE_RAG_FN",    "accelerator-runtime-simple-rag"),
    "bedrock-agent": os.environ.get("BEDROCK_AGENT_FN", "accelerator-runtime-bedrock-agent"),
    "strands":       os.environ.get("STRANDS_FN",       "accelerator-runtime-strands"),
}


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
    """Invoke a runtime Lambda and return parsed response."""
    resp = _lambda_client.invoke(
        FunctionName=fn_name,
        InvocationType="RequestResponse",
        Payload=json.dumps(payload).encode(),
    )
    return json.loads(resp["Payload"].read())


def _build_step_query(original_query: str, step: dict, step_context: list) -> str:
    """Build the query for this step, optionally incorporating prior step results."""
    if not step_context:
        return original_query

    context_lines = []
    for ctx in step_context:
        context_lines.append(f"[{ctx['stepId']}: {ctx['description']}]\n{ctx['answer']}")
    context_block = "\n".join(context_lines)

    return (
        f"{original_query}\n\n"
        f"--- Context from previous steps ---\n"
        f"{context_block}\n"
        f"---\n\n"
        f"Your task for this step: {step['description']}"
    )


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

    # Execute pipeline steps sequentially
    step_context: list[dict] = []
    all_chunks: list = []
    all_sources: list = []
    final_answer = ""
    total_input_tokens = 0
    total_output_tokens = 0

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
                "answer": "", "sources": [], "chunks": [],
            }

        step_runtime = step_use_case.get("runtime", "simple-rag")
        fn_name = RUNTIME_FN_MAP.get(step_runtime)
        if not fn_name:
            return {
                "error": (f"pipeline-executor: step '{step_id}' has unsupported "
                          f"runtime '{step_runtime}'"),
                "answer": "", "sources": [], "chunks": [],
            }

        step_query = _build_step_query(query, step, step_context)

        step_payload = {
            **event,
            "query":         step_query,
            "useCaseId":     step_uc_id,
            "useCaseConfig": step_use_case,
            "runtime":       step_runtime,
            "sessionId":     session_id,
        }

        with tracer.provider.in_subsegment(f"pipeline-step-{step_id}"):
            step_result = _invoke_step_runtime(fn_name, step_payload)

        if step_result.get("error"):
            logger.warning("pipeline_step_error",
                           extra=dict(step_id=step_id, error=step_result["error"]))
            return {
                "error": f"pipeline-executor: step '{step_id}' returned error: {step_result['error']}",
                "answer": "", "sources": [], "chunks": [],
            }

        step_answer = step_result.get("answer", "")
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
        "inputTokens":   total_input_tokens,
        "outputTokens":  total_output_tokens,
    }
