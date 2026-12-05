"""
Agent Dispatcher Lambda — Step Functions task.

Called by the Agent Execution SFN DispatchAgent state. Routes the request to
the appropriate agent runtime (a strands agent Lambda, the Strands container
on AgentCore Runtime, the deployment's AgentCore Harness for managed-agent (see
managed_agent.py), or the pipeline executor) and returns the raw runtime result. A runtime that crashes
returns a runtime-contract error, so the request ends as FAILED.

Before a strands or managed-agent run, it signs the caller assertion its
Gateway tools receive (ADR-025), as `callerAssertion` in the request.

This Lambda exists solely to decouple async dispatch from the runtime-router,
which must return within the 29-second API Gateway integration timeout.
"""

import os
import sys

sys.path.insert(0, "/opt/python")
# Lambda loads this file as src/handler, so its sibling managed_agent.py needs src/ on the path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../../shared/src"))

import managed_agent
from aws_lambda_powertools.metrics import MetricUnit
from aws_lambda_powertools.utilities.typing import LambdaContext
from utils import (
    get_runtime_agentcore_client,
    get_runtime_lambda_client,
    invoke_agentcore_runtime,
    invoke_runtime_lambda,
    logger,
    metrics,
    tracer,
    with_caller_assertion,
)

# Runtimes whose agents get a caller assertion here; a pipeline's executor signs
# one for each of its strands steps, and its managed-agent steps come back here
SIGNED_RUNTIMES = {"strands", "managed-agent"}

_lambda_client = get_runtime_lambda_client()


def _invoke(fn_name: str, payload: dict) -> dict:
    return invoke_runtime_lambda(_lambda_client, fn_name, payload)


@tracer.capture_method
def _invoke_agentcore_runtime(runtime_arn: str, payload: dict, session_id: str) -> dict:
    return invoke_agentcore_runtime(
        get_runtime_agentcore_client(), runtime_arn, payload, session_id,
        user_id=payload.get("userId"),
    )


@tracer.capture_lambda_handler
@logger.inject_lambda_context(log_event=False)
@metrics.log_metrics(capture_cold_start_metric=True)
def handler(event: dict, context: LambdaContext) -> dict:
    runtime    = event.get("runtime", "")
    session_id = event.get("sessionId") or event.get("requestId", "")
    request_id = event.get("requestId", "")

    logger.append_keys(request_id=request_id, runtime=runtime)

    # A strands use case with its own agent Lambda (strandsAgentFunctionName)
    # runs there, through the strands adapter. One without runs in the shared
    # Strands container on AgentCore Runtime.
    use_case_cfg = event.get("useCaseConfig") or {}
    agentcore_arn = os.environ.get("RUNTIME_STRANDS_RUNTIME_ARN")

    # Who the caller is, signed for the agent's tools (ADR-025). It lasts as long
    # as this Lambda may run, since the agent run ends before it does.
    if runtime in SIGNED_RUNTIMES:
        event = with_caller_assertion(event, context.get_remaining_time_in_millis() // 1000)

    if runtime == "strands" and not use_case_cfg.get("strandsAgentFunctionName"):
        if not agentcore_arn:
            return {"error": "strands use case has no strandsAgentFunctionName and "
                             "no AgentCore Runtime is configured",
                    "answer": "", "sources": [], "chunks": []}
        metrics.add_metric("AgentCoreRuntimeDispatched", MetricUnit.Count, 1)
        with tracer.provider.in_subsegment("agentcore-runtime"):
            result = _invoke_agentcore_runtime(agentcore_arn, event, session_id)
    elif runtime == "strands":
        fn = os.environ["RUNTIME_STRANDS_FN"]
        with tracer.provider.in_subsegment("strands-runtime"):
            result = _invoke(fn, event)
    elif runtime == "managed-agent":
        if not os.environ.get("MANAGED_AGENT_HARNESS_ARN"):
            return {"error": "managed-agent runtime is not deployed (managedAgentRuntime is off)",
                    "answer": "", "sources": [], "chunks": []}
        metrics.add_metric("ManagedAgentDispatched", MetricUnit.Count, 1)
        with tracer.provider.in_subsegment("managed-agent-runtime"):
            result = managed_agent.run(event)
    elif runtime == "pipeline":
        fn = os.environ["PIPELINE_EXECUTOR_FN"]
        with tracer.provider.in_subsegment("pipeline-runtime"):
            result = _invoke(fn, event)
    else:
        return {"error": f"agent-dispatcher: unsupported runtime '{runtime}'",
                "answer": "", "sources": [], "chunks": []}

    metrics.add_metric("AgentDispatchCompleted", MetricUnit.Count, 1)
    logger.info("agent_dispatch_completed", extra=dict(failed=bool(result.get("error"))))
    return result
