# Amazon Bedrock AgentCore features

AgentCore is Amazon Bedrock's managed agent infrastructure layer. The Accelerator uses three features and deliberately omits two others.

| Feature | Accelerator status | Summary |
|---|---|---|
| **Runtime** | ✅ Included | Managed container runtime for Strands agents |
| **Memory** | ✅ Included | Long-term memory extraction across sessions |
| **Identity (WorkloadIdentity)** | ✅ Included | User-scoped agent invocations |
| **Gateway** | ⚙️ Pluggable (`agentcoreGatewayId`) | Managed MCP tool registry — alternative to `mcpServers[]` |
| **Code Interpreter** | ❌ Not included by default | Sandboxed Python execution — add per use case when needed |
| **Browser** | ❌ Not included by default | Managed headless browser — add when web access is required |

---

## What's included

### Runtime

Strands agents run as AgentCore Runtime containers, built by `cdk deploy` from `src/services/runtimes/strands` and pushed to the CDK bootstrap repository, tagged by their contents. The Runtime provides managed container lifecycle, auto-scaling, and session isolation. The Lambda adapter at [src/services/runtimes/strands/src/handler.py](../../src/services/runtimes/strands/src/handler.py) dispatches to either the Runtime container (preferred) or a named Lambda function (fallback before the image is built).

