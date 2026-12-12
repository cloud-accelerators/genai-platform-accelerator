"""
Inbound RAG Lambda — kNN semantic search via the configured vector store backend.

Supports: s3vectors (default) | opensearch | bedrock-kb — the event's vectorStoreBackend
(the use case's, sent by simple-rag) or else the deployment's VECTOR_STORE_BACKEND.

bedrock-kb mode delegates retrieval entirely to Amazon Bedrock Knowledge Bases via
the bedrock-agent-runtime:Retrieve API. BKB handles its own embedding and kNN search;
no local embedding call is made. One Knowledge Base serves every use case, so
results are filtered on the indexName metadata the ingestion Lambda writes beside
each document, the same scoping an index gives the other backends.

With a rerank model set (RERANK_MODEL_ID, called in RERANK_REGION), every backend
fetches more passages than topK, a Bedrock rerank model reorders them against the
question, and the best topK are kept, each scored by the rerank model (ADR-027).
A use case turns this off with enableReranking: false, which its runtime sends in the event.
If reranking fails, the passages keep their search order.
"""

import os
import sys
import time

import boto3

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../shared/src"))
from aws_lambda_powertools.metrics import MetricUnit
from aws_lambda_powertools.utilities.typing import LambdaContext
from utils import REVIEWED_ANSWER, get_embedding, get_vector_store, kb_result_source, logger, metrics, tracer

BEDROCK_KB_ID = os.environ.get("BEDROCK_KB_ID", "")
# Unset (empty) means nothing is reranked
RERANK_MODEL_ID = os.environ["RERANK_MODEL_ID"]
RERANK_REGION   = os.environ["RERANK_REGION"]
# How many passages to fetch for each one kept when reranking, and the most one
# rerank call takes: 100 passages are billed as one query
RERANK_CANDIDATES_PER_RESULT = 4
RERANK_MAX_CANDIDATES        = 100

_bedrock_agent_runtime = None
_rerank_client         = None


def _get_bedrock_agent_runtime():
    global _bedrock_agent_runtime
    if _bedrock_agent_runtime is None:
        _bedrock_agent_runtime = boto3.client("bedrock-agent-runtime")
    return _bedrock_agent_runtime


def _get_rerank_client():
    # Its own client: the rerank Region can differ from the Lambda's
    global _rerank_client
    if _rerank_client is None:
        _rerank_client = boto3.client("bedrock-agent-runtime", region_name=RERANK_REGION)
    return _rerank_client


def _sources(chunks: list[dict]) -> list[str]:
    """Each chunk's source once, in the chunks' order."""
    return list(dict.fromkeys(c["source"] for c in chunks))


def _rerank_model_arn() -> str:
    partition = boto3.session.Session().get_partition_for_region(RERANK_REGION)
    return f"arn:{partition}:bedrock:{RERANK_REGION}::foundation-model/{RERANK_MODEL_ID}"


@tracer.capture_method
def rerank_chunks(query: str, chunks: list[dict], top_k: int) -> list[dict]:
    """The best `top_k` chunks by the rerank model, each scored by it.

    If the call fails, the first `top_k` in search order, so the question is still
    answered; the failure is logged and counted in RerankFailures.
    """
    if not chunks:
        return chunks
    started = time.monotonic()
    try:
        resp = _get_rerank_client().rerank(
            queries=[{"type": "TEXT", "textQuery": {"text": query}}],
            sources=[{"type": "INLINE", "inlineDocumentSource": {
                "type": "TEXT", "textDocument": {"text": c["text"]}}} for c in chunks],
            rerankingConfiguration={
                "type": "BEDROCK_RERANKING_MODEL",
                "bedrockRerankingConfiguration": {
                    "numberOfResults": min(top_k, len(chunks)),
                    "modelConfiguration": {"modelArn": _rerank_model_arn()},
                },
            },
        )
        reranked = [{**chunks[r["index"]], "score": r["relevanceScore"]} for r in resp["results"]]
    except Exception:
        logger.exception("rerank_failed", extra=dict(model_id=RERANK_MODEL_ID, region=RERANK_REGION))
        metrics.add_metric("RerankFailures", MetricUnit.Count, 1)
        return chunks[:top_k]
    elapsed_ms = (time.monotonic() - started) * 1000
    logger.info("rerank_complete", extra=dict(candidates=len(chunks), kept=len(reranked),
                                              latency_ms=round(elapsed_ms)))
    metrics.add_metric("RerankLatency", MetricUnit.Milliseconds, elapsed_ms)
    return reranked


