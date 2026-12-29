"""
Strands Runtime Adapter — delegates a use case to its Strands agent Lambda.

Delegates to a Strands agent Lambda — a separate function that owns
the full Strands agent loop (tool selection, iteration, reasoning).

Why separate Lambdas per Strands agent?
  Strands agents are use-case-specific: a research agent needs web
  search + document tools; a data agent needs SQL + charting tools.
  Each gets its own Lambda with its own tool set and system prompt.
  The adapter here is just the bridge between the router and those
  specialised functions.

The Strands agent function name is stored in the registry:
  useCaseConfig.strandsAgentFunctionName

Best for: complex multi-step reasoning, tool-heavy workflows, tasks
that require iteration (search → read → synthesise → verify), and
any scenario where the agent needs to decide its own next action.

What a Strands agent Lambda should return:
  {
    "answer":       str,
    "sources":      [str],
    "chunks":       [{"text": str, "source": str}],  # for judge
    "steps":        [{"tool": str, "input": str, "output": str}],
    "inputTokens":  int,
    "outputTokens": int,
    "error":        str | None
  }
"""

import os
import sys

sys.path.insert(0, "/opt/python")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../../shared/src"))

from aws_lambda_powertools.metrics import MetricUnit
from aws_lambda_powertools.utilities.typing import LambdaContext
from utils import get_runtime_lambda_client, invoke_runtime_lambda, logger, metrics, resolve_prompt, tracer

# Never retried by boto3 once the agent has started: a second run could repeat what its tools did
_lambda_client = get_runtime_lambda_client()


@tracer.capture_lambda_handler
@logger.inject_lambda_context(log_event=False)
@metrics.log_metrics(capture_cold_start_metric=True)
def handler(event: dict, context: LambdaContext) -> dict:
    request_id   = event.get("requestId", "")
    query        = event.get("query", "")
    user_id      = event.get("userId", "anonymous")
    use_case_id  = event.get("useCaseId", "")
    use_case_cfg = event.get("useCaseConfig", {})

    strands_fn = use_case_cfg.get("strandsAgentFunctionName")
    logger.append_keys(request_id=request_id, runtime="strands",
                       strands_fn=strands_fn)

    if not strands_fn:
        return {"error": "strandsAgentFunctionName is required for strands runtime",
                "answer": "", "sources": [], "chunks": []}

    # Resolve Bedrock Prompt Management template if promptId is configured.
    # Falls back to None so the Strands Lambda can use its own default prompt.
    prompt_id      = use_case_cfg.get("promptId")
    prompt_version = use_case_cfg.get("promptVersion", "1")
    resolved_prompt = None
    if prompt_id:
        resolved_prompt = resolve_prompt(
            prompt_id, prompt_version,
            variables={"useCaseId": use_case_id, "userName": user_id},
        )
        if resolved_prompt:
            logger.info("strands_prompt_resolved",
                        extra=dict(prompt_id=prompt_id, version=prompt_version))
        else:
            logger.warning("strands_prompt_resolve_failed",
                           extra=dict(prompt_id=prompt_id))

    # Forward the full request context to the Strands agent function.
    # The Strands agent owns its own tool loop, system prompt, and iteration logic.
    strands_payload = {
        "requestId":   request_id,
        "query":       query,
        "userId":      user_id,
        "useCaseId":   use_case_id,
        "useCaseConfig": use_case_cfg,
        "activeModel":         event.get("activeModel", os.environ.get("BEDROCK_MODEL_ID", "")),
        "maxTokens":           event.get("maxTokens", 2048),
        "resolvedSystemPrompt": resolved_prompt,
        # In a pipeline, the rule for the tags around the earlier steps' answers in
        # the question; the agent adds it to its system prompt
        "stepContextRule":     event.get("stepContextRule") or "",
        # The session's earlier turns, so the agent can follow up; history_messages()
        # in the shared utils makes them an Agent's starting messages
        "conversationHistory": event.get("conversationHistory", []),
        "context": {
            "guardrailId": event.get("guardrailId", ""),
        },
        # Who the caller is, signed for the agent's Gateway tools (ADR-025): an
        # agent Lambda that calls the Gateway sends it as a baggage entry
        "callerAssertion": event.get("callerAssertion"),
    }

    try:
        with tracer.provider.in_subsegment("strands-agent-invoke"):
            result = invoke_runtime_lambda(_lambda_client, strands_fn, strands_payload)

        if result.get("error"):
            err_msg = result["error"]
            logger.error("strands_agent_error", extra=dict(error=err_msg))
            metrics.add_metric("StrandsAgentErrors", MetricUnit.Count, 1)
            # Any tokens the failed run reports still count towards the budgets
            return {"error": err_msg, "answer": "", "sources": [], "chunks": [],
                    "inputTokens":  int(result.get("inputTokens") or 0),
                    "outputTokens": int(result.get("outputTokens") or 0)}

        logger.info("strands_agent_complete",
                    extra=dict(
                        steps=len(result.get("steps", [])),
                        sources=len(result.get("sources", [])),
                        input_tokens=result.get("inputTokens", 0),
                        output_tokens=result.get("outputTokens", 0),
                    ))
        metrics.add_metric("StrandsAgentInvocations", MetricUnit.Count, 1)
        metrics.add_metric("StrandsAgentSteps", MetricUnit.Count,
                           len(result.get("steps", [])))

        return {
            "answer":       result.get("answer", ""),
            "sources":      result.get("sources", []),
            "chunks":       result.get("chunks", []),
            # None when the agent Lambda doesn't say what it did, so its answer isn't cached
            "steps":        result.get("steps"),
            "inputTokens":  result.get("inputTokens", 0),
            "outputTokens": result.get("outputTokens", 0),
            "guardrailIntervened": bool(result.get("guardrailIntervened")),
        }

    except Exception:
        logger.exception("strands_adapter_error")
        metrics.add_metric("StrandsAdapterErrors", MetricUnit.Count, 1)
        return {"error": "Strands runtime adapter failed", "answer": "",
                "sources": [], "chunks": []}
