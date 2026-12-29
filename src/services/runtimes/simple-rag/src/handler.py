"""
Simple RAG Runtime — retrieval-augmented answer for a single query.

Retrieves chunks from the use case's index through the inbound-rag Lambda, adds
them and the conversation history to the prompt, and calls Bedrock. When the
request carries a WebSocket connection ID, the answer is streamed to it as it
is generated. The system prompt comes from Bedrock Prompt Management, the use
case's registry entry or a built-in default, in that order.

The chunks go in tags their text can't imitate, and the system prompt says that
what's inside is information, not instructions, so an instruction hidden in a
document is less likely to be followed.
"""

import json
import os
import sys

import boto3

sys.path.insert(0, "/opt/python")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../../shared/src"))

from aws_lambda_powertools.metrics import MetricUnit
from aws_lambda_powertools.utilities.typing import LambdaContext
from utils import (
    DataTags,
    get_lambda_client,
    history_messages,
    invoke_lambda,
    invoke_model,
    invoke_model_stream,
    knowledge_index,
    logger,
    metrics,
    resolve_prompt,
    tracer,
    with_privacy_note,
)

_lambda_client = get_lambda_client()

DEFAULT_SYSTEM_PROMPT = (
    "You are a trusted enterprise AI assistant. "
    "Answer ONLY based on the provided source documents. "
    "If the answer is not in the documents, say so clearly. "
    "Always cite the source document for every claim you make."
)


def _invoke(fn_name: str, payload: dict) -> dict:
    # A throttled call is retried: under load (or the nightly evaluation) the
    # account's concurrency limit can briefly refuse it
    return invoke_lambda(_lambda_client, fn_name, payload)


def _build_messages(query: str, context_text: str,
                    history: list[dict], step_context: str = "") -> list[dict]:
    """
    Build Bedrock Converse message array with conversation history.

    History is injected as prior turns; current query appends at end.
    `step_context` is a pipeline's earlier steps and this step's task. It goes
    with the documents, outside guardContent, so the guardrail doesn't check
    the platform's own instructions as user input. An empty `context_text`
    leaves the documents block out.
    """
    # Everything the user typed goes in guardContent, their earlier messages too:
    # with only the question marked, personal details in an earlier message
    # reached the model and an attack in one wasn't caught. The assistant's
    # replies aren't marked, as the guardrail can take one for an attack. Nor are
    # the retrieved documents, whose names and places it would mask (which turned
    # "UK time" into "{ADDRESS} time"). invoke_model makes marked text plain when
    # no guardrail is configured.
    messages = history_messages(history, guarded=True)
    messages.append({
        "role": "user",
        "content": [
            *([{"text": f"Context documents:\n{context_text}\n\n"}] if context_text else []),
            *([{"text": f"{step_context}\n\n"}] if step_context else []),
            {"guardContent": {"text": {"text": f"Question: {query}"}}},
        ],
    })
    return messages


