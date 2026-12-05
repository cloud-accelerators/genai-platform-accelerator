"""
Inbound RAG Lambda — kNN semantic search via the configured vector store backend.

Supports: s3vectors (default) | opensearch | bedrock-kb — the event's vectorStoreBackend
(the use case's, sent by simple-rag) or else the deployment's VECTOR_STORE_BACKEND.

bedrock-kb mode delegates retrieval entirely to Amazon Bedrock Knowledge Bases via
the bedrock-agent-runtime:Retrieve API. BKB handles its own embedding and kNN search;
no local embedding call is made. One Knowledge Base serves every use case, so
results are filtered on the indexName metadata the ingestion Lambda writes beside
each document, the same scoping an index gives the other backends.
"""

import os
import sys

import boto3

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../shared/src"))
from aws_lambda_powertools.metrics import MetricUnit
from aws_lambda_powertools.utilities.typing import LambdaContext
from utils import REVIEWED_ANSWER, get_embedding, get_vector_store, logger, metrics, tracer

BEDROCK_KB_ID = os.environ.get("BEDROCK_KB_ID", "")

_bedrock_agent_runtime = None


def _get_bedrock_agent_runtime():
    global _bedrock_agent_runtime
    if _bedrock_agent_runtime is None:
        _bedrock_agent_runtime = boto3.client("bedrock-agent-runtime")
    return _bedrock_agent_runtime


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
        loc    = result.get("location", {})
        source = (loc.get("s3Location", {}).get("uri", "")
                  or loc.get("webLocation", {}).get("url", "")
                  or "bedrock-kb")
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

    if not query:
        return {"chunks": [], "sources": []}
    if not index_name:
        # Every caller passes its use case's index; there's no shared one to fall back to
        logger.error("rag_request_without_index")
        return {"chunks": [], "sources": [], "error": "indexName is required"}

    try:
        chunks, sources = retrieve_chunks(query, top_k, index_name, backend)
        return {"chunks": chunks, "sources": sources}
    except Exception:
        logger.exception("rag_retrieval_error")
        metrics.add_metric("RAGErrors", MetricUnit.Count, 1)
        return {"chunks": [], "sources": [], "error": "Retrieval failed"}