@tracer.capture_method
def _retrieve_from_bkb(query: str, top_k: int, kb_id: str,
                       index_name: str) -> tuple[list[dict], list[str]]:
    client = _get_bedrock_agent_runtime()
    resp   = client.retrieve(
        knowledgeBaseId=kb_id,
        retrievalQuery={"text": query},
        retrievalConfiguration={
            "vectorSearchConfiguration": {
                "numberOfResults": top_k,
                "filter": {"equals": {"key": "indexName", "value": index_name}},
            }
        },
    )
    chunks, sources = [], []
    for result in resp.get("retrievalResults", []):
        text   = result.get("content", {}).get("text", "")
        source = kb_result_source(result)
        # A reviewer-approved answer the feedback loop saved for the Knowledge Base
        if "/corrections/correction-" in source:
            source = REVIEWED_ANSWER
        score  = result.get("score", 0.0)
        chunks.append({"text": text, "source": source, "score": score})
        if source not in sources:
            sources.append(source)

    logger.info("bkb_retrieval_complete",
                extra=dict(chunks_found=len(chunks), top_k=top_k, kb_id=kb_id))
    metrics.add_metric("RAGChunksRetrieved", MetricUnit.Count, len(chunks))
    return chunks, sources


@tracer.capture_method
def retrieve_chunks(query: str, top_k: int, index_name: str,
                    backend: str | None = None) -> tuple[list[dict], list[str]]:
    backend = backend or os.environ.get("VECTOR_STORE_BACKEND", "s3vectors")

    if backend == "bedrock-kb":
        kb_id = BEDROCK_KB_ID
        if not kb_id:
            raise ValueError("BEDROCK_KB_ID env var is required for the bedrock-kb backend")
        return _retrieve_from_bkb(query, top_k, kb_id, index_name)

    query_vector    = get_embedding(query)
    store           = get_vector_store(backend)
    chunks, sources = store.query(index_name, query_vector, top_k)

    logger.info("rag_retrieval_complete",
                extra=dict(chunks_found=len(chunks), top_k=top_k, backend=backend))
    metrics.add_metric("RAGChunksRetrieved", MetricUnit.Count, len(chunks))
    return chunks, sources


@tracer.capture_lambda_handler
@logger.inject_lambda_context
@metrics.log_metrics(capture_cold_start_metric=True)
def handler(event: dict, context: LambdaContext) -> dict:
    logger.append_keys(request_id=event.get("requestId", ""), use_case_id=event.get("useCaseId", ""))
    query      = event.get("query", "")
    top_k      = int(event.get("topK", os.environ.get("RAG_TOP_K", "5")))
    index_name = event.get("indexName")
    backend    = event.get("vectorStoreBackend")
    # A use case's runtime sends its rerank setting; one without it follows the deployment
    rerank     = bool(RERANK_MODEL_ID) and event.get("enableReranking") is not False

    if not query:
        return {"chunks": [], "sources": []}
    if not index_name:
        # Every caller passes its use case's index; there's no shared one to fall back to
        logger.error("rag_request_without_index")
        return {"chunks": [], "sources": [], "error": "indexName is required"}

    try:
        if not rerank:
            chunks, sources = retrieve_chunks(query, top_k, index_name, backend)
            return {"chunks": chunks, "sources": sources}
        candidates = min(max(top_k * RERANK_CANDIDATES_PER_RESULT, top_k), RERANK_MAX_CANDIDATES)
        chunks, _  = retrieve_chunks(query, candidates, index_name, backend)
        chunks     = rerank_chunks(query, chunks, top_k)
        return {"chunks": chunks, "sources": _sources(chunks)}
    except Exception:
        logger.exception("rag_retrieval_error")
        metrics.add_metric("RAGErrors", MetricUnit.Count, 1)
        return {"chunks": [], "sources": [], "error": "Retrieval failed"}
