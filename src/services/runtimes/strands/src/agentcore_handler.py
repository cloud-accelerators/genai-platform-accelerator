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
  { answer, sources, chunks, steps, inputTokens, outputTokens, guardrailIntervened, error? }

MCP servers:
  Set MCP_SERVERS to a JSON array of server configs before starting the container:
    [{"name": "my-server", "url": "https://mcp.example.com/sse",
      "headers": {"Authorization": "${MCP_API_KEY}"}}]
  Header values of the form ${ENV_VAR} are expanded from the container environment
  at startup — use this to keep secrets out of config.
  All servers are connected once at startup and their tools are made available to
  every agent invocation.  If a server fails to connect the container still starts;
  that server's tools are simply absent and the error is logged.

AgentCore Gateway:
  Set AGENTCORE_GATEWAY_ID to connect to that Gateway's MCP endpoint as well, signing
  each request with the runtime role (SigV4), so the Gateway must use IAM inbound
  authorization. Its tools are added alongside the MCP servers'. The tool list is
  read at startup and again when an agent runs: every 30 seconds while there are no
  tools (the Gateway or its targets may still be starting), and every 5 minutes after,
  so tools added to the Gateway reach agents without a restart.
"""
import json
import logging
import os
import re
import time
from contextlib import asynccontextmanager

import boto3
import httpx2
import uvicorn
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from mcp.client.sse import sse_client
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client
from strands import Agent, tool
from strands.models.bedrock import BedrockModel
from strands.tools.mcp import MCPClient

# Uvicorn configures only its own loggers; without this, this module's info
# messages (such as gateway_connected) never reach the Runtime's log
logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"),
                    format="%(levelname)s %(name)s: %(message)s")
logger = logging.getLogger(__name__)

_lambda_client = boto3.client("lambda")

# MCP state — populated once at container startup, shared across all requests
_mcp_tools: list = []
_active_mcp_clients: list[MCPClient] = []

# Gateway state — the session and its tools, re-read while agents run (_gateway_tools)
_GATEWAY_REFRESH_SECONDS = 300
_GATEWAY_RETRY_SECONDS = 30
_gateway: dict = {"client": None, "tools": [], "listed_at": None}


# ── MCP helpers ───────────────────────────────────────────────────────────────

def _parse_mcp_servers() -> list[dict]:
    raw = os.environ.get("MCP_SERVERS", "[]")
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        logger.error("mcp_servers_json_invalid raw=%s", raw[:200])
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
            logger.info("mcp_server_connected server=%s tool_count=%d", name, len(tools))
        except Exception:
            logger.exception("mcp_server_connection_failed server=%s", name)


# The service name AgentCore Gateway expects in a SigV4 signature
_GATEWAY_SIGNING_SERVICE = "bedrock-agentcore"


class _GatewaySigV4(httpx2.Auth):
    """Signs each request to an AgentCore Gateway with the runtime role's credentials."""

    requires_request_body = True

    def __init__(self, region: str):
        self._region = region
        self._session = boto3.Session()

    def auth_flow(self, request):
        credentials = self._session.get_credentials().get_frozen_credentials()
        signed = AWSRequest(method=request.method, url=str(request.url), data=request.content,
                            headers={"Content-Type": request.headers.get("Content-Type", "")})
        SigV4Auth(credentials, _GATEWAY_SIGNING_SERVICE, self._region).add_auth(signed)
        for name in ("Authorization", "X-Amz-Date", "X-Amz-Security-Token"):
            if name in signed.headers:
                request.headers[name] = signed.headers[name]
        yield request


def _gateway_url(gateway_id: str, region: str) -> str:
    return f"https://{gateway_id}.gateway.bedrock-agentcore.{region}.amazonaws.com/mcp"


def _list_all_tools(client: MCPClient) -> list:
    """Every tool the server offers, following pagination (a Gateway can have many)."""
    tools, token = [], None
    while True:
        page = client.list_tools_sync(pagination_token=token)
        tools.extend(page)
        token = getattr(page, "pagination_token", None)
        if not token:
            return tools


