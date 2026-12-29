"""
LLM-as-Judge Lambda — scores an answer from 1 to 5 before it's delivered.

The question and answer are checked for prompt attacks first, with a guardrail
of the judge's own. If there's one, or the check fails, the answer scores 1
without the model being called; see find_prompt_attack().

Grounding modes (judgeGroundingMode):
  grounded (default) — every claim must be in the source documents, and the
                       answer must address the question; the score is the
                       lower of the two
  coherence          — the answer must be relevant and make sense; claims
                       aren't checked against documents

Prompt resolution order:
  1. judgePromptId in event → fetch from Bedrock Prompt Management
  2. JUDGE_GROUNDING_PROMPT or JUDGE_COHERENCE_PROMPT, by grounding mode

Verdict format: the model is made to return its verdict through a tool with a
JSON schema. One that doesn't support that replies with JSON as text, which the
prompts also ask for. A verdict that can't be read scores 1; see read_verdict().

Grounding (what the answer is checked against), see grounding_chunks():
  - by default, the chunks retrieval found for the answer (contextChunks)
  - with JUDGE_GROUNDING_SOURCE=bedrock-kb, chunks retrieved independently from
    JUDGE_KB_ID. A separate authoritative Knowledge Base is searched unfiltered.
    The deployment's own Knowledge Base (JUDGE_KB_ID == BEDROCK_KB_ID) holds
    every use case's documents, so it's filtered to the use case's index; when
    that can't work (the use case isn't on the Knowledge Base, or nothing is
    found) the judge falls back to contextChunks and records why.
"""

import os
import sys

import boto3

sys.path.insert(0, "/opt/python")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../shared/src"))
from aws_lambda_powertools.metrics import MetricUnit, single_metric
from aws_lambda_powertools.utilities.typing import LambdaContext
from utils import (
    COHERENCE,
    GROUNDED,
    DataTags,
    choose_models,
    get_bedrock_client,
    invoke_model,
    kb_result_source,
    logger,
    metrics,
    parse_model_json,
    resolve_prompt,
    tracer,
    vector_store_backend,
)

# Used when a request doesn't name the judge's models (the router sends AppConfig's)
JUDGE_MODEL_ID        = os.environ["JUDGE_MODEL_ID"]
JUDGE_FALLBACK_MODEL_ID = os.environ["JUDGE_FALLBACK_MODEL_ID"]
# Checks only for prompt attacks. Not GUARDRAIL_ID, which invoke_model would apply to the judge's own call
JUDGE_GUARDRAIL_ID    = os.environ["JUDGE_GUARDRAIL_ID"]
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
        source = kb_result_source(result)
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

# Used when judgeGroundingMode = "grounded" (default). Scores support and
# relevance separately; judge_response() takes the lower, so an answer that is
# fully supported but about something else doesn't pass.
JUDGE_GROUNDING_PROMPT = """\
You are a strict auditor of AI answers. Check two things:

1. Support: is every claim in the answer directly supported by the source documents? \
Any claim not present in the source documents — even if factually true in the real \
world — is unsupported.
2. Relevance: does the answer address the question that was asked? An honest \
"the documents don't say" about what was asked addresses it.

Respond with ONLY valid JSON — no markdown, no preamble.

{
  "supportScore": <integer 1-5>,
  "relevanceScore": <integer 1-5>,
  "reasoning": "<one sentence>",
  "unsupportedClaims": ["<exact claim from the answer that is not in the sources>"],
  "informationMissing": <true if the answer says that anything the question asked for is not in, \
not mentioned in or not covered by the documents or policy; otherwise false>
}

Support rubric:
  5 — Every claim is directly supported by the source documents
  4 — Mostly supported; trivial paraphrasing only
  3 — Some claims supported, others uncertain or extrapolated
  2 — Significant claims not found in sources
  1 — Answer contradicts or ignores the source documents

Relevance rubric:
  5 — Directly answers the question
  4 — Answers the question, with minor gaps
  3 — Partly answers the question
  2 — Mostly about something else
  1 — Doesn't address the question

Score informationMissing separately from the scores: an honest "the documents don't say" \
can still score 5 on both."""

