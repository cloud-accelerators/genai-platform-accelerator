"""
Strands agent entry point for Amazon Bedrock AgentCore Runtime.

Runs as an HTTP container (FastAPI + uvicorn). AgentCore Runtime calls
POST /invocations with the standard Accelerator runtime contract and expects
the same response shape as Lambda-based runtimes.

Input (POST /invocations):
  requestId, query, userId, useCaseId, useCaseConfig, activeModel,
  guardrailId, ragTopK, maxTokens, conversationHistory, longTermMemories,
  enableStreaming, sessionId

Output:
  { answer, sources, chunks, steps, inputTokens, outputTokens, error? }

MCP servers:
  Set MCP_SERVERS to a JSON array of server configs before starting the container:
    [{"name": "my-server", "url": "https://mcp.example.com/sse",
      "headers": {"Authorization": "${MCP_API_KEY}"}}]
  Header values of the form ${ENV_VAR} are expanded from the container environment
  at startup — use this to keep secrets out of config.
  All servers are connected once at startup and their tools are made available to
  every agent invocation.  If a server fails to connect the container still starts;
  that server's tools are simply absent and the error is logged.
"""
import json
import logging
import os
import re
from contextlib import asynccontextmanager

import boto3
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from mcp.client.sse import sse_client
from strands import Agent, tool
from strands.models.bedrock import BedrockModel
from strands.tools.mcp import MCPClient

logger = logging.getLogger(__name__)

_lambda_client = boto3.client("lambda")

# MCP state — populated once at container startup, shared across all requests
_mcp_tools: list = []
_active_mcp_clients: list[MCPClient] = []


# ── MCP helpers ───────────────────────────────────────────────────────────────

def _parse_mcp_servers() -> list[dict]:
    raw = os.environ.get("MCP_SERVERS", "[]")
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        logger.error("mcp_servers_json_invalid", extra={"raw": raw[:200]})
        return []


def _resolve_headers(headers: dict) -> dict:
    """Expand ${ENV_VAR} references in header values so secrets stay out of config."""
    resolved = {}
    for key, value in headers.items():
        match = re.fullmatch(r"\$\{(\w+)\}", str(value))
        resolved[key] = os.environ.get(match.group(1), "") if match else value
    return resolved


def _connect_mcp_servers() -> None:
    for srv in _parse_mcp_servers():
        name = srv.get("name", srv.get("url", "unknown"))
        try:
            url = srv["url"]
            headers = _resolve_headers(srv.get("headers", {}))
            client = MCPClient(lambda u=url, h=headers: sse_client(u, headers=h))
            client.__enter__()
            tools = client.list_tools_sync()
            _active_mcp_clients.append(client)
            _mcp_tools.extend(tools)
            logger.info("mcp_server_connected",
                        extra={"server": name, "tool_count": len(tools)})
        except Exception:
            logger.exception("mcp_server_connection_failed", extra={"server": name})


def _disconnect_mcp_servers() -> None:
    for client in _active_mcp_clients:
        try:
            client.__exit__(None, None, None)
        except Exception:
            pass


# ── FastAPI app ───────────────────────────────────────────────────────────────

@asynccontextmanager
async def lifespan(app: FastAPI):
    _connect_mcp_servers()
    yield
    _disconnect_mcp_servers()


@tool
def search_knowledge_base(query: str, top_k: int = 5,
                           index_name: str = "accelerator-knowledge") -> str:
    """Search the enterprise knowledge base for relevant document chunks."""
    resp = _lambda_client.invoke(
        FunctionName=os.environ.get("INBOUND_RAG_FN", "accelerator-inbound-rag"),
        Payload=json.dumps({"query": query, "topK": top_k,
                            "indexName": index_name}).encode(),
    )
    result = json.loads(resp["Payload"].read())
    chunks = result.get("chunks", [])
    return (
        "\n\n".join(f"[Source: {c['source']}]\n{c['text']}" for c in chunks)
        or "No relevant documents found."
    )


def _system_prompt(use_case_cfg: dict, long_term_memories: list[str]) -> str:
    base = use_case_cfg.get(
        "systemPrompt",
        "You are a trusted enterprise AI assistant. "
        "Use the search_knowledge_base tool to find relevant information. "
        "Always cite your sources. "
        "If the answer is not in the knowledge base, say so clearly.",
    )
    if long_term_memories:
        memory_block = "\n".join(f"- {m}" for m in long_term_memories)
        return f"{base}\n\nContext from previous interactions with this user:\n{memory_block}"
    return base


app = FastAPI(lifespan=lifespan)


@app.post("/invocations")
async def invocations(request: Request) -> JSONResponse:
    try:
        event = await request.json()

        query              = event.get("query", "")
        model_id           = event.get("activeModel") or os.environ["BEDROCK_MODEL_ID"]
        guardrail_id       = event.get("guardrailId", "")
        use_case_cfg       = event.get("useCaseConfig", {})
        long_term_memories = event.get("longTermMemories", [])

        model_kwargs: dict = {}
        if guardrail_id:
            model_kwargs["guardrail_config"] = {
                "guardrailIdentifier": guardrail_id,
                "guardrailVersion": "DRAFT",
            }

        agent = Agent(
            model=BedrockModel(model_id=model_id, **model_kwargs),
            tools=[search_knowledge_base, *_mcp_tools],
            system_prompt=_system_prompt(use_case_cfg, long_term_memories),
        )

        result = agent(query)
        result_str = str(result)

        # Extract sources from tool call outputs recorded in agent metrics
        sources: list[str] = []
        try:
            for tool_call in getattr(result, "metrics", {}).get("toolUse", []):
                output = json.loads(tool_call.get("output", "{}"))
                for chunk in output.get("chunks", []):
                    if chunk.get("source"):
                        sources.append(chunk["source"])
            sources = list(dict.fromkeys(sources))  # deduplicate, preserve order
        except Exception:
            pass

        usage = getattr(result, "metrics", {})
        return JSONResponse(content={
            "answer":       result_str,
            "sources":      sources,
            "chunks":       [],
            "steps":        [],
            "inputTokens":  usage.get("inputTokens",  0),
            "outputTokens": usage.get("outputTokens", 0),
        })

    except Exception as exc:
        logger.exception("strands_agentcore_invocation_error")
        return JSONResponse(
            status_code=500,
            content={"error": str(exc), "answer": "", "sources": [], "chunks": []},
        )


@app.get("/ping")
def ping() -> dict:
    return {"status": "healthy"}


if __name__ == "__main__":
    # must bind all interfaces inside the container
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8080")),  # nosec B104
                log_level="info")
