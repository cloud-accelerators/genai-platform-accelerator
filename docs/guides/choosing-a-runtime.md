# Choosing a Runtime

This guide picks up once you know what a use case's assistant has to do ([Building use cases](building-use-cases.md)). The Accelerator supports four runtimes, selected per use case via the `runtime` field in the use-case registry. The router does not care which runtime runs — it applies the same circuit-breaker, cost-enforcer, pre-validation, and semantic cache checks before handing off.

> There's no runtime for Amazon Bedrock Agents, as Bedrock Agents Classic is in maintenance mode ([ADR-020](../architecture/adr/ADR-020-bedrock-agent-runtime-legacy.md)). Build agents as `managed-agent` use cases, defined only by settings, or as `strands` use cases when they need code or tools of their own.

---

## At a glance

The table compares `simple-rag`, `strands` and `pipeline`. [`managed-agent`](#managed-agent) is compared with `strands` in its own section.

| | `simple-rag` | `strands` | `pipeline` |
|---|---|---|---|
| **Best for** | Document Q&A, policy lookup, content search | Agents that need custom Python tools, MCP servers or code of their own | Multi-agent orchestration — chain use cases where each step builds on the last |
| **Conversation history** | Prior turns read from `<appName>-conversations` DynamoDB via `ConversationStore`, formatted as Bedrock Converse message objects, and prepended to the current query; new turns written back after the response; each conversation is its own session, owned by the caller who started it | Prior turns read from `<appName>-conversations` DynamoDB (same as `simple-rag`) and sent as `conversationHistory`. The standard agent starts from them as its earlier messages ([the standard agent](../architecture/agentcore.md#the-standard-agent)); a dedicated agent Lambda receives them and decides how to use them, such as with `history_messages()` from the shared utils ([the handler contract](building-agents.md#building-a-strands-use-case)) | Each step receives the original query, the earlier steps' answers and the conversation's earlier turns, which `simple-rag` steps and steps in the standard agent use as `simple-rag` and `strands` do; the question and final answer are saved to the conversation like any other |
| **Cost enforcer** | Yes — enforced at the router level before dispatching to any runtime | Yes — enforced at the router level before dispatching to any runtime | Yes — enforced at the router level before dispatching to any runtime |
| **Deployment model** | Lambda | Lambda **or** AgentCore Runtime container (FastAPI/uvicorn) | SFN + `pipeline-executor` Lambda (delegates to each step's runtime: its Lambda, the shared AgentCore container for a `strands` step without its own agent Lambda, or `agent-dispatcher` for a `managed-agent` step) |
| **Example use cases** | HR policy assistant, contract search | Research assistant, data analyst | Research → analysis → summary, multi-domain QA |
| **Feedback loop** | Yes — approved answers that reviewers choose to add are indexed back into the use case's S3 Vectors or OpenSearch Serverless index, or saved as a document and synced into its Knowledge Base, so later questions to this use case can use them | Yes — Accelerator's `feedback-loop` service adds approved answers that reviewers choose to add to the same S3 Vectors, OpenSearch Serverless or Knowledge Base index the Strands agent searches | Partly — adding a pipeline's answer puts it in the pipeline's own index, which none of its steps searches, so it doesn't help their later answers. Adding one when a step's use case is asked directly can help that step |
| **Guardrails** | Guardrail ID read from the use-case registry and passed to Bedrock Converse API in `guardrailConfig` on every inference call, with every user message marked as the input to check; enforced by Bedrock | In the shared AgentCore container, applied to every model call the agent makes, with every user message marked as the input to check. In its own agent Lambda, passed in the payload, and the Lambda includes it in its own Bedrock calls | Each step's own guardrail, applied by its runtime |
| **Human review (HITL)** | Yes — if the score is below the use case's confidence threshold, `quality-exception` writes the review record and starts the HITL Step Functions workflow before returning the response | Yes — `async-postprocessor` runs the judge after the Strands agent completes, and starts the HITL workflow if the score is below the confidence threshold | Yes — `async-postprocessor` runs the judge on the final step's answer, and starts the HITL workflow if the score is below the pipeline's confidence threshold |
| **Identity / auth** | The caller signed in through the deployment's `authMode` (Cognito, your identity provider, IAM or an API key); their ID keys their budgets, conversation and audit records | The same, plus AgentCore WorkloadIdentity per user in the shared container, and AgentCore Memory kept per user and use case, never shared with other users or use cases | The same caller ID is passed to every step, which applies its own runtime's identity model |
| **Ingestion pipeline** | Accelerator's (S3 → `ingestion` Lambda → S3 Vectors / OpenSearch Serverless, or a metadata file and a Knowledge Base sync) — retrieval is a mandatory first step | Accelerator's (the same S3 → `ingestion` Lambda → the use case's S3 Vectors, OpenSearch Serverless or Knowledge Base index) — accessed as an optional tool call rather than a fixed pipeline step | Depends on each step's runtime |
| **Intelligent Prompt Routing** | ✅ Supported, per use case (limited models: no current Claude model supports routing; check the guide first). Define routers in `promptRouters` and choose one as the use case's `modelId` (`prompt-router:<name>`); never the deployment's `bedrockModelId`. Bedrock picks one of the router's two models per prompt, and the model that answered is recorded in `modelUsed` and the audit log. See [Intelligent Prompt Routing](intelligent-prompt-routing.md) | ✗ Not applicable: the Strands SDK makes its own Bedrock calls inside the container. The same goes for `managed-agent` | ✅ Supported for `simple-rag` steps, set on the step's use case, which go through `invoke_model`; not for `strands` steps |
| **LLM-as-Judge** | Yes — judge receives the full retrieved chunk set and generated answer; can fully verify that every claim is grounded in the retrieved content | Yes — chunks returned by Strands Lambda; usually off for agents, since only knowledge base search results count as grounding | Once, on the final step's answer, checked against the chunks every step retrieved, with the pipeline use case's settings (the steps' own don't apply). Off when a step is an agent that uses more than its knowledge base ([which settings to use](judge-and-human-review.md#which-settings-to-use)) |
| **Long-term memory** | Doesn't use it — RAG context provides grounding; no agent loop to act on recalled memories mid-reasoning. Its turns are still saved to AgentCore Memory like every runtime's, so erasing a session covers them | Yes — AgentCore Memory: the user's preferences (90-day expiry), retrieved from all their sessions with the use case; `longTermMemories` added to the system prompt as context about the user, not as facts | Depends on each step's runtime — a step using `strands` has AgentCore Memory |
| **MCP support** | No — no agent loop; the pipeline is deterministic so the model never decides to call external tools | Yes, in the shared AgentCore container: MCP servers (`mcpServers`) and an AgentCore Gateway (`agentcoreGatewayId`), their tools re-read every 5 minutes, each agent getting those its `allowedTools` names. An agent in its own Lambda connects to MCP servers only if its code does | Depends on each step's runtime — a step using `strands` has full MCP support |
| **Model failover** | Two layers: boto3 standard retry mode (3 attempts, exponential backoff + full jitter) runs inside the SDK before our code sees the error; if all SDK retries fail, Accelerator switches to `fallback_model_id` after a random 0–1 s sleep to spread concurrent failovers; once a model has failed `modelFailoverThreshold` times in 15 minutes, every request that would use it calls its fallback first, until the failures stop. See [ADR-010](../architecture/adr/ADR-010-model-failover.md) | The shared container does the same, and counts its failures, but never starts an agent again after a tool other than document search, which could repeat a change. An agent Lambda of its own is passed `activeModel`, already chosen through the allowed list and the circuit, and applies it itself; it isn't passed the fallback model yet | Depends on each step's runtime |
| **Prompt Management** | Yes — `promptId` + `promptVersion` in registry; adapter fetches the versioned template from Bedrock Prompt Management, substitutes `{{useCaseId}}`, `{{userName}}`, `{{date}}`; falls back to inline `systemPrompt` on error | Yes — adapter resolves `promptId` before invoking; Strands Lambda receives `resolvedSystemPrompt` in payload and applies it as the agent system prompt | Depends on each step's runtime |
| **RAG / knowledge retrieval** | Accelerator-managed via `inbound-rag` — the use case's backend: S3 Vectors, OpenSearch Serverless, or the Accelerator's Bedrock Knowledge Base filtered to the use case ([ADR-019](../architecture/adr/ADR-019-bedrock-knowledge-bases-backend.md)) | Agent-owned — the use case's S3 Vectors, OpenSearch Serverless or Knowledge Base index through `inbound-rag`, or any retrieval the Strands Lambda implements | Depends on each step's runtime |
| **Required registry fields** | `useCaseId`, `runtime` and `allowedGroups`; give it instructions with `systemPrompt` or `promptId` | `useCaseId`, `runtime` and `allowedGroups`. With `strandsAgentFunctionName` it runs in that agent Lambda; otherwise it runs in the shared AgentCore container, and `allowedTools` is required too | `useCaseId`, `runtime`, `allowedGroups` and `pipeline` (ordered list of `{stepId, useCaseId, description}`) |
| **Response mode** | Synchronous — 200 with answer | Async — 202; WebSocket push or poll | Async — 202; WebSocket push or poll |
| **Response payload** | `answer`, `sources`, `chunks` | `answer`, `sources`, `chunks`, `steps` | `answer` from the final step; `sources` and `chunks` from every step |
| **Semantic cache** | Yes — synchronous and deterministic; the router checks the cache before retrieval and stores the result after inference; semantically similar queries return the cached answer without hitting Bedrock | When `enableSemanticCache` is on for the deployment and the use case (the default): a hit returns `200` with the cached answer instead of `202`, and answers that pass the judge are stored after the run, unless a tool other than document search ran. Turn it off when answers depend on live data or memory | Same as `strands`, set on the pipeline use case: a hit skips every step |
| **Streaming** | Yes, if the use case turns it on, unless the judge and human review are both on, as they are by default ([streaming](../configuration.md#streaming)) — `converse_stream` pushes token chunks to the client WebSocket connection as they arrive; needs both `enableStreaming: true` on the use case and a `connectionId` in the POST body; requires `WS_CALLBACK_URL` in the Lambda environment | No — multi-step reasoning loop with multiple Bedrock calls makes it impossible to define a clean token boundary between intermediate reasoning and the final answer | No — async by design; result delivered as a single payload when all steps complete (see ADR-013) |
| **Tool / function calling** | None — single retrieval + generate cycle | Knowledge base search, plus: in the shared AgentCore container, the tools of the deployment's MCP servers and AgentCore Gateway targets that the use case's `allowedTools` names; in its own agent Lambda, the Python tools in its code (Strands `@tool`) | Depends on each step's runtime |
| **Typical latency** | 1–5 s | 10–120 s | Varies — sum of steps |
| **Who runs the reasoning loop** | Accelerator Lambda — you control every step | Your own Strands agent Lambda or AgentCore Runtime container | Accelerator Step Functions, one runtime per step |

---

## Decision guide

```mermaid
flowchart TD
    A(["New use case"]) --> P{"Multiple use cases\nchained in sequence?"}
    P -->|Yes| PIPELINE["pipeline\n— sequential step execution\n— each step is its own runtime\n— async via Step Functions"]
    P -->|No| D{"Needs multi-step\ntool use or\nopen-ended reasoning?"}
    D -->|Yes| M{"Needs code, tools\nor MCP servers\nof its own?"}
    M -->|Yes| STRANDS["strands\n— code and Python tools of its own\n— MCP servers\n— its own agent Lambda, if needed"]
    M -->|No| MANAGED["managed-agent\n— settings only, no code\n— searches its documents\n— runs on AgentCore Harness"]
    D -->|No| SR["simple-rag\n— fastest path\n— Accelerator-owned RAG\n— synchronous response"]
```

**Choose by what the assistant has to do, and use the simplest runtime that does it.** An assistant that answers from documents needs `simple-rag`: it's the fastest and cheapest, answers straight away, and gets every check the platform has (judge, human review, semantic cache and budgets). An assistant that takes actions, such as looking up a record or making a booking, needs an agent: `managed-agent` when settings are enough, `strands` when it needs code or tools of its own (see [Agents that act](building-agents.md#agents-that-act)). `pipeline` chains assistants when one job takes several steps. Agents cost more and take longer, and their answers are harder to check, so use one when the assistant has to act, not by default.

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

## strands

The router fires a Step Functions execution and returns 202. The `agent-dispatcher` runs the agent in the shared Strands container on AgentCore Runtime, or in the use case's own agent Lambda when it names one (`strandsAgentFunctionName`), with AgentCore Memory and WorkloadIdentity. `async-postprocessor` then validates and stores the result, delivering it via WebSocket push if the client has an open connection, otherwise the client polls.

```
runtime-router → SFN StartExecution → 202
  SFN: agent-dispatcher
    → the shared Strands container on AgentCore Runtime, or the use case's own agent Lambda
      (Strands agent, AgentCore Memory + WorkloadIdentity)
    → result
  SFN: async-postprocessor
    → llm-judge
    → <appName>-async-results DDB (TTL 24 h)
    → WebSocket push (if connectionId present) OR client polls GET /query/{requestId}
```

**Choose strands when:**
- The agent needs MCP servers named directly in `mcpServers`, which a managed agent can't use
- You need a per-user agent identity beyond the caller's sign-in (AgentCore WorkloadIdentity)
- You want to write arbitrary Python tools and wire them into the agent directly in the Strands Lambda
- The task requires open-ended, multi-step reasoning beyond a single retrieval-generate cycle

**Why async only?** A Strands agent runs an open-ended multi-step loop — tool calls, memory lookups, multiple Bedrock invocations — whose total duration is unpredictable. It cannot reliably complete within API Gateway's 29-second timeout, so Step Functions async is required.

**Note:** a `strands` agent searches the same knowledge index as any use case: in S3 Vectors, OpenSearch Serverless or a Bedrock Knowledge Base. Documents uploaded to the Accelerator's S3 prefix are available to the Strands agent.

---

## pipeline

**`pipeline` is the Accelerator's prompt chaining mechanism.** Each step is an independently registered use case; the executor chains them in order, passing each step's output as grounding context to the next — research → analysis → summary being the canonical pattern.

The router fires the same Agent Execution SFN used by `strands`, and returns 202. The SFN's `agent-dispatcher` task invokes the `pipeline-executor` Lambda, which runs each step in sequence — invoking each step's runtime directly (not via the router): its Lambda, the shared AgentCore container for a `strands` step without its own agent Lambda, or `agent-dispatcher` for a `managed-agent` step — and passing its output as context to the next step. `async-postprocessor` validates and stores the final result, delivered via WebSocket push or polling.

```
runtime-router → SFN StartExecution → 202
  SFN: agent-dispatcher → pipeline-executor
    → step 1 use case (simple-rag, strands or managed-agent)
    → step 2 use case (simple-rag, strands or managed-agent, receives step 1 output)
    → ... → final step result
  SFN: async-postprocessor
    → llm-judge (final step's answer, every step's chunks, the pipeline's settings)
    → <appName>-async-results DDB (TTL 24 h)
    → WebSocket push (if connectionId present) OR client polls GET /query/{requestId}
```

**Choose pipeline when:**
- The task naturally decomposes into sequential stages where each stage builds on the previous (research → analysis → summary)
- Different stages need different knowledge indexes or system prompts
- You want to mix runtimes per stage — e.g. `simple-rag` for retrieval steps and `strands` for the synthesis step

**Note:** each step receives the original query, the earlier steps' answers and the pipeline conversation's earlier turns. Steps don't share a session of their own: a step sees the conversation the user is having with the pipeline, not one with the step's use case.

**How a step receives earlier answers.** A `simple-rag` step gets the user's question unchanged, and the earlier steps' answers and its own task as context alongside its retrieved documents. Only the question, and the user's earlier messages in the conversation, go to the guardrail as user input; sent as part of the question, the platform's step instructions were blocked by the guardrail's prompt-attack filter. `strands` and `managed-agent` steps get them appended to the question, so the same filter can block them. If the guardrail blocks any step, the pipeline stops and returns the blocked message, which isn't judged, escalated, cached or saved to history.

---

## managed-agent

An agent defined entirely by its registry settings: instructions, model, documents and guardrail. It runs on the deployment's AgentCore Harness, which AWS manages, so there's no code or container to write ([ADR-024](../architecture/adr/ADR-024-managed-agent-runtime.md)). Registering one creates no AWS resources.

**Guardrail:** agent-dispatcher checks every user message before the agent runs, hiding personal details, and the answer before it's returned. If either check can't be made, the request fails. The model's text between tool calls isn't checked, so **a tool may already have acted when the guardrail blocks the answer**. Tools that change anything need [their own safeguards](../architecture/agentcore.md#tools-that-act-for-the-signed-in-user), on every agent runtime ([ADR-024](../architecture/adr/ADR-024-managed-agent-runtime.md#why-agent-dispatcher-applies-the-guardrail)).

```
runtime-router → SFN StartExecution → 202
  SFN: agent-dispatcher
    → ApplyGuardrail on every user message
    → AgentCore Harness (one per deployment; the use case's settings go with every call)
    ↔ search_documents tool, run by agent-dispatcher through inbound-rag
    → ApplyGuardrail on the answer
    → result with the passages it used
  SFN: async-postprocessor
    → <appName>-async-results DDB (TTL 24 h)
    → WebSocket push (if connectionId present) OR client polls GET /query/{requestId}
```

**Choose managed-agent when:**
- You want an agent that decides when and what to search, without writing or deploying any code
- You're moving off Bedrock Agents and want a configuration-driven equivalent

**Compared with `strands`:**

| | `managed-agent` | `strands` |
|---|---|---|
| **Deployment setting** | `managedAgentRuntime` (default `true`); set `false` in a Region without AgentCore Harness | Always deployed |
| **History and memory** | The conversation's earlier turns and the user's long-term memories, sent by the platform; the harness keeps neither | The same, read by the container |
| **LLM judge** | Can be on, since it returns the passages it used; agents usually turn it off | Can be on; agents usually turn it off |
| **Sources returned** | Yes: every passage its search returned | Yes |
| **Tools** | Document search, plus the deployment's AgentCore Gateway targets that `allowedTools` names, which the harness calls itself. An MCP server is used through the Gateway, as one of its MCP server targets; `mcpServers` can't be named directly | Document search, plus the deployment's Gateway targets and MCP servers that `allowedTools` names, or your own Python tools |
| **Typical latency** | About 6 s of start-up, plus the agent's turns | 10–120 s |
| **What you write** | Settings only | Settings, or your own agent code in a Lambda |
| **Where it runs** | AgentCore Harness, managed by AWS. Each request gets a new session, stopped when it ends | The shared Strands container on AgentCore Runtime, or your own Lambda |

---

## Building it

Valid values for `runtime`: `managed-agent`, `pipeline`, `simple-rag`, `strands`. The runtime can be changed at any time by updating the registry record, with no redeploy. Every field a use case can have is in [Use case fields](../use-case-fields.md).

---

**Next:** build the use case on its runtime's page: [Building use cases — RAG](building-rag-use-cases.md) for `simple-rag`, [Building use cases — agents](building-agents.md) for `strands` and `managed-agent`, or [Building use cases — pipelines](building-pipelines.md) for `pipeline`.
