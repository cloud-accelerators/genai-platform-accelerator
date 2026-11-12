# Amazon Bedrock AgentCore features

AgentCore is Amazon Bedrock's managed agent infrastructure layer. The Accelerator uses three features, can use a fourth, Gateway, when you give it one, and deliberately omits two others.

| Feature | Accelerator status | Summary |
|---|---|---|
| **Runtime** | ✅ Included | Managed container runtime for Strands agents |
| **Memory** | ✅ Included | Long-term memory extraction across sessions |
| **Identity (WorkloadIdentity)** | ✅ Included | User-scoped agent invocations |
| **Gateway** | ⚙️ Optional (`agentcoreGatewayId`) | Your APIs and MCP servers as tools at one endpoint, used alongside `mcpServers` |
| **Code Interpreter** | ❌ Not included by default | Sandboxed Python execution — add per use case when needed |
| **Browser** | ❌ Not included by default | Managed headless browser — add when web access is required |

---

## What's included

### Runtime

Strands agents run as AgentCore Runtime containers, built by `cdk deploy` from `src/services/runtimes/strands` and pushed to the CDK bootstrap repository, tagged by their contents. The Runtime provides managed container lifecycle, auto-scaling, and session isolation. The Lambda adapter at [src/services/runtimes/strands/src/handler.py](../../src/services/runtimes/strands/src/handler.py) dispatches to either the Runtime container (preferred) or a named Lambda function (fallback before the image is built).

Runtime tracing is off by default; see [Enabling AgentCore tracing](../configuration.md#enabling-agentcore-tracing) to switch it on.

### Memory

The runtime router saves every turn, whatever the use case's runtime, as an event in AgentCore Memory, filed under the user and the session; the async post-processor does the same for agent and pipeline answers. In the background, a few minutes later, AgentCore distils each user's **preferences** from the events, such as their role, how they like answers set out and recurring concerns, and files them under `/accelerator/users/{userId}/{sessionId}/preferences`, kept for 90 days. At the start of a new session the router retrieves the user's preferences from all their sessions, under `/accelerator/users/{userId}/`, and passes them to the runtime. The Strands agent adds them to its instructions as context about the user, not as a source of facts: it still searches the knowledge base for the answer.

Only preferences are extracted. AgentCore can also summarise sessions and extract facts, but those restate earlier answers: an agent given them answers from memory instead of the use case's documents, so the judge can't check the answer against its sources, and the memory goes stale when a document changes. Personal data nothing uses isn't kept either. Summaries and facts filed before the platform stopped extracting them are never passed to a runtime, and expire within 90 days.

```mermaid
flowchart TB
    Session["Session\nruntime router and async post-processor"]
    Turns[("DynamoDB\ngenai-accelerator-conversations\nraw turn content · short-term")]
    Events[("AgentCore Memory events\nper user and session")]
    Extract["Preference extraction\nin the background, minutes after each turn"]
    Prefs[("/accelerator/users/{userId}/{sessionId}/preferences\n90 days")]

    Session <-->|"turn history for the Converse API"| Turns
    Session -->|"each turn"| Events --> Extract --> Prefs
    Prefs -->|"a new session: the user's preferences from every session"| Session
```

Memory complements the short-term conversation history in DynamoDB, which holds raw turn content for Bedrock Converse API injection. Memory keeps what's lasting about the user; DynamoDB holds verbatim turns.

Filing memories per session costs some consolidation: a preference stated in two sessions is kept twice, and retrieval's search picks the best matches. In return, a session can be erased exactly. `DELETE /sessions/{sessionId}` deletes the caller's events in the session, listed by the caller's user ID so nobody can erase anyone else's, and every memory under `/accelerator/users/{userId}/{sessionId}/` ([API reference](../api-reference.md)). A memory still being extracted when the request arrives is missed; asking again a few minutes later deletes it. The layout is defined once, in `src/infra/lib/agentcore-memory.ts`.

### Identity (WorkloadIdentity)

The Lambdas that call the Runtime (the runtime router and the agent dispatcher) are granted `bedrock-agentcore:InvokeAgentRuntimeForUser` and pass the signed-in caller's ID, so each agent session runs for that user. Long-term memory is kept per user by the platform itself, which files every turn under the user and the session ([Memory](#memory)).

---

## AgentCore Gateway

AgentCore Gateway is a managed service that turns your APIs, Lambda functions and existing MCP servers into tools for agents, published at one MCP endpoint. It holds the credentials each backend needs, so the agent never sees them, and logs every tool call.

The shared Strands container takes tools from two places, used together:

| | `mcpServers` | AgentCore Gateway (`agentcoreGatewayId`) |
|---|---|---|
| Where tools are defined | MCP server URLs in `env.<env>.json` | Registered in the Gateway, in the console or with the API |
| Add or change a tool | Edit `env.<env>.json` and deploy the Orchestration stack | Change it in the Gateway; agents get it within 5 minutes, with no deploy or restart |
| Backend credentials | In the container's environment (`${ENV_VAR}` in headers) | Held by the Gateway |
| Tool audit log | The container's logs | The Gateway logs every tool call |
| Best for | A few tools, development | Production, many tools, tools shared with other agents |

### Using a Gateway

1. **Create the Gateway** in the console or with the `bedrock-agentcore-control` API, with **IAM inbound authorization**, and register your tools as its targets.
2. **Set its ID** in `env.<env>.json` and deploy the Orchestration stack:
   ```json
   "agentcoreGatewayId": "tools-abc123"
   ```
   The deploy gives the Runtime's role `bedrock-agentcore:InvokeGateway` on that Gateway.
3. **Check the agent has the tools.** The container connects to `https://<gatewayId>.gateway.bedrock-agentcore.<region>.amazonaws.com/mcp`, signing each request with its role (SigV4), and logs `gateway_connected` with the number of tools, in the AgentCore Runtime's log group (`/aws/bedrock-agentcore/runtimes/…`). It reads the tools at startup and again when an agent runs: every 30 seconds while it has none, then every 5 minutes. So a tool that wasn't ready when the container started, or that you add later, reaches agents without a restart. If it can't connect, it logs `gateway_connection_failed` and the agent runs without the Gateway's tools until the next try.

The Gateway also offers its own tool-search tool, `x_amz_bedrock_agentcore_search`, alongside yours, and names your tools `<target>___<tool>`, such as `office-hours___get_office_hours`.

**To try it without a Gateway of your own,** set `exampleGateway: true` instead, on a dev or test deployment: the Orchestration stack creates a Gateway with one Lambda tool, `get_office_hours`, and the system tests ask an agent a question only that tool can answer.

The Gateway's tools go to every `strands` use case that runs in the shared container, alongside its knowledge base search. With `agentcoreInVpc: true`, the container reaches the Gateway through the VPC's internet egress, such as a NAT.

```mermaid
flowchart LR
    Config["env.&lt;env&gt;.json\nmcpServers + agentcoreGatewayId"] --> Container
    subgraph Container ["Shared Strands container, at startup"]
        Direct["MCP servers\nconnected directly"]
        GW["AgentCore Gateway\nsigned in with the runtime role"]
    end
    Direct --> Agent["Strands agent\nknowledge search + every tool"]
    GW --> Agent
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
