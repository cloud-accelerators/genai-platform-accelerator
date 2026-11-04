"""
LLM-as-Judge Lambda — validates the primary model's response against source documents.

Score rubric (1–5):
  5 — All claims directly supported by source documents
  4 — Mostly supported, minor extrapolation
  3 — Some claims supported, some uncertain
  2 — Significant claims not in sources
  1 — Response contradicts or ignores source documents

Prompt resolution order:
  1. judgePromptId in event → fetch from Bedrock Prompt Management
  2. JUDGE_SYSTEM_PROMPT constant (hardcoded default)

Grounding (what the answer is checked against), see grounding_chunks():
  - by default, the chunks retrieval found for the answer (contextChunks)
  - with JUDGE_GROUNDING_SOURCE=bedrock-kb, chunks retrieved independently from
    JUDGE_KB_ID. A separate authoritative Knowledge Base is searched unfiltered.
    The deployment's own Knowledge Base (JUDGE_KB_ID == BEDROCK_KB_ID) holds
    every use case's documents, so it's filtered to the use case's index; when
    that can't work (the use case isn't on the Knowledge Base, or nothing is
    found) the judge falls back to contextChunks and records why.
"""

import json
import os
import sys

import boto3

sys.path.insert(0, "/opt/python")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../shared/src"))
from aws_lambda_powertools.metrics import MetricUnit, single_metric
from aws_lambda_powertools.utilities.typing import LambdaContext
from utils import (
    invoke_model,
    logger,
    metrics,
    parse_model_json,
    resolve_prompt,
    tracer,
    vector_store_backend,
)

JUDGE_MODEL_ID        = os.environ.get("JUDGE_MODEL_ID", "eu.anthropic.claude-haiku-4-5-20251001-v1:0")
CONFIDENCE_THRESHOLD  = int(os.environ.get("JUDGE_CONFIDENCE_THRESHOLD", "3"))
JUDGE_GROUNDING_SOURCE = os.environ.get("JUDGE_GROUNDING_SOURCE", "retrieved-chunks")
JUDGE_KB_ID           = os.environ.get("JUDGE_KB_ID", "")
# The deployment's own Knowledge Base, shared by its use cases (ADR-019)
BEDROCK_KB_ID         = os.environ.get("BEDROCK_KB_ID", "")

_bedrock_agent_runtime = None


def _get_bedrock_agent_runtime():
    global _bedrock_agent_runtime
    if _bedrock_agent_runtime is None:
        _bedrock_agent_runtime = boto3.client("bedrock-agent-runtime")
    return _bedrock_agent_runtime


@tracer.capture_method
def retrieve_grounding_chunks(query: str, index_name: str | None = None,
                              top_k: int = 5) -> list[dict]:
    """
    Retrieve grounding context from BKB independently of the generation pipeline.

    This breaks the circular dependency where the judge verifies an answer using
    the same chunks that produced it. BKB is queried separately — if retrieval
    was poor during generation, the judge still gets authoritative grounding.
    With index_name, only that index's documents are searched, using the same
    indexName metadata filter as inbound-rag.
    """
    search: dict = {"numberOfResults": top_k}
    if index_name:
        search["filter"] = {"equals": {"key": "indexName", "value": index_name}}
    client = _get_bedrock_agent_runtime()
    resp   = client.retrieve(
        knowledgeBaseId=JUDGE_KB_ID,
        retrievalQuery={"text": query},
        retrievalConfiguration={"vectorSearchConfiguration": search},
    )
    chunks = []
    for result in resp.get("retrievalResults", []):
        text   = result.get("content", {}).get("text", "")
        loc    = result.get("location", {})
        source = (loc.get("s3Location", {}).get("uri", "")
                  or loc.get("webLocation", {}).get("url", "")
                  or "bedrock-kb")
        chunks.append({"text": text, "source": source,
                       "score": result.get("score", 0.0)})
    logger.info("bkb_grounding_retrieved",
                extra=dict(chunks=len(chunks), kb_id=JUDGE_KB_ID, index=index_name))
    return chunks


def _skip_kb_grounding(reason: str) -> None:
    logger.info("judge_kb_grounding_skipped", extra=dict(reason=reason))
    metrics.add_metric("JudgeBKBGroundingSkipped", MetricUnit.Count, 1)


