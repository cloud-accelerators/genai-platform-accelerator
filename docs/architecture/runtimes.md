# Choosing a Runtime

The Accelerator supports four runtimes, selected per use case via the `runtime` field in the use-case registry. The router does not care which runtime runs — it applies the same circuit-breaker, cost-enforcer, pre-validation, and semantic cache checks before handing off.

> **`bedrock-agent` is legacy.** Amazon Bedrock Agents Classic is in maintenance mode: accounts that haven't used Bedrock Agents in the past 12 months can't create an agent, and new models aren't added to it. Use `strands` for new agent use cases. `bedrock-agent` is kept for accounts that already have Bedrock Agents; see [ADR-020](adr/ADR-020-bedrock-agent-runtime-legacy.md).

---

## At a glance

| | `simple-rag` | `bedrock-agent` (legacy) | `strands` | `pipeline` |
|---|---|---|---|---|
| **Best for** | Document Q&A, policy lookup, content search | Accounts that already have Bedrock Agents (with action groups or Bedrock Knowledge Bases) — not for new use cases | Stateful agents needing persistent memory, custom tools, or MCP integrations | Multi-agent orchestration — chain use cases where each step builds on the last |
| **Response mode** | Synchronous — 200 with answer | Async — 202; WebSocket push or poll | Async — 202; WebSocket push or poll | Async — 202; WebSocket push or poll |
| **Typical latency** | 1–5 s | 10–120 s | 10–120 s | Varies — sum of steps |
| **Who runs the reasoning loop** | Accelerator Lambda — you control every step | Amazon Bedrock managed runtime | Your own Strands agent Lambda or AgentCore Runtime container | Accelerator Step Functions, one runtime per step |
| **Deployment model** | Lambda | Lambda | Lambda **or** AgentCore Runtime container (FastAPI/uvicorn) | SFN + `pipeline-executor` Lambda (delegates to each step's runtime Lambda) |
| **RAG / knowledge retrieval** | Accelerator-managed via `inbound-rag` — the use case's backend: OpenSearch Serverless, S3 Vectors, or the Accelerator's Bedrock Knowledge Base filtered to the use case ([ADR-019](adr/ADR-019-bedrock-knowledge-bases-backend.md)) | Bedrock Knowledge Base (OpenSearch Serverless or S3 Vectors) — configured on the agent, not by the Accelerator | Agent-owned — OpenSearch Serverless, S3 Vectors, or any retrieval the Strands Lambda implements | Depends on each step's runtime |
| **Ingestion pipeline** | Accelerator's (S3 → `ingestion` Lambda → OpenSearch Serverless / S3 Vectors, or a metadata file and a Knowledge Base sync) — retrieval is a mandatory first step | Separate — Bedrock Knowledge Bases sync managed outside the Accelerator | Accelerator's (same S3 → `ingestion` Lambda → OpenSearch / S3 Vectors index) — accessed as an optional tool call rather than a fixed pipeline step | Depends on each step's runtime |
| **Feedback loop** | Yes — human corrections indexed back to Accelerator's OpenSearch Serverless or S3 Vectors, or saved as a document and synced into its Knowledge Base; directly improves future retrieval for this use case | No — knowledge base is Bedrock-managed; corrections require Bedrock KB re-ingestion via Bedrock's own tooling, not the Accelerator feedback-loop service | Yes — Accelerator's `feedback-loop` service indexes corrections to the same OpenSearch Serverless or S3 Vectors index the Strands agent retrieves from | Depends on each step's runtime — steps using `simple-rag` or `strands` benefit from Accelerator feedback loop; steps using `bedrock-agent` do not |
| **Semantic cache** | Yes — synchronous and deterministic; the router checks the cache before retrieval and stores the result after inference; semantically similar queries return the cached answer without hitting Bedrock | When the use case's `enableSemanticCache` is on (the global default): a hit returns `200` with the cached answer instead of `202`, and answers that pass the judge are stored after the run. Turn it off when the agent's action groups do things | Same as `bedrock-agent`. Turn it off when answers depend on tool calls, live data or memory; the `research-assistant` example does | Same as `bedrock-agent`: a hit skips every step. The `hr-policy-with-summary` example leaves it on |
| **Tool / function calling** | None — single retrieval + generate cycle | Bedrock Agent action groups (defined in console/CDK) | Full custom tools via Strands `@tool` decorator; any tool the Lambda implements | Depends on each step's runtime |
| **MCP support** | No — no agent loop; the pipeline is deterministic so the model never decides to call external tools | Via Bedrock Agent action groups — Bedrock Agents support MCP natively; configure MCP servers on the agent in the console or CDK, not in the Accelerator adapter | Yes — MCP servers connected at container startup (AgentCore variant); tools exposed directly to the Strands agent | Depends on each step's runtime — a step using `strands` has full MCP support |
| **Long-term memory** | No — RAG context provides grounding; no agent loop to act on recalled memories mid-reasoning | No — Bedrock Agents have per-session memory internally; cross-session long-term memory requires Bedrock's own memory feature configured on the agent | Yes — AgentCore Memory (Summarisation, Preferences, Semantic; 90-day TTL); `longTermMemories` injected into system prompt | Depends on each step's runtime — a step using `strands` has AgentCore Memory |
| **Conversation history** | Prior turns read from `accelerator-conversations` DynamoDB via `ConversationStore`, formatted as Bedrock Converse message objects, and prepended to the current query; new turns written back after the response; session key is a hash of `userId:useCaseId` | Accelerator derives a deterministic `sessionId` from `userId:useCaseId` and passes it to `invoke_agent`; Bedrock Agent maintains all prior turns internally — no Accelerator DynamoDB involvement | Prior turns read from `accelerator-conversations` DynamoDB (same as `simple-rag`) and included in the Strands Lambda payload; the Strands Lambda decides how to apply them — injecting as prior messages, summarising into the system prompt, or delegating to its own memory strategy | Not threaded across steps — each step receives the original query plus the prior step's output; individual steps still read their own `userId:useCaseId`-keyed history from DynamoDB, but no shared session is maintained across the chain |
| **Streaming** | Yes — `converse_stream` pushes token chunks to the client WebSocket connection as they arrive; enable per-request via `connectionId` in the POST body or per-use-case via `enableStreaming: true` in the registry; requires `WS_CALLBACK_URL` in the Lambda environment | Yes — `invoke_agent` event stream is already token-granular; each chunk is forwarded to the WebSocket connection as it arrives; same `connectionId` / `enableStreaming` / `WS_CALLBACK_URL` requirements as `simple-rag` | No — multi-step reasoning loop with multiple Bedrock calls makes it impossible to define a clean token boundary between intermediate reasoning and the final answer (roadmap item 35) | No — async by design; result delivered as a single payload when all steps complete (see ADR-013) |
| **Identity / auth** | Cognito JWT validated by the API Gateway authorizer; `sub` claim passed as `userId` to key per-user cost budgets, derive the conversation session ID (`userId:useCaseId` hash), and stamp audit records | Cognito JWT validated at API Gateway; `userId` hashed with `useCaseId` to produce a deterministic `sessionId` passed to `invoke_agent` — Bedrock Agent uses this to scope its internal session state | Cognito JWT validated at API Gateway plus AgentCore WorkloadIdentity provisioned per user — scopes AgentCore Memory so long-term memories are stored and retrieved per user, not shared across the use case | Cognito JWT validated at API Gateway; `userId` forwarded to each step's runtime, which applies its own identity model — a `strands` step uses WorkloadIdentity, others use the Cognito claim only |
| **Prompt Management** | Yes — `promptId` + `promptVersion` in registry; adapter fetches the versioned template from Bedrock Prompt Management, substitutes `{{useCaseId}}`, `{{userName}}`, `{{date}}`; falls back to inline `systemPrompt` on error | Native — Bedrock Agents integrate directly with Bedrock Prompt Management for orchestration, pre/post-processing, and KB response prompts; configured on the agent itself, not by the Accelerator adapter | Yes — adapter resolves `promptId` before invoking; Strands Lambda receives `resolvedSystemPrompt` in payload and applies it as the agent system prompt | Depends on each step's runtime |
| **LLM-as-Judge** | Yes — judge receives the full retrieved chunk set and generated answer; can fully verify that every claim is grounded in the retrieved content | Yes — but only on chunks surfaced via the agent trace; may be incomplete if Bedrock does not expose all retrieved content in trace events | Yes — chunks returned by Strands Lambda | Yes — applied to final step output only |
| **HITL escalation** | Yes — if judge score < threshold, `quality-exception` service writes the review record and starts the HITL Step Functions workflow inline before returning the response | Yes — `async-postprocessor` runs the judge after SFN execution completes; escalates to HITL workflow if score < threshold | Yes — same as `bedrock-agent`: escalation happens in `async-postprocessor` after the Strands agent completes | Yes — `async-postprocessor` runs the judge on final step output; escalates to HITL workflow if score < threshold |
| **Guardrails** | Guardrail ID read from the use-case registry and passed to Bedrock Converse API in `guardrailConfig` on every inference call; enforced by Bedrock | Configured on the Bedrock Agent itself (console or CDK) and enforced by the Bedrock Agent service; not passed at runtime by the Accelerator adapter | Guardrail ID passed in the Lambda payload; the Strands Lambda is responsible for including it in its own Bedrock calls | Depends on each step's runtime |
| **Model failover** | Two layers: boto3 standard retry mode (3 attempts, exponential backoff + full jitter) runs inside the SDK before our code sees the error; if all SDK retries fail, Accelerator switches to `fallback_model_id` after a random 0–1 s sleep to spread concurrent failovers; circuit-breaker promotes the fallback platform-wide when failure count exceeds `modelFailoverThreshold`. See [ADR-010](../architecture/adr/ADR-010-model-failover.md) | No Accelerator-level failover — the agent alias points to a model version; failover must be configured within the Bedrock Agent alias itself | `activeModel` passed in payload; the Strands Lambda is responsible for applying it and any failover logic | Depends on each step's runtime |
| **Intelligent Prompt Routing** | ✅ Supported (limited models — no current Claude model supports routing; check the guide first) — set `bedrockModelId` (or per-use-case `modelId`) to a Bedrock routing profile ARN; Bedrock selects the most cost-efficient model per prompt; resolved model recorded in `modelUsed` and audit log. See [guides/intelligent-prompt-routing.md](../guides/intelligent-prompt-routing.md) | ✗ Not applicable — model is configured on the Bedrock Agent resource, not via `bedrockModelId` | ✗ Not applicable — the Strands SDK drives its own Bedrock invocations inside the container | ✅ Supported — each step uses `simple-rag` which goes through `invoke_model` |
| **Cost enforcer** | Yes — enforced at the router level before dispatching to any runtime | Yes — enforced at the router level before dispatching to any runtime | Yes — enforced at the router level before dispatching to any runtime | Yes — enforced at the router level before dispatching to any runtime |
| **Required registry fields** | `knowledgeIndexName`, `systemPrompt`, `promptId`, `promptVersion` | `bedrockAgentId`, `bedrockAgentAliasId` | None — `strandsAgentFunctionName` runs the use case in its own agent Lambda, otherwise it runs in the AgentCore Runtime container; `promptId`, `promptVersion` optional | `steps[]` (ordered list of `useCaseId`) |
| **Response payload** | `answer`, `sources`, `chunks` | `answer`, `sources`, `chunks` | `answer`, `sources`, `chunks`, `steps` | `answer`, `sources`, `chunks` from final step |
| **Example use cases** | HR policy assistant, contract search | Expense approval, IT service desk | Research assistant, data analyst | Research → analysis → summary, multi-domain QA |

---

## Decision guide

```mermaid
flowchart TD
    A(["New use case"]) --> P{"Multiple use cases\nchained in sequence?"}
    P -->|Yes| PIPELINE["pipeline\n— sequential step execution\n— each step is its own runtime\n— async via Step Functions"]
    P -->|No| B{"Needs persistent memory\nacross sessions?"}
    B -->|Yes| STRANDS["strands\n— AgentCore Memory\n— WorkloadIdentity\n— custom Python tools"]
    B -->|No| C{"Existing Bedrock Agent\nin an account that\nalready uses them?"}
    C -->|Yes| BA["bedrock-agent (legacy)\n— Bedrock Agent service handles RAG\n— native Bedrock tools + action groups"]
    C -->|No| D{"Needs multi-step\ntool use or\nopen-ended reasoning?"}
    D -->|Yes| STRANDS
    D -->|No| SR["simple-rag\n— fastest path\n— Accelerator-owned RAG\n— synchronous response"]
```

**Start with `simple-rag`.** It covers the majority of enterprise Q&A use cases: fast, synchronous, full control over retrieval, and the complete Accelerator quality layer (judge, HITL, semantic cache, cost enforcement) applies. Only reach for the other runtimes when you have a specific requirement they uniquely satisfy.

---

## simple-rag

The Accelerator owns the full pipeline. The router calls `simple-rag` inline and returns a complete answer in the HTTP response.

```
runtime-router
  → inbound-rag (kNN retrieval from the use case's backend: OpenSearch Serverless, S3 Vectors or Bedrock KB)
  → Bedrock Converse API (primary or fallback model)
  → llm-judge (scores 1–5)
  → semantic cache store
  → 200 {answer, sources, judgeScore}
```

**Choose simple-rag when:**
- You want a fast synchronous response (no polling)
- Your knowledge lives in documents uploaded to the Accelerator's S3 prefix
- You do not need multi-step reasoning or tool calls beyond retrieval
- You want the semantic cache to reduce repeat-query cost

**Not suitable when:**
- The task requires multiple tool-call rounds before producing an answer
- You need persistent memory of what a specific user has said across sessions

---

## bedrock-agent

> **Legacy.** Only accounts with Bedrock Agents activity in the past 12 months can create agents, and Bedrock Agents Classic gets no new features or models ([ADR-020](adr/ADR-020-bedrock-agent-runtime-legacy.md)). Use it to bring existing agents into the Accelerator; build new agents with `strands`.

The router fires a Step Functions execution and returns 202 immediately. The `agent-dispatcher` Lambda invokes the Bedrock Agent service, which runs its own retrieval loop against Bedrock Knowledge Bases, then `async-postprocessor` runs llm-judge and writes the result to DynamoDB. The result is delivered via WebSocket push if the client has an open connection, otherwise the client polls `GET /query/{requestId}`.

```
runtime-router → SFN StartExecution → 202
  SFN: agent-dispatcher
    → Amazon Bedrock Agent (manages its own RAG + action groups)
    → result
  SFN: async-postprocessor
    → llm-judge
    → accelerator-async-results DDB (TTL 24 h)
    → WebSocket push (if connectionId present) OR client polls GET /query/{requestId}
```

**Choose bedrock-agent when:**
- You have an existing Bedrock Agent already configured with action groups, native tools, or Bedrock Knowledge Bases, in an account that can still use Bedrock Agents
- Async response (WebSocket push or polling) is acceptable for your client

**Why async only?** The Bedrock Agent service runs its own internal ReAct loop — querying Knowledge Bases, invoking action groups, iterating multiple times before producing an answer. Execution time is unpredictable (typically 10–120 s) and can easily exceed API Gateway's hard 29-second timeout. Additionally, `invoke_agent` returns a stream of trace events rather than a single response, making a reliable synchronous return impractical. Step Functions async is the only viable pattern.

**Note:** the Accelerator's OpenSearch index is not used — you must configure and sync Bedrock Knowledge Bases separately via the AWS console or API. Documents uploaded to the Accelerator's S3 prefix are not automatically available to the Bedrock Agent.

---

## strands

The router fires a Step Functions execution and returns 202. The `agent-dispatcher` invokes the `strands` Lambda, which runs a Strands agent with full access to AgentCore Memory and WorkloadIdentity. `async-postprocessor` then validates and stores the result, delivering it via WebSocket push if the client has an open connection, otherwise the client polls.

```
runtime-router → SFN StartExecution → 202
  SFN: agent-dispatcher
    → strands Lambda (Strands agent, AgentCore Memory + WorkloadIdentity)
    → result
  SFN: async-postprocessor
    → llm-judge
    → accelerator-async-results DDB (TTL 24 h)
    → WebSocket push (if connectionId present) OR client polls GET /query/{requestId}
```

**Choose strands when:**
- The agent needs to remember preferences, past interactions, or summaries across sessions (AgentCore Memory)
- You need a per-user agent identity beyond the Cognito claim (AgentCore WorkloadIdentity)
- You want to write arbitrary Python tools and wire them into the agent directly in the Strands Lambda
- The task requires open-ended, multi-step reasoning beyond a single retrieval-generate cycle

**Why async only?** A Strands agent runs an open-ended multi-step loop — tool calls, memory lookups, multiple Bedrock invocations — whose total duration is unpredictable. Like `bedrock-agent`, it cannot reliably complete within API Gateway's 29-second timeout, so Step Functions async is required.

**Note:** the strands runtime still uses the Accelerator's OpenSearch/S3 Vectors index for retrieval. Documents uploaded to the Accelerator's S3 prefix are available to the Strands agent.

---

## pipeline

**`pipeline` is the Accelerator's prompt chaining mechanism.** Each step is an independently registered use case; the executor chains them in order, passing each step's output as grounding context to the next — research → analysis → summary being the canonical pattern.

The router fires the same Agent Execution SFN used by `bedrock-agent` and `strands`, and returns 202. The SFN's `agent-dispatcher` task invokes the `pipeline-executor` Lambda, which runs each step in sequence — invoking each step's runtime Lambda directly (not via the router) and passing its output as context to the next step. `async-postprocessor` validates and stores the final result, delivered via WebSocket push or polling.

```
runtime-router → SFN StartExecution → 202
  SFN: agent-dispatcher → pipeline-executor
    → step 1 use case (any runtime)
    → step 2 use case (any runtime, receives step 1 output)
    → ... → final step result
  SFN: async-postprocessor
    → llm-judge (applied to final step output)
    → accelerator-async-results DDB (TTL 24 h)
    → WebSocket push (if connectionId present) OR client polls GET /query/{requestId}
```

**Choose pipeline when:**
- The task naturally decomposes into sequential stages where each stage builds on the previous (research → analysis → summary)
- Different stages need different knowledge indexes or system prompts
- You want to mix runtimes per stage — e.g. `simple-rag` for retrieval steps and `strands` for the synthesis step

**Note:** pipeline does not carry conversation history across steps. Each step receives the original query plus the prior step's output — not a shared session context.

**How a step receives earlier answers.** A `simple-rag` step gets the user's question unchanged, and the earlier steps' answers and its own task as context alongside its retrieved documents. Only the question goes to the guardrail as user input; sent as part of the question, the platform's step instructions were blocked by the guardrail's prompt-attack filter. `strands` and `bedrock-agent` steps get them appended to the question, so the same filter can block them. If the guardrail blocks any step, the pipeline stops and returns the blocked message, which isn't judged, escalated, cached or saved to history.

---

## Registering a use case with a specific runtime

```bash
curl -X POST https://{api}/registry \
  -H "Authorization: Bearer {token}" \
  -d '{
    "useCaseId": "research-assistant",
    "runtime": "strands",
    "knowledgeIndexName": "research-docs",
    "systemPrompt": "You are a research assistant...",
    "chunkStrategy": "semantic"
  }'
```

Valid values for `runtime`: `simple-rag`, `bedrock-agent` (legacy), `strands`, `pipeline`.

The runtime can be changed at any time by updating the registry record — no redeploy required.
