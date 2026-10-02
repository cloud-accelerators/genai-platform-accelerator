"""
Agent Dispatcher Lambda — Step Functions task.

Called by the Agent Execution SFN DispatchAgent state. Routes the request to
the appropriate agent runtime (bedrock-agent Lambda, strands Lambda, or
AgentCore Runtime) and returns the raw runtime result.

This Lambda exists solely to decouple async dispatch from the runtime-router,
which must return within the 29-second API Gateway integration timeout.
"""

import json
import os
import sys

sys.path.insert(0, "/opt/python")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../../shared/src"))

from aws_lambda_powertools.metrics import MetricUnit
from aws_lambda_powertools.utilities.typing import LambdaContext
from utils import (
    get_agentcore_client,
    get_lambda_client,
    logger,
    metrics,
    tracer,
)

_lambda_client = get_lambda_client()


def _invoke(fn_name: str, payload: dict) -> dict:
    resp = _lambda_client.invoke(
        FunctionName=fn_name,
        InvocationType="RequestResponse",
        Payload=json.dumps(payload).encode(),
    )
    return json.loads(resp["Payload"].read())


@tracer.capture_method
def _invoke_agentcore_runtime(runtime_id: str, payload: dict, session_id: str) -> dict:
    client = get_agentcore_client()
    response = client.invoke_agent_runtime(
        agentRuntimeId=runtime_id,
        sessionId=session_id,
        payload=json.dumps(payload),
    )
    body_parts = []
    for event in response.get("response", response.get("body", [])):
        chunk = event.get("chunk", event)
        if isinstance(chunk, dict):
            body_parts.append(chunk.get("bytes", b""))
        elif isinstance(chunk, bytes):
            body_parts.append(chunk)
    body = b"".join(body_parts)
    return json.loads(body.decode()) if body else {"error": "Empty response from AgentCore Runtime"}


@tracer.capture_lambda_handler
@logger.inject_lambda_context(log_event=False)
@metrics.log_metrics(capture_cold_start_metric=True)
def handler(event: dict, context: LambdaContext) -> dict:
    runtime    = event.get("runtime", "")
    session_id = event.get("sessionId") or event.get("requestId", "")
    request_id = event.get("requestId", "")

    logger.append_keys(request_id=request_id, runtime=runtime)

    # Prefer AgentCore Runtime for strands when available
    agentcore_runtime_id = (
        os.environ.get("RUNTIME_STRANDS_RUNTIME_ID") if runtime == "strands" else None
    )

    if agentcore_runtime_id:
        metrics.add_metric("AgentCoreRuntimeDispatched", MetricUnit.Count, 1)
        with tracer.provider.in_subsegment("agentcore-runtime"):
            result = _invoke_agentcore_runtime(agentcore_runtime_id, event, session_id)
    elif runtime == "bedrock-agent":
        fn = os.environ.get("RUNTIME_BEDROCK_AGENT_FN", "accelerator-runtime-bedrock-agent")
        with tracer.provider.in_subsegment("bedrock-agent-runtime"):
            result = _invoke(fn, event)
    elif runtime == "strands":
        fn = os.environ.get("RUNTIME_STRANDS_FN", "accelerator-runtime-strands")
        with tracer.provider.in_subsegment("strands-runtime"):
            result = _invoke(fn, event)
    elif runtime == "pipeline":
        fn = os.environ.get("PIPELINE_EXECUTOR_FN", "accelerator-pipeline-executor")
        with tracer.provider.in_subsegment("pipeline-runtime"):
            result = _invoke(fn, event)
    else:
        return {"error": f"agent-dispatcher: unsupported runtime '{runtime}'",
                "answer": "", "sources": [], "chunks": []}

    metrics.add_metric("AgentDispatchCompleted", MetricUnit.Count, 1)
    return result
