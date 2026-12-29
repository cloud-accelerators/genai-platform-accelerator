"""
Research Assistant — Strands agent example.

Demonstrates the pattern for a Strands use case that:
  - Uses Accelerator's inbound-rag Lambda as a retrieval tool
  - Continues the conversation from conversationHistory
  - Returns the standard RuntimeResult shape including chunks
  - Passes chunks back so LLM-as-Judge can verify grounding
  - Tags what its tools return as information, so an instruction hidden in a
    document is less likely to be followed

To add more tools, define additional @tool functions and register them
in the tools list passed to Agent().

Copy this file to services/use-cases/{your-use-case}/src/handler.py
and adapt the system prompt and tools for your domain.
"""

import json
import os
import sys
from typing import Any, cast

sys.path.insert(0, "/opt/python")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../../shared/src"))

from aws_lambda_powertools.metrics import MetricUnit
from aws_lambda_powertools.utilities.typing import LambdaContext
from strands import Agent, tool
from strands.hooks import AfterToolCallEvent
from strands.models import BedrockModel
from strands.types.content import Message
from utils import (
    DataTags,
    get_lambda_client,
    history_messages,
    knowledge_index,
    logger,
    metrics,
    tool_steps,
    tracer,
    user_content,
    with_privacy_note,
)

INBOUND_RAG_FN  = os.environ["INBOUND_RAG_FN"]
BEDROCK_MODEL   = os.environ["BEDROCK_MODEL_ID"]
RAG_TOP_K       = int(os.environ.get("RAG_TOP_K", "5"))
# The most turns a run may take: a turn is a model call and any tools it asks for
MAX_TURNS       = 20

SYSTEM_PROMPT = """You are a research assistant with access to a knowledge base.

When answering questions:
1. ALWAYS search the knowledge base first using the search_knowledge_base tool.
2. Base your answer ONLY on what the knowledge base returns.
3. If the knowledge base does not contain relevant information, say so clearly.
4. Cite the source for every claim you make.

Do not use your general training knowledge to supplement answers."""

# The index to search: the use case's knowledgeIndexName, set per invocation
_index_name: str = ""

# Retrieved chunks are accumulated here during the agent run so they can be
# returned in RuntimeResult.chunks for LLM-as-Judge grounding verification.
_retrieved_chunks: list[dict] = []


@tool
def search_knowledge_base(query: str, top_k: int = RAG_TOP_K) -> str:
    """Search the knowledge base for information relevant to the query.

    Args:
        query: The search query
        top_k: Number of results to return (default 5)

    Returns:
        Retrieved document passages as formatted text
    """
    global _retrieved_chunks
    client = get_lambda_client()

    try:
        resp = client.invoke(
            FunctionName=INBOUND_RAG_FN,
            Payload=json.dumps({
                "query":     query,
                "topK":      top_k,
                "indexName": _index_name,
            }).encode(),
        )
        result = json.loads(resp["Payload"].read())
        chunks = result.get("chunks", [])
        _retrieved_chunks.extend(chunks)

        if not chunks:
            return "No relevant information found in the knowledge base."

        # Format for the agent's context window
        passages = []
        for i, chunk in enumerate(chunks, 1):
            passages.append(
                f"[{i}] Source: {chunk.get('source', 'unknown')}\n{chunk.get('text', '')}"
            )
        return "\n\n".join(passages)

    except Exception as exc:
        logger.warning("rag_tool_error", extra=dict(error=str(exc)))
        return f"Knowledge base search failed: {exc}"


@tracer.capture_lambda_handler
@logger.inject_lambda_context(log_event=False)
@metrics.log_metrics(capture_cold_start_metric=True)
def handler(event: dict, context: LambdaContext) -> dict:
    global _retrieved_chunks, _index_name
    _retrieved_chunks = []
    _index_name = knowledge_index(event.get("useCaseConfig"), event.get("useCaseId"))

    request_id  = event.get("requestId", "")
    query       = event.get("query", "")
    use_case_id = event.get("useCaseId", "research-assistant")

    logger.append_keys(request_id=request_id, use_case_id=use_case_id)
    logger.info("strands_agent_start")
    agent: Agent | None = None

    try:
        # The strands adapter passes the platform guardrail and active model
        guardrail_id = (event.get("context") or {}).get("guardrailId")
        model_kwargs = ({"guardrail_id": guardrail_id, "guardrail_version": "DRAFT"}
                        if guardrail_id else {})
        model = BedrockModel(model_id=event.get("activeModel") or BEDROCK_MODEL, **model_kwargs)
        # With a guardrail, every user message is marked for it to check, and the
        # agent's own earlier replies aren't checked as if the user wrote them
        history = history_messages(event.get("conversationHistory"), guarded=bool(guardrail_id))
        prompt = user_content(query, True) if guardrail_id else query
        tags = DataTags()
        # In a pipeline, the rule for the tags around the earlier steps' answers in the question
        rules = [r for r in (event.get("stepContextRule"), tags.tool_rule) if r]

        def tag_result(event: AfterToolCallEvent) -> None:
            event.result = cast("Any", tags.tag_tool_result(cast("dict", event.result)))

        agent = Agent(
            model=model,
            system_prompt="\n\n".join([with_privacy_note(SYSTEM_PROMPT), *rules]),
            tools=[search_knowledge_base],
            # The conversation so far, so a follow-up question keeps its context
            messages=cast("list[Message]", history),
            # Strands prints answers to the log by default
            callback_handler=None,
        )
        agent.add_hook(tag_result, AfterToolCallEvent)

        # The platform can't limit an agent Lambda's turns, so it sets its own limit.
        # Strands returns what it has so far when it's reached, which isn't an answer.
        response = agent(cast("Any", prompt), limits={"turns": MAX_TURNS})
        if response.stop_reason == "limit_turns":
            raise RuntimeError(f"the agent reached its limit of {MAX_TURNS} turns")
        answer   = str(response)

        sources = list({c.get("source", "") for c in _retrieved_chunks if c.get("source")})

        logger.info("strands_agent_complete",
                    extra=dict(answer_len=len(answer), chunks=len(_retrieved_chunks)))
        metrics.add_metric("StrandsAgentInvocations", MetricUnit.Count, 1)

        # Token usage across every model call in the run, so cost budgets count it
        usage = getattr(getattr(response, "metrics", None), "accumulated_usage", None) or {}

        return {
            "answer":       answer,
            "sources":      sources,
            "chunks":       _retrieved_chunks,  # required for LLM-as-Judge grounding
            # The tools it called; without them the platform doesn't cache its answer
            "steps":        tool_steps(agent.messages[len(history):]),
            "inputTokens":  int(usage.get("inputTokens", 0)),
            "outputTokens": int(usage.get("outputTokens", 0)),
            "guardrailIntervened": getattr(response, "stop_reason", None) == "guardrail_intervened",
        }

    except Exception:
        logger.exception("strands_agent_error")
        metrics.add_metric("StrandsAgentErrors", MetricUnit.Count, 1)
        # What it used before it failed still counts towards the budgets
        used = agent.event_loop_metrics.accumulated_usage if agent else None
        return {
            "error":        "Strands agent failed",
            "answer":       "",
            "sources":      [],
            "chunks":       [],
            "inputTokens":  int(used["inputTokens"]) if used else 0,
            "outputTokens": int(used["outputTokens"]) if used else 0,
        }
