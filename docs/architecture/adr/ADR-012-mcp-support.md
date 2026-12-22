# ADR-012: MCP Support in Strands Runtime

**Date:** 15 Sep 2026  
**Status:** Accepted  
**Deciders:** Platform Engineering  
**Requirement:** FR-4 in the [requirements](../../requirements.md)

---

## Context

The Model Context Protocol (MCP) is an open standard for connecting AI agents to external tools and data sources. The Strands SDK has native MCP support via `strands.tools.mcp.MCPClient`, which abstracts the protocol so any MCP-compatible server's tools are automatically available to a Strands agent without writing custom Lambda adapters for each integration.

The Accelerator has four runtimes. Only one is a natural fit for MCP:

| Runtime | Tool loop | MCP viability |
|---|---|---|
| `bedrock-agent` | Bedrock Agent Action Groups | Indirect only — would need a Lambda wrapper per MCP server; no protocol benefit |
| `pipeline` | No loop — sequential step executor | Not applicable — delegates to each step's runtime |
| `simple-rag` | None — single Converse API call | Not applicable — no agent loop |
| `strands` | Strands SDK agent loop | **Native** — SDK handles MCP protocol, tools surface identically to Lambda-backed tools |

## Decision

Add MCP server support **to the Strands AgentCore Runtime container only** (`agentcore_handler.py`).

- MCP servers are configured via a `MCP_SERVERS` environment variable (JSON array) set in CDK config (`mcpServers` field in `AcceleratorConfig`).
- Servers are connected **once at container startup** via FastAPI lifespan — persistent connections, zero per-request connection overhead. **Update (24 Nov 2026):** each server's tools are also re-read every 5 minutes (every 30 seconds while it has none), as the Gateway's are, and a broken connection is reopened on the next try, so a server that was down at startup, or adds tools, reaches agents without a restart.
- Each server's tools are merged with the built-in `search_knowledge_base` tool and injected into every agent invocation. **Update (17 Nov 2026):** each agent now gets only the servers its use case's `allowedTools` names ([ADR-023](ADR-023-roles-and-use-case-access.md), FR-115).
- If a server fails to connect at startup the container still starts; that server's tools are absent and the failure is logged. This avoids hard dependencies on MCP infrastructure availability.
- Header values of the form `${ENV_VAR}` are resolved from the container environment so secrets never appear in `env.<env>.json`. **Update (24 Nov 2026):** replaced. Nothing could set the container's environment from config, so a deployer had to edit `orchestration.ts`, and the value then sat in the Runtime's configuration. A header value is now `{ "secret": "<name or ARN>" }`, read from Secrets Manager each time the container connects, and Orchestration lets the runtime role read only the secrets named in `mcpServers`.
- **Update (24 Nov 2026):** servers are connected over **streamable HTTP** by default, MCP's transport since 2025, with SSE kept as `"transport": "sse"` for older servers. Most new servers no longer offer SSE, and streamable HTTP in its stateless form runs on a plain Lambda, as the ExampleTools stack's mock server shows ([connecting an MCP server](../../guides/connecting-an-mcp-server.md)).

## Alternatives considered

**Per-request MCP connection** — clean isolation but connection overhead on every query (TCP handshake + capability negotiation). Rejected: container instances are long-lived; persistent connections are the right model.

**Adding MCP to simple-rag** — would require bolting on a full tool-use loop, effectively re-implementing the Strands runtime. Rejected: use the strands runtime if tools are needed.

**Lambda wrappers for Bedrock Agent Action Groups** — possible but loses the direct MCP benefit and adds a Lambda per integration. Rejected: use the strands runtime for tool-heavy workflows.

## Configuration

In `infra/config/env.<env>.json`:

```json
"mcpServers": [
  {
    "name": "internal-data-api",
    "url": "https://data-api.internal.example.com/mcp",
    "headers": {
      "x-api-key": { "secret": "internal-data-api-key" }
    }
  }
]
```

Every field is described in [MCP servers](../../configuration.md#mcp-servers).

## Consequences

- The Strands container gains access to any MCP-compatible tool server without writing Lambda adapters.
- `mcp>=1.0.0` and `httpx>=0.27.0` are added to the container `requirements.txt`. Both are lightweight and pulled in transitively by `strands-agents` anyway.
- All three runtimes remain independently deployable; MCP config only affects containers that have `MCP_SERVERS` set.
- Operators adding MCP servers should ensure those servers are reachable from within the VPC subnets the AgentCore Runtime uses.
