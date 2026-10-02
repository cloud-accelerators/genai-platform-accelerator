"""
Bedrock Agent Runtime Adapter — runs a use case on an Amazon Bedrock Agent.

Invokes a pre-configured Amazon Bedrock Agent and normalises the
response into the standard RuntimeResult shape.

Best for: structured multi-step workflows with well-defined action
groups — approvals, API calls, database lookups — where the agent
graph is defined declaratively in the Bedrock console or CDK.

The agent ID and alias are stored per-use-case in the registry:
  useCaseConfig.bedrockAgentId
  useCaseConfig.bedrockAgentAliasId

Session state is maintained per userId + useCaseId so multi-turn
conversations work correctly within a session.

Streaming: when connectionId and enableStreaming are present in the
event, answer chunks are pushed to the WebSocket connection as they
arrive from the Bedrock Agent event stream. The Lambda still returns
the full answer for judge/audit use by async-postprocessor.
WS_CALLBACK_URL must be set in the Lambda environment.
"""

import hashlib
import json
import os
import sys

import boto3

sys.path.insert(0, "/opt/python")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../../shared/src"))

from aws_lambda_powertools.metrics import MetricUnit
from aws_lambda_powertools.utilities.typing import LambdaContext
from utils import get_bedrock_agent_client, logger, metrics, tracer

_WS_CALLBACK_URL = os.environ.get("WS_CALLBACK_URL", "")


def _session_id(user_id: str, use_case_id: str) -> str:
    """Deterministic session ID — scoped to user + use case."""
    raw = f"{user_id}:{use_case_id}"
    return hashlib.sha256(raw.encode()).hexdigest()[:36]


def _ws_client():
    return boto3.client("apigatewaymanagementapi", endpoint_url=_WS_CALLBACK_URL)


def _push_chunk(apigw, connection_id: str, text: str) -> None:
    try:
        apigw.post_to_connection(
            ConnectionId=connection_id,
            Data=json.dumps({"type": "chunk", "text": text}).encode(),
        )
    except Exception:
        logger.warning("ws_chunk_push_failed", extra={"connection_id": connection_id})


def _push_done(apigw, connection_id: str,
               input_tokens: int, output_tokens: int) -> None:
    try:
        apigw.post_to_connection(
            ConnectionId=connection_id,
            Data=json.dumps({
                "type": "done",
                "inputTokens": input_tokens,
                "outputTokens": output_tokens,
            }).encode(),
        )
    except Exception:
        logger.warning("ws_done_push_failed", extra={"connection_id": connection_id})


@tracer.capture_lambda_handler
@logger.inject_lambda_context(log_event=False)
@metrics.log_metrics(capture_cold_start_metric=True)
def handler(event: dict, context: LambdaContext) -> dict:
    request_id      = event.get("requestId", "")
    query           = event.get("query", "")
    user_id         = event.get("userId", "anonymous")
    use_case_id     = event.get("useCaseId", "default")
    use_case_cfg    = event.get("useCaseConfig", {})
    enable_streaming = event.get("enableStreaming", False)
    connection_id   = event.get("connectionId")

    agent_id       = use_case_cfg.get("bedrockAgentId")
    agent_alias_id = use_case_cfg.get("bedrockAgentAliasId")

    logger.append_keys(request_id=request_id, runtime="bedrock-agent",
                       agent_id=agent_id, streaming=enable_streaming)

    if not agent_id or not agent_alias_id:
        return {"error": "bedrockAgentId and bedrockAgentAliasId are required",
                "answer": "", "sources": [], "chunks": []}

    streaming = enable_streaming and bool(connection_id) and bool(_WS_CALLBACK_URL)

    try:
        client     = get_bedrock_agent_client()
        session_id = _session_id(user_id, use_case_id)
        apigw      = _ws_client() if streaming else None

        with tracer.provider.in_subsegment("bedrock-agent-invoke"):
            response = client.invoke_agent(
                agentId=agent_id,
                agentAliasId=agent_alias_id,
                sessionId=session_id,
                inputText=query,
                enableTrace=True,
            )

        answer        = []
        sources       = []
        chunks        = []
        seen_sources  = set()
        input_tokens  = 0
        output_tokens = 0

        for event_chunk in response.get("completion", []):
            if "chunk" in event_chunk:
                chunk_data = event_chunk["chunk"]
                if "bytes" in chunk_data:
                    text = chunk_data["bytes"].decode("utf-8")
                    answer.append(text)
                    if streaming:
                        _push_chunk(apigw, connection_id, text)

            # Extract retrieved references from knowledge base trace events.
            # retrievedReferences contains both text content and source location —
            # capture both so the LLM-as-Judge can verify grounding.
            if "trace" in event_chunk:
                trace = event_chunk["trace"].get("trace", {})
                kb_trace = (trace.get("orchestrationTrace", {})
                                 .get("observation", {})
                                 .get("knowledgeBaseLookupOutput", {}))
                for ref in kb_trace.get("retrievedReferences", []):
                    src  = ref.get("location", {}).get("s3Location", {}).get("uri", "")
                    text = ref.get("content", {}).get("text", "")
                    if src and src not in seen_sources:
                        seen_sources.add(src)
                        sources.append(src)
                    if text:
                        chunks.append({"text": text, "source": src or "bedrock-agent"})

        full_answer = "".join(answer).strip()

        if streaming:
            _push_done(apigw, connection_id, input_tokens, output_tokens)
            metrics.add_metric("BedrockAgentStreamedInvocations", MetricUnit.Count, 1)

        logger.info("bedrock_agent_complete",
                    extra=dict(answer_len=len(full_answer), sources=len(sources),
                               chunks=len(chunks), streamed=streaming))
        metrics.add_metric("BedrockAgentInvocations", MetricUnit.Count, 1)

        return {
            "answer":       full_answer,
            "sources":      sources,
            "chunks":       chunks,
            "inputTokens":  input_tokens,
            "outputTokens": output_tokens,
        }

    except Exception:
        logger.exception("bedrock_agent_runtime_error")
        metrics.add_metric("BedrockAgentErrors", MetricUnit.Count, 1)
        return {"error": "Bedrock Agent runtime failed", "answer": "",
                "sources": [], "chunks": []}