Runtime tracing is off by default; see [Enabling AgentCore tracing](../configuration.md#enabling-agentcore-tracing) to switch it on.

### Memory

The runtime router saves every turn, whatever the use case's runtime, as an event in AgentCore Memory, filed under the user and the session; the async post-processor does the same for agent and pipeline answers. In the background, a few minutes later, three extraction strategies distil memories from the events and file them under `/accelerator/users/{userId}/{sessionId}/<type>`, kept for 90 days. At the start of a new session the router retrieves the user's memories from all their sessions, under `/accelerator/users/{userId}/`, and passes them to the runtime:

| Strategy | What it captures | Use case |
|---|---|---|
| Summarisation | What happened in the session — decisions, topics covered | Avoids re-deriving context on follow-up sessions |
| User preferences | How the user likes information presented, their role, recurring concerns | Personalises future responses without the user repeating themselves |
| Semantic | Domain facts discovered during the session | Builds a persistent knowledge graph for the user across sessions |

```mermaid
flowchart TB
    Session["Session\nruntime router and async post-processor"]
    Turns[("DynamoDB\ngenai-accelerator-conversations\nraw turn content · short-term")]
    Extract["Memory extraction\nin the background, minutes after each turn"]

    subgraph strategies ["Three extraction strategies"]
        Sum["Summarisation\nWhat happened · decisions · topics covered"]
        Pref["User preferences\nPresentation style · role · recurring concerns"]
        Sem["Semantic\nDomain facts discovered during session"]
    end

    subgraph ns ["AgentCore Memory — 90-day TTL"]
        NS1["/accelerator/users/{userId}/{sessionId}/summaries"]
        NS2["/accelerator/users/{userId}/{sessionId}/preferences"]
        NS3["/accelerator/users/{userId}/{sessionId}/knowledge"]
    end

    Session <-->|"inject turn history into Converse API"| Turns
    Session --> Extract
    Extract --> Sum --> NS1
    Extract --> Pref --> NS2
    Extract --> Sem --> NS3
```

Memory complements the short-term conversation history in DynamoDB, which holds raw turn content for Bedrock Converse API injection. Memory extracts durable facts; DynamoDB holds verbatim turns.

Filing memories per session costs some consolidation: a preference stated in two sessions is kept twice, and retrieval's search picks the best matches. In return, a session can be erased exactly. `DELETE /sessions/{sessionId}` deletes the caller's events in the session, listed by the caller's user ID so nobody can erase anyone else's, and every memory under `/accelerator/users/{userId}/{sessionId}/` ([API reference](../api-reference.md)). A memory still being extracted when the request arrives is missed; asking again a few minutes later deletes it. The layout is defined once, in `src/infra/lib/agentcore-memory.ts`.

### Identity (WorkloadIdentity)

`bedrock-agentcore:InvokeAgentRuntimeForUser` is granted to the Lambda execution role, enabling user-scoped invocations. The Runtime applies per-user memory namespacing automatically — the calling Lambda does not need to manage user identity separately.

---

## AgentCore Gateway — pluggable

AgentCore Gateway is a managed MCP server host and tool registry. Tools are registered centrally in Gateway; agents discover them at runtime without needing direct MCP server URLs in config.

**Default behaviour** (`mcpServers[]`): tool URLs are in `env.dev.json`; a CDK redeploy is needed to add or change a tool.

**Gateway behaviour** (`agentcoreGatewayId`): tools are registered in Gateway independently of any CDK deploy. The Strands container discovers them at startup.

### How to switch to Gateway

1. Create the Gateway in the Bedrock console or via the Bedrock API and register your tools

2. Set `agentcoreGatewayId` in your env config:
   ```json
   "agentcoreGatewayId": "gw-XXXXXXXXXX"
   ```

3. In your Strands agent container, branch on the env var — Gateway takes precedence when set:
   ```python
   import os, json

   AGENTCORE_GATEWAY_ID = os.environ.get("AGENTCORE_GATEWAY_ID", "")
   MCP_SERVERS          = json.loads(os.environ.get("MCP_SERVERS", "[]"))

   if AGENTCORE_GATEWAY_ID:
       # Managed tool registry — tools registered in Gateway are discovered here
       mcp_client = AgentCoreGatewayMCPClient(gateway_id=AGENTCORE_GATEWAY_ID)
   else:
       # Direct MCP connections from mcpServers[] in config
       mcp_client = MCPClient(servers=MCP_SERVERS)
   ```

Both `agentcoreGatewayId` and `mcpServers[]` can coexist in config during migration.

### Comparison

| | `mcpServers[]` (default) | AgentCore Gateway |
|---|---|---|
| Add a tool | Update `env.dev.json` + CDK redeploy | Register in Gateway console — no CDK |
| Shared tools across use cases | Duplicate URL per use case | Register once; all agents discover |
| Tool auth | Credentials in container env vars | Gateway handles auth centrally |
| Tool audit log | Manual / CloudWatch Logs | Gateway logs every tool invocation |
| Best for | Dev environments, few tools, simple setup | Production, multiple use cases, tools that change independently |

```mermaid
flowchart TB
    Config{"agentcoreGatewayId\nset in env config?"}

    subgraph direct ["mcpServers[] — default"]
        DirectConf["Tool URLs in env.dev.json\nCDK redeploy needed to add or change a tool"]
        DirectClient["MCPClient\ndirect connections to MCP server URLs"]
        DirectConf --> DirectClient
    end

    subgraph gw ["AgentCore Gateway"]
        GWConf["Tools registered in Gateway console\nno CDK deploy needed"]
        GWClient["AgentCoreGatewayMCPClient\ndiscovers tools at container startup"]
        GWConf --> GWClient
    end

    Agent["Strands agent\nAgentCore Runtime container"]

    Config -->|"not set"| direct
    Config -->|"gw-XXXXXXXXXX"| gw
    direct --> Agent
    gw --> Agent
```

---

## Code Interpreter — add when use cases need it

AgentCore's Code Interpreter is a sandboxed Python execution environment built into the Runtime. Agents can write and execute code without you provisioning compute.

**Why it's not included by default:**
- The current use cases (HR assistant, contract review, research via knowledge base) don't require code execution
- Adds attack surface — even sandboxed arbitrary computation carries risk
- Per-execution cost accumulates at scale

**When to add it:** any use case that needs dynamic computation — financial modelling, data analysis, chart generation, ad-hoc SQL construction. It is a built-in tool in the Strands SDK; no infrastructure change is required, only a tool registration change in your Strands agent Lambda.

---

## Browser — add when agents need web access

AgentCore's Browser tool provides a managed headless browser. Agents can navigate pages, extract content, and interact with web interfaces.

**Why it's not included by default:**
- Current use cases are knowledge-base-grounded (private enterprise documents). Mixing web content introduces uncontrolled external data, raising hallucination risk and conflicting with enterprise data governance.
- In regulated environments, uncontrolled web access by an AI agent is a compliance concern.
- Non-trivial latency and cost per page load.

**When to add it:** the research assistant use case, if current-information web access is genuinely needed alongside KB retrieval. Pair with Guardrails to constrain what the agent can do with retrieved web content, and consider a scoped allowlist of approved domains rather than open web access.