@tracer.capture_lambda_handler
@logger.inject_lambda_context(log_event=False)
@metrics.log_metrics(capture_cold_start_metric=True)
def handler(event: dict, context: LambdaContext) -> dict:
    request_id       = event.get("requestId", "")
    query            = event.get("query", "")
    use_case_cfg     = event.get("useCaseConfig", {})
    active_model     = event.get("activeModel", os.environ["BEDROCK_MODEL_ID"])
    fallback_model   = event.get("fallbackModel", os.environ.get("FALLBACK_MODEL_ID", ""))
    guardrail_id     = event.get("guardrailId", "")
    top_k            = int(event.get("ragTopK", os.environ.get("RAG_TOP_K","5")))
    max_tokens       = int(event.get("maxTokens", os.environ.get("MAX_TOKENS","2048")))
    history          = event.get("conversationHistory", [])
    enable_streaming = event.get("enableStreaming", False)
    connection_id    = event.get("connectionId")  # WebSocket connection

    user_id     = event.get("userId", "")
    use_case_id = event.get("useCaseId", "")
    index_name  = knowledge_index(use_case_cfg, use_case_id)

    # Resolve system prompt: Bedrock Prompt Management > DDB string > hardcoded default
    prompt_id      = use_case_cfg.get("promptId")
    prompt_version = use_case_cfg.get("promptVersion", "1")
    if prompt_id:
        system_prompt = resolve_prompt(
            prompt_id, prompt_version,
            variables={"useCaseId": use_case_id, "userName": user_id},
        ) or use_case_cfg.get("systemPrompt") or DEFAULT_SYSTEM_PROMPT
    else:
        system_prompt = use_case_cfg.get("systemPrompt") or DEFAULT_SYSTEM_PROMPT
    system_prompt = with_privacy_note(system_prompt)

    logger.append_keys(request_id=request_id, runtime="simple-rag",
                       index=index_name, history_turns=len(history)//2)

    try:
        # RAG retrieval
        with tracer.provider.in_subsegment("inbound-rag"):
            # No vectorStoreBackend means inbound-rag uses the deployment's
            rag_result = _invoke(os.environ["INBOUND_RAG_FN"],
                                 {"query": query, "topK": top_k,
                                  "indexName": index_name,
                                  "vectorStoreBackend": use_case_cfg.get("vectorStoreBackend"),
                                  # Left out, inbound-rag follows the deployment's reranking
                                  "enableReranking": use_case_cfg.get("enableReranking"),
                                  "rerankModelId": use_case_cfg.get("rerankModelId"),
                                  # Left out, inbound-rag searches by keyword where the backend can
                                  "enableKeywordSearch": use_case_cfg.get("enableKeywordSearch"),
                                  "enableContentCheck": use_case_cfg.get("enableContentCheck"),
                                  "requestId": request_id, "useCaseId": use_case_id})

        chunks  = rag_result.get("chunks", [])
        sources = rag_result.get("sources", [])
        metrics.add_metric("RAGChunksRetrieved", MetricUnit.Count, len(chunks))

        # For hierarchical chunks, prefer parent context when available
        step_context = event.get("stepContext") or ""
        # A pipeline step with nothing in its own index, such as a formatting
        # step, works from the earlier steps alone. Telling it "No relevant
        # documents found" as well made it refuse when the conversation history
        # held the same question, so the documents block is left out.
        context_text = _build_context(chunks) if chunks or not step_context else ""
        if chunks:
            # Added to any system prompt, including one from Prompt Management
            tags = DataTags()
            context_text = tags.wrap("documents", context_text)
            system_prompt = f"{system_prompt}\n\n{tags.answer_rule}"
        if event.get("stepContextRule"):
            # The pipeline tagged the earlier steps' answers itself, with its own marker
            system_prompt = f"{system_prompt}\n\n{event['stepContextRule']}"
        messages     = _build_messages(query, context_text, history, step_context)

        # Inference — streaming or sync
        if enable_streaming and connection_id:
            answer, usage, model_used, stop_reason = _stream_response(
                messages, system_prompt, active_model,
                max_tokens, guardrail_id, connection_id, fallback_model
            )
        else:
            result = invoke_model(
                model_id=active_model,
                messages=messages,
                system_prompt=system_prompt,
                max_tokens=max_tokens,
                guardrail_id=guardrail_id,
                fallback_model_id=fallback_model,
            )
            answer      = result["content"]
            usage       = result["usage"]
            model_used  = result["modelUsed"]
            stop_reason = result["stopReason"]

        # The answer is then the guardrail's blocked message, not a model reply.
        # The router uses this to skip the judge and cache, and counts it.
        guardrail_intervened = stop_reason == "guardrail_intervened"
        if guardrail_intervened:
            logger.warning("guardrail_intervened")

        return {
            "answer":       answer,
            "sources":      sources,
            "chunks":       chunks,
            "inputTokens":  usage.get("inputTokens", 0),
            "outputTokens": usage.get("outputTokens", 0),
            "modelUsed":    model_used,
            "guardrailIntervened": guardrail_intervened,
        }

    except Exception:
        logger.exception("simple_rag_error")
        return {"error": "Simple RAG runtime failed", "answer": "",
                "sources": [], "chunks": []}


def _build_context(chunks: list[dict]) -> str:
    """
    For hierarchical chunks, group children under their parent.

    For standard chunks, join sequentially.
    """
    if not chunks:
        return "No relevant documents found."

    if any(c.get("chunkType") == "child" for c in chunks):
        # Group by parent section
        parents: dict[str, list] = {}
        for c in chunks:
            pid = c.get("parentId", "ungrouped")
            parents.setdefault(pid, []).append(c["text"])
        return "\n\n".join(
            f"[Source: {chunks[0].get('source','?')}]\n" + "\n".join(texts)
            for texts in parents.values()
        )

    return "\n\n".join(
        f"[Source: {c['source']}]\n{c['text']}" for c in chunks
    )


def _stream_response(messages, system_prompt, model_id,
                     max_tokens, guardrail_id, connection_id,
                     fallback_model_id: str = "") -> tuple[str, dict, str, str]:
    """
    Stream tokens to a WebSocket connection via API Gateway Management API.

    A part that can't be sent, such as when the user closed the page, stops the
    sending but not the answer: the rest is read from the model and returned,
    so the router judges, saves and counts it as usual. No `done` follows a
    failed send, so a client never takes the parts it has for the whole answer;
    the router's result message, if it gets through, carries all of it.

    Returns (full_answer, usage, model_used, stop_reason) for audit logging.
    """
    endpoint = os.environ.get("WS_CALLBACK_URL", "")
    apigw    = boto3.client("apigatewaymanagementapi", endpoint_url=endpoint)

    full_answer   = []
    input_tokens  = 0
    output_tokens = 0
    sending       = True
    parts_sent    = 0

    def send(message: dict) -> bool:
        """Send one message; False, logged and counted, if it couldn't be sent."""
        nonlocal parts_sent
        try:
            apigw.post_to_connection(ConnectionId=connection_id,
                                     Data=json.dumps(message).encode())
            parts_sent += message["type"] == "chunk"
            return True
        except Exception as exc:
            # The error's code or type, never its text. Not a model failure, so
            # it never counts towards failover: the model's stream is untouched
            code = (getattr(exc, "response", None) or {}).get("Error", {}).get("Code")
            logger.warning("stream_send_failed", extra=dict(
                error_type=code or type(exc).__name__, message_type=message["type"],
                parts_sent=parts_sent))
            metrics.add_metric("StreamSendFailed", MetricUnit.Count, 1)
            return False

    gen = invoke_model_stream(
        model_id=model_id,
        messages=messages,
        system_prompt=system_prompt,
        max_tokens=max_tokens,
        guardrail_id=guardrail_id,
        fallback_model_id=fallback_model_id,
    )

    try:
        while True:
            chunk = next(gen)
            full_answer.append(chunk)
            if sending:
                sending = send({"type": "chunk", "text": chunk})
    except StopIteration as e:
        usage = e.value or {}
        input_tokens  = usage.get("inputTokens", 0)
        output_tokens = usage.get("outputTokens", 0)
        model_used    = usage.get("modelUsed", model_id)
        stop_reason   = usage.get("stopReason", "")

    if sending:
        send({"type": "done", "inputTokens": input_tokens, "outputTokens": output_tokens})

    return ("".join(full_answer), {"inputTokens": input_tokens, "outputTokens": output_tokens},
            model_used, stop_reason)