def grounding_chunks(event: dict) -> tuple[list[dict], bool]:
    """
    Choose what the judge checks the answer against.

    Returns the chunks and whether they came from Knowledge Base grounding.
    Falls back to the event's contextChunks (what retrieval found for the
    answer) whenever grounding scoped to the use case isn't possible.
    """
    context_chunks = event.get("contextChunks", [])
    if JUDGE_GROUNDING_SOURCE != "bedrock-kb" or not JUDGE_KB_ID:
        return context_chunks, False

    query = event.get("query", "")
    try:
        if JUDGE_KB_ID != BEDROCK_KB_ID:
            # A separate authoritative Knowledge Base holds no use case's documents
            return retrieve_grounding_chunks(query), True

        # The deployment's shared Knowledge Base: only the use case's own documents
        # carry its indexName, so other use cases' documents must be filtered out
        if vector_store_backend({"vectorStoreBackend": event.get("vectorStoreBackend")}) != "bedrock-kb":
            _skip_kb_grounding("use case not on the Knowledge Base")
            return context_chunks, False
        chunks = retrieve_grounding_chunks(query, index_name=event.get("knowledgeIndexName"))
        if not chunks:
            # Not synced yet, or a use case without an index of its own
            _skip_kb_grounding("no chunks for the use case's index")
            return context_chunks, False
        return chunks, True
    except Exception:
        logger.exception("judge_bkb_grounding_failed — falling back to pipeline chunks")
        metrics.add_metric("JudgeBKBGroundingFailed", MetricUnit.Count, 1)
        return context_chunks, False

# Used when judgeGroundingMode = "rag" (default).
# Verifies every claim is supported by the retrieved source chunks.
# A score < threshold means the answer went beyond (or contradicted) the RAG data.
JUDGE_GROUNDING_PROMPT = """\
You are a strict factual accuracy auditor. Your sole job is to verify whether \
the AI answer is fully supported by the provided source documents. \
Any claim not directly present in the source documents — even if factually true \
in the real world — must be flagged as unsupported.

Respond with ONLY valid JSON — no markdown, no preamble.

{
  "score": <integer 1-5>,
  "reasoning": "<one sentence>",
  "unsupportedClaims": ["<exact claim from the answer that is not in the sources>"],
  "informationMissing": <true if the answer says that anything the question asked for is not in, \
not mentioned in or not covered by the documents or policy; otherwise false>
}

Score rubric:
  5 — Every claim is directly supported by the source documents
  4 — Mostly supported; trivial paraphrasing only
  3 — Some claims supported, others uncertain or extrapolated
  2 — Significant claims not found in sources
  1 — Answer contradicts or ignores the source documents

Score informationMissing separately from the score: an honest "the documents don't say" \
can still score 5."""

# Used when judgeGroundingMode = "coherence".
# For use cases that intentionally draw on model knowledge (no RAG chunks).
JUDGE_COHERENCE_PROMPT = """\
You are a response quality auditor. Evaluate whether the AI answer is coherent, \
relevant to the question, and free of obvious errors or contradictions. \
There are no source documents to verify against — assess quality and appropriateness only.

Respond with ONLY valid JSON — no markdown, no preamble.

{
  "score": <integer 1-5>,
  "reasoning": "<one sentence>",
  "unsupportedClaims": [],
  "informationMissing": <true if the answer says that anything the question asked for is not \
available, not known or not covered; otherwise false>
}

Score rubric:
  5 — Directly answers the question, clear, no contradictions
  4 — Answers the question with minor issues
  3 — Partially answers or contains uncertain statements
  2 — Off-topic, vague, or contains likely errors
  1 — Nonsensical, harmful, or completely irrelevant

Score informationMissing separately from the score: an honest "the documents don't say" \
can still score 5."""


