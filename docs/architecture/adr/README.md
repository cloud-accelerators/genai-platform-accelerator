# Architecture Decision Records

An architecture decision record (ADR) captures one significant design decision: the problem, what was decided, the alternatives and the consequences. Together they explain why the GenAI Platform Accelerator is built the way it is. Read them before changing a part of the platform they cover, and write one for any non-obvious structural or technology decision when it's made (NFR-17 in the [requirements](../../requirements.md)).

**Statuses:** **Accepted** — decided, and built unless the record says otherwise. **Proposed** — written up and agreed in principle, not yet built; the linked requirement tracks the work.

Each record keeps the decision as it was made, with dated updates or amendments added when it changes. An ADR isn't deleted or renumbered; a decision that's replaced outright gets a new ADR that says which one it replaces.

## Proposed, not built

Design work that's agreed but waiting to be built, tracked by its requirements. When one is built, its status becomes **Accepted** and it leaves this table.

| ADR | Decision | Requirements |
|---|---|---|
| [ADR&#8209;018](ADR-018-agent-skills.md) | Agent Skills in Strands Runtime | FR-73 (Phase D) |
| [ADR&#8209;022](ADR-022-use-case-audience.md) | Internal and External Use Cases in One Deployment | FR-88 to FR-99 (Phases B and C) |

## Decisions not to do something

These records rule something out. Read the reasons before proposing it again.

| ADR | Ruled out |
|---|---|
| [ADR&#8209;013](ADR-013-pipeline-streaming-not-supported.md) | Token streaming in the `pipeline` runtime |
| [ADR&#8209;015](ADR-015-prompt-flows-not-adopted.md) | Bedrock Prompt Flows as a way to chain steps |
| [ADR&#8209;020](ADR-020-bedrock-agent-runtime-legacy.md) | Bedrock Agents (Classic) as a runtime, now removed |

## Index

| ADR | Decision | Status | Date | Summary |
|---|---|---|---|---|
| [ADR&#8209;001](ADR-001-iac-choice.md) | Infrastructure as Code — AWS CDK (TypeScript) | Accepted | 15&#8209;09&#8209;2026 | Infrastructure is AWS CDK in TypeScript, chosen over SAM and Terraform for typed cross-stack references and secure L2 defaults. Lambdas stay in Python. |
| [ADR&#8209;002](ADR-002-semantic-cache.md) | Semantic Cache Implementation | Accepted | 15&#8209;09&#8209;2026 | The cache stores answers in DynamoDB and finds a match by scanning the use case's entries and comparing embeddings, which is fine up to about 5,000 entries; moving lookups to a vector index is FR-78. Amended 04-11-2026 so each entry records its use case and lookups stay within it; updated 18-11-2026 so each also records its embedding model. |
| [ADR&#8209;003](ADR-003-chunking-strategy.md) | Chunking Strategy — Semantic by Default | Accepted | 15&#8209;09&#8209;2026 | Documents are split at sentence boundaries by default; a use case can choose `fixed` or `hierarchical` chunks instead. |
| [ADR&#8209;004](ADR-004-streaming-approach.md) | Streaming via API Gateway WebSockets | Accepted | 15&#8209;09&#8209;2026 | A WebSocket API beside the REST API streams `simple-rag` answers token by token, for use cases with `enableStreaming`. Updated 01-12-2026: an answer that could be sent for human review is never streamed. |
| [ADR&#8209;005](ADR-005-ragas-evaluation.md) | RAGAS-Style Evaluation Using LLM-as-Evaluator | Accepted | 15&#8209;09&#8209;2026 | Nightly evaluation scores faithfulness, answer relevancy, context precision and context recall with the judge model as grader, and alarms when a score drops. Amended 18-11-2026 to ask each use case its own golden dataset through the simple-rag runtime and score what it retrieves and answers, keeping the platform's own metric prompts with RAGAS's methods rather than the RAGAS library. Amended 30-11-2026 to remove the Bedrock modes, which tested the model rather than the use case; Bedrock RAG evaluation is planned instead. |
| [ADR&#8209;006](ADR-006-agentcore-integration.md) | Amazon Bedrock AgentCore Integration | Accepted | 15&#8209;09&#8209;2026 | `strands` agents run in an AgentCore Runtime container, with AgentCore Memory for long-term memory and AgentCore Identity for the agent's workload identity. A use case can still name its own agent Lambda. Updated 11-11-2026: memories are filed per user and session, so they're retrieved across a user's sessions and erased with a session, and only user preferences are extracted. Updated 01-12-2026: memories are kept within one use case, and extracted memories have a 90-day expiry. |
| [ADR&#8209;007](ADR-007-s3-vectors-pluggable-store.md) | S3 Vectors as a Pluggable Alternative Vector Store | Accepted | 15&#8209;09&#8209;2026 | A `VectorStore` interface lets the deployment choose OpenSearch Serverless or S3 Vectors, and OpenSearch Serverless is created only when chosen. S3 Vectors has since become the default (update 07-11-2026), and each vector records its embedding model so two models' vectors are never compared (update 18-11-2026). |
| [ADR&#8209;008](ADR-008-network-mode.md) | Configurable Network Topology (`networkMode`) | Accepted | 15&#8209;09&#8209;2026 | `networkMode` chooses a Regional API behind AWS WAF (`regional-waf`, default), a private API (`private`), or a private API behind an internal load balancer with WAF (`private-alb-waf`). Updates through 03-11-2026 cover reachability and the WebSocket API. |
| [ADR&#8209;009](ADR-009-pluggable-auth.md) | Pluggable API Authentication (`authMode`) | Accepted | 15&#8209;09&#8209;2026 | `authMode` chooses how callers sign in: Cognito (default), any OIDC identity provider, IAM SigV4, or API keys. |
| [ADR&#8209;010](ADR-010-model-failover.md) | Automatic Model Failover | Accepted | 15&#8209;09&#8209;2026 | A failed model call is retried by the SDK, then on the fallback model; after `modelFailoverThreshold` failures the fallback is called first. Amended 18-11-2026 so this works for every model (each use case's own, the deployment's and the judge's), with failures counted over the last 15 minutes instead of the day. Amended 30-11-2026: failures partway through an answer count too, and the fallback never repeats text already sent, or starts an agent again after a tool other than document search. |
| [ADR&#8209;011](ADR-011-step-functions.md) | Step Functions for HITL Orchestration and Async Agent Execution | Accepted | 15&#8209;09&#8209;2026 | Human review and agent runs are Step Functions workflows. Review waits up to 24 hours on a task token without holding a Lambda, and agents return `202` at once to avoid API Gateway's 29-second limit. |
| [ADR&#8209;012](ADR-012-mcp-support.md) | MCP Support in Strands Runtime | Accepted | 15&#8209;09&#8209;2026 | The Strands container connects to MCP servers from config, over streamable HTTP or SSE with keys from Secrets Manager, and gives each agent the servers its use case names; a server that fails to connect is logged and tried again. |
| [ADR&#8209;013](ADR-013-pipeline-streaming-not-supported.md) | Pipeline Runtime Does Not Support Token Streaming | Accepted | 15&#8209;09&#8209;2026 | `pipeline` answers arrive whole, by WebSocket push or polling, once every step has finished. |
| [ADR&#8209;014](ADR-014-websocket-push.md) | WebSocket Push for Async Agent Results | Accepted | 15&#8209;09&#8209;2026 | A finished agent result is pushed to the caller's WebSocket connection when one is open; the results table stays the source of truth, and polling is the fallback. |
| [ADR&#8209;015](ADR-015-prompt-flows-not-adopted.md) | Bedrock Prompt Flows Not Adopted | Accepted | 15&#8209;09&#8209;2026 | Bedrock Prompt Flows were rejected; the `pipeline` runtime stays the only way to chain steps. |
| [ADR&#8209;016](ADR-016-intelligent-prompt-routing.md) | Bedrock Intelligent Prompt Routing | Accepted | 15&#8209;09&#8209;2026 | A Bedrock prompt router can be the model, with no code change; responses and metrics report the model Bedrock actually used. Updated 21&#8209;11&#8209;2026: up to three routers defined in configuration, chosen per `simple-rag` use case; built 23&#8209;11&#8209;2026. |
| [ADR&#8209;017](ADR-017-eu-inference-profiles.md) | Default Models via EU Cross-Region Inference Profiles | Accepted | 30&#8209;09&#8209;2026 | Default models are called through EU cross-Region inference profiles, keeping inference in EU Regions, with data residency preferred over the newest model. Updated 11-11-2026: a daily check now warns before a model in use is retired. |
| [ADR&#8209;018](ADR-018-agent-skills.md) | Agent Skills in Strands Runtime | Proposed | 04&#8209;10&#8209;2026 | Agent Skills, folders of instructions shipped in the Strands container, chosen per use case in the registry, with no script execution. FR-73. |
| [ADR&#8209;019](ADR-019-bedrock-knowledge-bases-backend.md) | Bedrock Knowledge Bases as a Managed, Per-Use-Case Retrieval Backend | Accepted | 03&#8209;11&#8209;2026 | A Bedrock Knowledge Base is a backend each use case can choose. One Knowledge Base serves them all, kept apart by a metadata filter, and ingestion runs the sync. |
| [ADR&#8209;020](ADR-020-bedrock-agent-runtime-legacy.md) | Remove the bedrock-agent Runtime | Accepted | 04&#8209;11&#8209;2026 | The `bedrock-agent` runtime was removed because Bedrock Agents Classic is in maintenance mode; `strands` is the agent runtime, and an AgentCore harness runtime is planned (FR-41). |
| [ADR&#8209;021](ADR-021-service-network.md) | Conditional VPC Endpoints and a Public Service Network | Accepted | 06&#8209;11&#8209;2026 | VPC interface endpoints are created only when a feature uses them, and `serviceNetwork: "public"` can run the Lambdas outside a VPC, cutting idle cost. FR-40. |
| [ADR&#8209;022](ADR-022-use-case-audience.md) | Internal and External Use Cases in One Deployment | Proposed | 07&#8209;11&#8209;2026 | Each use case declares its audience (internal or external) and data class, and the platform applies the controls each needs, so staff and customer use cases can share a deployment. FR-88 to FR-99. |
| [ADR&#8209;023](ADR-023-roles-and-use-case-access.md) | Roles and Use Case Access | Accepted | 12&#8209;11&#8209;2026 | Administrators manage use cases and reviewers decide human reviews, by groups read the same way in every auth mode; no one decides a review of their own question; every use case names the groups that may ask it in a required `allowedGroups` (`["*"]` for everyone), checked before any work and on every pipeline step, with no bypass for administrators. A revocation list for removing access at once is designed, not built |
| [ADR&#8209;024](ADR-024-managed-agent-runtime.md) | Managed-Agent Runtime on AgentCore Harness | Accepted | 19&#8209;11&#8209;2026 | A fourth runtime, `managed-agent`, runs agents defined only by settings on one AgentCore Harness per deployment. Each use case's settings go with every call, the platform runs the document search tool and returns the passages, built-in tools are never allowed, and history and memory stay the platform's. agent-dispatcher applies the guardrail to every user message and the answer. MCP servers are used through the Gateway, as its targets, not named directly. FR-41. |
| [ADR&#8209;025](ADR-025-caller-identity-for-tools.md) | The Caller's Identity for Agent Tools | Accepted | 24&#8209;11&#8209;2026 | The platform signs a short-lived statement of who the caller is for each agent run and sends it to Gateway tools in the W3C `baggage` header, so a tool acts only on the signed-in user's own records and never trusts a user ID from the model. An answer that used a tool other than document search isn't cached. FR-93. |

## Adding an ADR

1. Copy the layout of a recent record: a header with **Date**, **Status**, **Deciders** and the **Requirement** it links to, then Context, Decision, Consequences (positive, negative, not decided here) and Alternatives considered.
2. Take the next number, and name the file `ADR-NNN-short-title.md`. Write its date as `dd-mm-yyyy`.
3. Start it as **Proposed** if the work isn't built yet, and link the requirement that tracks it.
4. In the same change, add its row to this index, and to *Proposed, not built* or *Decisions not to do something* if it belongs there. Write the hyphens in its ADR number and date as `&#8209;` so those columns don't wrap. Then update the ADR range in the README's project structure and in `CLAUDE.md` (see [Documentation sync rules](../../../CONTRIBUTING.md#documentation-sync-rules)).