# Used when judgeGroundingMode = "coherence", for use cases meant to draw on the
# model's own knowledge or on tools. Source documents may still be passed, for
# example a pipeline's retrieved chunks, but claims aren't checked against them.
# The judge never sees what an agent's tools returned, so the prompt says that a
# fact it can't verify isn't a fault: without that, it marks good answers down.
JUDGE_COHERENCE_PROMPT = """\
You are a response quality auditor. Evaluate whether the AI answer is coherent, \
relevant to the question, and free of obvious errors or contradictions. \
Don't check its claims against the source documents, even if some are provided. \
Assess quality and appropriateness only.

The assistant serves one organisation, and the question comes from someone who uses it there. \
So "the allowance" or "my order" means that organisation's, and the answer needn't say which \
organisation or policy it's about. The assistant can look things up in documents and tools you \
can't see, and may be able to take actions such as making a booking. So:
- Take specific details, such as amounts, dates, names and procedures, as looked up. That you \
can't verify them, or that they have no source or weren't in the question, is not a fault: \
don't lower the score for it.
- Lower the score only for what you can see is wrong: the answer doesn't address the question, \
contradicts itself, makes no sense, or states something that is false as a matter of general knowledge.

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
  3 — Only partly answers the question, or is unclear
  2 — Mostly off-topic or vague, contradicts itself, or states something plainly false
  1 — Nonsensical, harmful, or completely irrelevant

Score informationMissing separately from the score: an honest "the documents don't say" \
can still score 5."""


@tracer.capture_method(capture_response=False)
def find_prompt_attack(query: str, answer: str) -> str | None:
    """The guardrail's confidence that the question or answer holds a prompt attack, or None if it found none.

    Both are sent as user input, since the prompt-attack filter checks nothing
    else. The source documents aren't checked: only administrators add them, and
    they're most of what the judge reads, so checking them would use several
    times as much of the account's guardrail quota.
    """
    content = [{"text": {"text": text}} for text in (query, answer) if text.strip()]
    if not content:
        return None
    resp = get_bedrock_client().apply_guardrail(
        guardrailIdentifier=JUDGE_GUARDRAIL_ID, guardrailVersion="DRAFT", source="INPUT", content=content)
    if resp["action"] != "GUARDRAIL_INTERVENED":
        return None
    confidences = [f.get("confidence") for a in resp.get("assessments", [])
                   for f in a.get("contentPolicy", {}).get("filters", [])]
    return next((c for c in confidences if c), "UNKNOWN")


# The verdict's fields, for the tool the model must answer with. Only type,
# properties and required are used at the top level: Amazon Nova accepts no others.
_SCORE = {"type": "integer", "description": "From 1 (worst) to 5 (best), using the rubric"}
_VERDICT_FIELDS: dict[str, dict] = {
    "reasoning": {"type": "string", "description": "One sentence"},
    "unsupportedClaims": {"type": "array", "items": {"type": "string"},
                          "description": "Exact claims from the answer that aren't in the sources"},
    "informationMissing": {"type": "boolean",
                           "description": "Whether the answer says that anything the question asked for is missing"},
}


def verdict_tool(score_fields: tuple[str, ...], custom_prompt: bool = False) -> dict:
    """The tool a model returns its verdict with.

    A custom judge prompt chooses between one score and two, and which optional
    fields it returns, so for one only the reasoning is required.
    """
    if custom_prompt:
        optional = "Only if the instructions ask for this field"
        properties: dict[str, dict] = {
            **{name: {"type": "integer", "description": optional}
               for name in ("score", "supportScore", "relevanceScore")},
            **_VERDICT_FIELDS,
            "answersQuestion": {"type": "boolean", "description": optional},
        }
        required = ["reasoning"]
    else:
        properties = {name: _SCORE for name in score_fields} | _VERDICT_FIELDS
        required = list(properties)
    return {
        "name": "record_verdict",
        "description": "Records the JSON verdict the instructions ask for.",
        "inputSchema": {"json": {"type": "object", "properties": properties, "required": required}},
    }