def _refresh_gateway_tools() -> None:
    """Read the Gateway's tools, connecting first if there's no session.

    A failure is logged and leaves the agent without the Gateway's tools until the
    next try; a broken session is dropped so the next try reconnects.
    """
    gateway_id = os.environ.get("AGENTCORE_GATEWAY_ID", "")
    if not gateway_id:
        return
    region = os.environ.get("AWS_REGION", "eu-west-1")
    url = _gateway_url(gateway_id, region)
    try:
        if _gateway["client"] is None:
            client = MCPClient(lambda: streamable_http_client(
                url, http_client=create_mcp_http_client(auth=_GatewaySigV4(region))))
            client.__enter__()
            _gateway["client"] = client
        _gateway["tools"] = _list_all_tools(_gateway["client"])
        logger.info("gateway_connected gateway_id=%s tool_count=%d tools=%s", gateway_id, len(_gateway["tools"]),
                    ",".join(sorted(str(getattr(t, "tool_name", "?")) for t in _gateway["tools"])))
    except Exception:
        logger.exception("gateway_connection_failed gateway_id=%s", gateway_id)
        _close_gateway()
    finally:
        _gateway["listed_at"] = time.monotonic()


def _connect_gateway() -> None:
    """Read the Gateway's tools at startup; agents read them again later."""
    _refresh_gateway_tools()


def _gateway_tools() -> list:
    """The Gateway's tools, re-read when they're due: soon while there are none, else every 5 minutes."""
    if not os.environ.get("AGENTCORE_GATEWAY_ID"):
        return []
    wait = _GATEWAY_REFRESH_SECONDS if _gateway["tools"] else _GATEWAY_RETRY_SECONDS
    if _gateway["listed_at"] is None or time.monotonic() - _gateway["listed_at"] >= wait:
        _refresh_gateway_tools()
    return _gateway["tools"]


def _close_gateway() -> None:
    client, _gateway["client"] = _gateway["client"], None
    if client is not None:
        try:
            client.__exit__(None, None, None)
        except Exception:
            pass


def _disconnect_mcp_servers() -> None:
    for client in _active_mcp_clients:
        try:
            client.__exit__(None, None, None)
        except Exception:
            pass
    _close_gateway()


# ── FastAPI app ───────────────────────────────────────────────────────────────

@asynccontextmanager
async def lifespan(app: FastAPI):
    _connect_mcp_servers()
    _connect_gateway()
    yield
    _disconnect_mcp_servers()


DEFAULT_INDEX = os.environ.get("DEFAULT_INDEX", "accelerator-knowledge")


def _search_tool(use_case_cfg: dict, retrieved: list[dict]):
    """A search tool scoped to this request's use case.

    It searches the use case's own index and backend, and collects every chunk
    it returns in `retrieved`, which the response sends back for LLM-as-Judge.
    """
    # Same rule as knowledge_index() in the shared utils, which this container doesn't have
    use_case_id = use_case_cfg.get("useCaseId")
    index_name = (use_case_cfg.get("knowledgeIndexName")
                  or (use_case_id if use_case_id and use_case_id != "default" else DEFAULT_INDEX))
    backend    = use_case_cfg.get("vectorStoreBackend")

    @tool
    def search_knowledge_base(query: str, top_k: int = 5) -> str:
        """Search the enterprise knowledge base for relevant document chunks."""
        payload = {"query": query, "topK": top_k, "indexName": index_name}
        if backend:
            payload["vectorStoreBackend"] = backend
        resp = _lambda_client.invoke(
            FunctionName=os.environ["INBOUND_RAG_FN"],
            Payload=json.dumps(payload).encode(),
        )
        chunks = json.loads(resp["Payload"].read()).get("chunks", [])
        retrieved.extend(chunks)
        return (
            "\n\n".join(f"[Source: {c['source']}]\n{c['text']}" for c in chunks)
            or "No relevant documents found."
        )

    return search_knowledge_base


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
        return (f"{base}\n\nWhat earlier conversations show about this user and how they like answers. "
                "Use it to shape your answer, not as a source of facts: always search the knowledge base "
                f"for the answer itself.\n{memory_block}")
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
            model_kwargs["guardrail_id"] = guardrail_id
            model_kwargs["guardrail_version"] = "DRAFT"

        retrieved: list[dict] = []
        agent = Agent(
            model=BedrockModel(model_id=model_id, **model_kwargs),
            tools=[_search_tool(use_case_cfg, retrieved), *_mcp_tools, *_gateway_tools()],
            system_prompt=_system_prompt(use_case_cfg, long_term_memories),
        )

        result = agent(query)

        sources = list(dict.fromkeys(c["source"] for c in retrieved if c.get("source")))
        usage = getattr(result.metrics, "accumulated_usage", None) or {}
        return JSONResponse(content={
            "answer":       str(result),
            "sources":      sources,
            "chunks":       retrieved,  # for LLM-as-Judge grounding
            "steps":        [],
            "inputTokens":  int(usage.get("inputTokens", 0)),
            "outputTokens": int(usage.get("outputTokens", 0)),
            "guardrailIntervened": result.stop_reason == "guardrail_intervened",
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