@tracer.capture_method
def judge_response(query: str, answer: str, context_chunks: list[dict],
                   judge_prompt_id: str | None = None,
                   judge_prompt_version: str = "1",
                   use_case_id: str = "",
                   grounding_mode: str = "rag") -> dict:
    has_chunks = bool(context_chunks)

    # "rag" mode with no chunks means the agent didn't return any retrieved
    # references — score 1 immediately rather than silently skipping the check.
    # This enforces RAG-only policy: if the runtime couldn't produce chunks,
    # the answer cannot be grounded-verified and must go to HITL.
    if grounding_mode == "rag" and not has_chunks:
        logger.warning("judge_rag_mode_no_chunks",
                       extra=dict(use_case_id=use_case_id))
        with single_metric("JudgeNoChunks", MetricUnit.Count, 1,
                           namespace="GenAIAccelerator") as m:
            m.add_dimension("UseCaseId", use_case_id or "unknown")
        return {
            "score": 1,
            "reasoning": "RAG grounding mode is enabled but no source chunks were returned by the runtime. Cannot verify grounding.",
            "unsupportedClaims": ["<all claims — no source documents provided>"],
            "passesThreshold": False,
        }

    context_text = ("\n\n".join(
        f"[Source: {c['source']}]\n{c['text']}" for c in context_chunks
    ) if has_chunks else "No source documents — coherence check only.")

    # Resolve judge prompt: Bedrock Prompt Management > mode-specific default
    default_prompt = JUDGE_GROUNDING_PROMPT if grounding_mode == "rag" else JUDGE_COHERENCE_PROMPT
    if judge_prompt_id:
        system_prompt = resolve_prompt(
            judge_prompt_id, judge_prompt_version,
            variables={"useCaseId": use_case_id, "groundingMode": grounding_mode},
        ) or default_prompt
    else:
        system_prompt = default_prompt

    result = invoke_model(
        model_id=JUDGE_MODEL_ID,
        messages=[{"role": "user", "content":
            f"SOURCE DOCUMENTS:\n{context_text}\n\n"
            f"QUESTION ASKED:\n{query}\n\n"
            f"AI-GENERATED ANSWER TO AUDIT:\n{answer}\n\n"
            f"Return your JSON verdict."}],
        system_prompt=system_prompt,
        max_tokens=512,
        temperature=0.0,
    )

    try:
        verdict = parse_model_json(result["content"])
    except json.JSONDecodeError:
        logger.warning("judge_json_parse_error",
                       extra=dict(raw=result["content"][:200]))
        verdict = {"score": 2, "reasoning": "Judge response could not be parsed.",
                   "unsupportedClaims": []}

    score               = int(verdict.get("score", 2))
    verdict["passesThreshold"] = score >= CONFIDENCE_THRESHOLD
    # An answer saying any of what was asked isn't in the documents isn't cached,
    # so a document uploaded later is used straight away. A custom judge prompt
    # can return either field; one that returns neither keeps every answer cacheable.
    if "answersQuestion" not in verdict:
        verdict["answersQuestion"] = verdict.get("informationMissing") is not True
    verdict["answersQuestion"] = verdict["answersQuestion"] is not False

    logger.info("judge_verdict",
                extra=dict(score=score,
                           passes_threshold=verdict["passesThreshold"],
                           unsupported_claims=len(verdict.get("unsupportedClaims", [])),
                           answers_question=verdict["answersQuestion"],
                           grounding_mode=grounding_mode,
                           judge_prompt_id=judge_prompt_id or "default"))

    # Dimensioned — per-use-case score tracking for dashboard drilldown
    with single_metric("JudgeScore", MetricUnit.Count, score,
                       namespace="GenAIAccelerator") as m:
        m.add_dimension("UseCaseId", use_case_id or "unknown")

    # Dimensionless — watched by CloudWatch alarm
    if not verdict["passesThreshold"]:
        metrics.add_metric("JudgeFailCount", MetricUnit.Count, 1)

    return verdict


@tracer.capture_lambda_handler
@logger.inject_lambda_context
@metrics.log_metrics(capture_cold_start_metric=True)
def handler(event: dict, context: LambdaContext) -> dict:
    request_id = event.get("requestId", "")
    logger.append_keys(request_id=request_id)
    logger.info("judge_start")

    try:
        query          = event.get("query", "")
        grounding_mode = event.get("judgeGroundingMode", "rag")

        # BKB grounding: independently retrieve authoritative context so the judge
        # doesn't verify the answer against the exact chunks that produced it.
        context_chunks, from_kb = grounding_chunks(event)
        if from_kb:
            grounding_mode = "rag"
            logger.info("judge_using_bkb_grounding", extra=dict(chunks=len(context_chunks)))
            metrics.add_metric("JudgeBKBGrounding", MetricUnit.Count, 1)

        return judge_response(
            query                = query,
            answer               = event.get("answer", ""),
            context_chunks       = context_chunks,
            judge_prompt_id      = event.get("judgePromptId"),
            judge_prompt_version = event.get("judgePromptVersion", "1"),
            use_case_id          = event.get("useCaseId", ""),
            grounding_mode       = grounding_mode,
        )
    except Exception:
        logger.exception("judge_unhandled_error")
        # Fail open with low score — triggers HITL rather than silently passing
        return {"score": 1, "reasoning": "Judge encountered an error.",
                "unsupportedClaims": [], "passesThreshold": False}