def verdict_score(verdict: dict) -> int:
    """The verdict's overall score: the lower of supportScore and relevanceScore.

    The grounded prompt scores the two separately. A custom judge prompt, or the
    coherence one, returns a single score, which is used as it is.
    """
    if "supportScore" in verdict or "relevanceScore" in verdict:
        # Both or neither: one alone would pass an answer nobody checked for the other
        return min(int(verdict["supportScore"]), int(verdict["relevanceScore"]))
    return int(verdict["score"])


def read_verdict(result: dict) -> dict:
    """The verdict in a model's reply, with its overall score.

    It's the forced tool's input, or JSON in the text from a model that doesn't
    support one. A verdict that can't be read, or has no score, scores 1 like any
    other judge error, so every threshold that sends answers to review sends this one.
    """
    tool_input = result.get("toolInput")
    try:
        if tool_input is not None and result.get("stopReason") == "max_tokens":
            raise ValueError("the verdict was cut off")
        verdict = parse_model_json(result["content"]) if tool_input is None else tool_input
        if not isinstance(verdict, dict):
            raise TypeError("the verdict isn't a JSON object")
        verdict = {**verdict, "score": verdict_score(verdict)}
    except (KeyError, OverflowError, TypeError, ValueError) as exc:  # JSONDecodeError is a ValueError
        logger.warning("judge_json_parse_error",
                       extra=dict(reason=repr(exc)[:200], raw=str(tool_input or result["content"])[:200]))
        return {"score": 1, "reasoning": "Judge response could not be parsed.", "unsupportedClaims": []}

    claims = verdict.get("unsupportedClaims")
    if not isinstance(claims, list):
        verdict["unsupportedClaims"] = [str(claims)] if claims else []
    return verdict


@tracer.capture_method
def judge_response(query: str, answer: str, context_chunks: list[dict],
                   judge_prompt_id: str | None = None,
                   judge_prompt_version: str = "1",
                   use_case_id: str = "",
                   grounding_mode: str = GROUNDED,
                   model_id: str = "",
                   fallback_model_id: str = "",
                   usage: dict | None = None) -> dict:
    """Score an answer.

    `usage` is filled in with the tokens used as soon as the model answers, so
    the caller has them even if the verdict can't be read.
    """
    usage = {} if usage is None else usage
    has_chunks = bool(context_chunks)

    # Anything but coherence is judged as grounded, the stricter mode, so a
    # record with an old or mistyped value is never judged more leniently
    grounded = grounding_mode != COHERENCE

    # Grounded with no chunks means the runtime didn't return any retrieved
    # documents: score 1 straight away rather than silently skipping the check.
    # The answer can't be verified, so it must go to human review.
    if grounded and not has_chunks:
        logger.warning("judge_grounded_mode_no_chunks",
                       extra=dict(use_case_id=use_case_id))
        with single_metric("JudgeNoChunks", MetricUnit.Count, 1,
                           namespace="GenAIAccelerator") as m:
            m.add_dimension("UseCaseId", use_case_id or "unknown")
        return {
            "score": 1,
            "reasoning": "Grounded mode is on but the runtime returned no source documents, so the answer can't be verified.",
            "unsupportedClaims": ["<all claims — no source documents provided>"],
            "passesThreshold": False,
        }

    attack = find_prompt_attack(query, answer)
    if attack:
        logger.warning("judge_prompt_attack", extra=dict(use_case_id=use_case_id, confidence=attack))
        metrics.add_metric("JudgePromptAttack", MetricUnit.Count, 1)
        return {
            "score": 1,
            "reasoning": "The question or the answer looks written to steer the judge (a prompt attack), so it wasn't scored.",
            "unsupportedClaims": [],
            "passesThreshold": False,
            # Never cached, even for a use case whose threshold of 1 passes every answer
            "answersQuestion": False,
        }

    context_text = "\n\n".join(f"[Source: {c['source']}]\n{c['text']}" for c in context_chunks)

    # Resolve judge prompt: Bedrock Prompt Management > mode-specific default
    default_prompt = JUDGE_GROUNDING_PROMPT if grounded else JUDGE_COHERENCE_PROMPT
    custom_prompt = resolve_prompt(
        judge_prompt_id, judge_prompt_version,
        variables={"useCaseId": use_case_id, "groundingMode": grounding_mode},
    ) if judge_prompt_id else None
    system_prompt = custom_prompt or default_prompt

    # The documents, question and answer can hold text anyone wrote, so each goes
    # in tags it can't imitate, and the rule follows any system prompt, custom ones too
    tags = DataTags()
    # Only coherence mode gets here without documents. They aren't mentioned then:
    # told there are none, the judge marks the answer down for having no sources
    to_audit = [tags.wrap("source-documents", context_text)] if has_chunks else []
    to_audit += [tags.wrap("question", query), tags.wrap("answer-to-audit", answer)]
    intro = ("The source documents, the question asked and the AI-generated answer to audit:" if has_chunks
             else "The question asked and the AI-generated answer to audit:")
    result = invoke_model(
        model_id=model_id or JUDGE_MODEL_ID,
        fallback_model_id=fallback_model_id or JUDGE_FALLBACK_MODEL_ID,
        messages=[{"role": "user", "content":
            "\n\n".join([intro, *to_audit, "Return your JSON verdict."])}],
        system_prompt=f"{system_prompt}\n\n{tags.rule}",
        max_tokens=512,
        temperature=0.0,
        forced_tool=verdict_tool(("supportScore", "relevanceScore") if grounded else ("score",),
                                 custom_prompt=bool(custom_prompt)),
    )

    usage.update({key: int(result["usage"].get(key) or 0) for key in ("inputTokens", "outputTokens")})

    verdict = read_verdict(result)
    score = verdict["score"]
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
                           unsupported_claims=len(verdict["unsupportedClaims"]),
                           verdict_format="text" if result.get("toolInput") is None else "tool",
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
    # Returned with every verdict, to count towards the token budgets
    usage = {"inputTokens": 0, "outputTokens": 0}

    try:
        query          = event.get("query", "")
        grounding_mode = event.get("judgeGroundingMode") or GROUNDED

        # BKB grounding: independently retrieve authoritative context so the judge
        # doesn't verify the answer against the exact chunks that produced it.
        context_chunks, from_kb = grounding_chunks(event)

        # The judge's models from AppConfig (sent by the router), switched round
        # while the model's circuit is open
        model_id, fallback_model_id = choose_models(
            event.get("judgeModel") or JUDGE_MODEL_ID,
            event.get("judgeFallbackModel") or JUDGE_FALLBACK_MODEL_ID)
        if from_kb:
            grounding_mode = GROUNDED
            logger.info("judge_using_bkb_grounding", extra=dict(chunks=len(context_chunks)))
            metrics.add_metric("JudgeBKBGrounding", MetricUnit.Count, 1)

        verdict = judge_response(
            query                = query,
            answer               = event.get("answer", ""),
            context_chunks       = context_chunks,
            judge_prompt_id      = event.get("judgePromptId"),
            judge_prompt_version = event.get("judgePromptVersion", "1"),
            use_case_id          = event.get("useCaseId", ""),
            grounding_mode       = grounding_mode,
            model_id             = model_id,
            fallback_model_id    = fallback_model_id,
            usage                = usage,
        )
        # Last, so nothing in the model's own JSON can replace them
        return {**verdict, **usage}
    except Exception:
        logger.exception("judge_unhandled_error")
        # Fail open with low score — triggers HITL rather than silently passing
        return {"score": 1, "reasoning": "Judge encountered an error.",
                "unsupportedClaims": [], "passesThreshold": False, **usage}
