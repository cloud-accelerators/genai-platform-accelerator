# Architecture Overview

AWS GenAI Accelerator is a governed multi-use-case AI platform built on AWS CDK (TypeScript) and Python Lambdas. It provides a managed layer between enterprise users and Amazon Bedrock with built-in RAG, semantic caching, HITL review, async agent execution, and RAGAS-style evaluation.

**Further reading:**
- [Runtimes](runtimes.md) — when to use simple-rag vs strands vs pipeline
- [Request Flows](request-flows.md) — sync query, async agent, and HITL escalation sequence diagrams
- [Data Flows](data-flows.md) — document ingestion pipeline and RAG retrieval path

---

## Why this architecture?

A raw Bedrock Lambda call works in a demo. The Accelerator architecture adds the production layer that enterprise deployments require.

| Capability | Naive Bedrock Lambda | Accelerator |
|---|---|---|
| **Answer quality** | LLM output delivered as-is | LLM-as-Judge scores every response (1–5); low-confidence answers queue for human review before delivery |
| **Cost control** | Uncapped — one misconfigured prompt can exhaust a budget | Per-user and per-use-case daily token budgets enforced *before* any LLM spend |
| **Repeated queries** | Full LLM round-trip every time | Semantic cache returns validated answers sub-millisecond; reduces Bedrock spend by 30–70% for stable knowledge bases |
| **Long-running agents** | API Gateway 29 s timeout kills the request | Step Functions async execution returns 202 immediately; client receives result via WebSocket push or polling |
| **Model failures** | First throttle or outage is a 5xx to the user | Automatic fallback model retry within the invocation; circuit breaker promotes fallback globally when failure count exceeds threshold |
| **Security** | Manually wired (if at all) | WAF, Cognito MFA, Bedrock Guardrails (PII redaction, topic deny, prompt injection, grounding), Rekognition + Comprehend pre-validation |
| **Audit trail** | None | Immutable per-request DynamoDB record; X-Ray trace per invocation; CloudWatch EMF metric per use case |
| **Human escalation** | Out of scope | WAIT_FOR_TASK_TOKEN Step Functions pattern; reviewers have 24 h to approve/correct; corrections re-indexed into the vector store |
| **Retrieval quality** | Fixed chunking, no evaluation | Semantic sentence-boundary chunking; nightly RAGAS faithfulness/relevancy scoring against a golden dataset; CloudWatch alarms on degradation |
| **Developer experience** | Write everything from scratch | All operations work via standard AWS CLI and CDK commands; optional Claude Code skills available for common tasks (`/add-use-case`, `/deploy`, `/debug-request`, `/troubleshoot-ingestion`) |

The design choices reinforce each other: the judge drives HITL, which drives the feedback loop, which improves future retrieval quality. The semantic cache reduces latency *and* cost. Cost controls feed directly into the observability dashboards. Nothing is bolt-on — each layer was designed to compose with the others.

---

## System Context

The Accelerator sits between enterprise users and Amazon Bedrock, adding the governance, quality, and cost-control layers that a raw Bedrock Lambda call does not provide. Three types of principal interact with it: end users querying through the API, human reviewers acting on HITL escalations, and platform admins managing use-case configuration via the registry API.

```mermaid
flowchart TB
    EU(["Enterprise Users"])
    HR(["Human Reviewers"])
    ADM(["Platform Admins"])

    subgraph Accelerator ["AWS GenAI Accelerator"]
        SEC["Security Layer\nCognito · WAF · API Gateway"]
        ORCH["Orchestration Layer\nruntime-router · circuit-breaker\ncost-enforcer · pre-validation"]
        RT["Runtime Layer\nsimple-rag · strands · pipeline"]
        QUAL["Quality Layer\nllm-judge · HITL SFN · semantic-cache"]
        STORE["Storage Layer\nDynamoDB · S3 · S3 Vectors or OpenSearch Serverless"]
    end

    subgraph AWS ["AWS Managed Services"]
        BEDROCK["Amazon Bedrock\nConverse API · AgentCore · Guardrails"]
        OBS["CloudWatch · X-Ray"]
    end

    EU -->|"POST /query · WebSocket"| SEC
    HR -->|"HITL Review UI"| SEC
    ADM -->|"Registry API"| SEC
    SEC --> ORCH
    ORCH --> RT
    RT <-->|"LLM inference"| BEDROCK
    RT --> QUAL
    QUAL --> STORE
    Accelerator -.->|"metrics + traces"| OBS
```

---

## CDK Stack Dependencies

Six stacks deployed in dependency order. Each stack exposes typed outputs consumed by the stacks below it.

```mermaid
graph TD
    FO["Foundation\nVPC lookup · VPC endpoints · S3 + ingestion/feedback SQS queues\nDynamoDB tables · OpenSearch Serverless or S3 Vectors\nBedrock Knowledge Base (bedrock-kb) · ECR repo (Strands) · AgentCore Memory"]
    SEC["Security\nCognito user pool · WAF ACL\nBedrock Guardrails · AgentCore Identity"]
    KN["Knowledge\nRetrieval (inbound RAG) · LLM-as-Judge\nQuality exception · Feedback loop · HITL queue"]
    ORC["Orchestration\nAPI Gateway (REST + WebSocket) · authorizer\nRuntime router · All runtimes · AgentCore Runtime\nStep Functions (HITL + Agent Exec)\nUse-case registry · Semantic cache · Ingestion · Evaluation\nAppConfig circuit breakers"]
    OBS["Observability\nCloudWatch dashboards · Alarms\nNightly eval schedule · Bedrock invocation logging"]
    UC["Use Cases\nUse case CDK constructs\n(seeded at deploy time)"]

    FO --> SEC
    FO --> KN
    FO --> ORC
    SEC --> KN
    SEC --> ORC
    KN --> ORC
    ORC --> OBS
    ORC --> UC
```

Deploy order: `Foundation → Security → Knowledge → Orchestration → Observability → UseCases`

---

## Component Map

| Layer | Components |
|---|---|
| **Security** | WAF, Cognito, API Gateway REST, API Gateway WebSocket, Bedrock Guardrails |
| **Orchestration** | runtime-router, circuit-breaker, cost-enforcer, pre-validation, use-case-registry, semantic-cache |
| **Runtimes** | simple-rag *(sync)*, strands *(async via SFN)*, pipeline *(async via SFN)* |
| **Async Execution** | agent-dispatcher, async-postprocessor, query-status, `genai-accelerator-agent-execution` SFN |
| **Quality** | llm-judge, quality-exception, hitl-notifier, hitl-review-api, `genai-accelerator-hitl-workflow` SFN |
| **Knowledge** | ingestion, inbound-rag, OpenSearch Serverless, S3 |
| **Evaluation** | evaluation Lambda, llm-judge, `eval/golden-dataset.jsonl` (RAGAS format) |
| **Frontend** | use-case-chat *(React/Vite)*, hitl-review *(React/Vite)*, frontend/shared *(npm lib)* |
| **Storage** | DynamoDB (9 tables), S3 (knowledge + artifacts) |
| **Observability** | CloudWatch EMF, X-Ray, dashboards, alarms, nightly eval EventBridge schedule |

---

## DynamoDB Tables

| Table | Purpose | Key Schema |
|---|---|---|
| `genai-accelerator-semantic-cache` | Embedding vectors + validated answers | `cacheKey` |
| `genai-accelerator-metrics` | Immutable audit log per request | `pk=REQUEST#{id}` · `sk=timestamp` |
| `genai-accelerator-hitl-queue` | Pending human reviews | `reviewId` |
| `genai-accelerator-use-case-registry` | Use case configuration + runtime routing | `useCaseId` |
| `genai-accelerator-conversations` | Multi-turn session history | `sessionId` · `turnIndex` |
| `genai-accelerator-cost-budgets` | Per-use-case daily token counters | `budgetKey` (date-scoped) |
| `genai-accelerator-ingestion` | Document ingestion status | `documentId` |
| `genai-accelerator-async-results` | Async agent execution results (TTL 24 h) | `requestId` |
| `genai-accelerator-ws-connections` | Active WebSocket connections for async result push (TTL 24 h) | `connectionId` |

---

## Architecture Decision Records

| ADR | Title |
|---|---|
| [ADR-001](adr/ADR-001-iac-choice.md) | Infrastructure as Code — AWS CDK (TypeScript) |
| [ADR-002](adr/ADR-002-semantic-cache.md) | Semantic Cache Implementation |
| [ADR-003](adr/ADR-003-chunking-strategy.md) | Chunking Strategy — Semantic by Default |
| [ADR-004](adr/ADR-004-streaming-approach.md) | Streaming via API Gateway WebSockets |
| [ADR-005](adr/ADR-005-ragas-evaluation.md) | RAGAS-Style Evaluation Using LLM-as-Evaluator |
| [ADR-006](adr/ADR-006-agentcore-integration.md) | Amazon Bedrock AgentCore Integration |
| [ADR-007](adr/ADR-007-s3-vectors-pluggable-store.md) | S3 Vectors as Pluggable Alternative Vector Store |
| [ADR-008](adr/ADR-008-network-mode.md) | Configurable Network Topology (`networkMode`) |
| [ADR-009](adr/ADR-009-pluggable-auth.md) | Pluggable API Authentication (`authMode`) |
| [ADR-010](adr/ADR-010-model-failover.md) | Automatic Model Failover |
| [ADR-011](adr/ADR-011-step-functions.md) | Step Functions for HITL Orchestration and Async Agent Execution |
| [ADR-012](adr/ADR-012-mcp-support.md) | MCP Support in Strands Runtime |
| [ADR-013](adr/ADR-013-pipeline-streaming-not-supported.md) | Pipeline Runtime Does Not Support Token Streaming |
| [ADR-014](adr/ADR-014-websocket-push.md) | WebSocket Push for Async Agent Results |
| [ADR-015](adr/ADR-015-prompt-flows-not-adopted.md) | Bedrock Prompt Flows Not Adopted |
| [ADR-016](adr/ADR-016-intelligent-prompt-routing.md) | Bedrock Intelligent Prompt Routing |
| [ADR-017](adr/ADR-017-eu-inference-profiles.md) | Default Models via EU Cross-Region Inference Profiles |
| [ADR-018](adr/ADR-018-agent-skills.md) | Agent Skills in Strands Runtime (Proposed) |
| [ADR-019](adr/ADR-019-bedrock-knowledge-bases-backend.md) | Bedrock Knowledge Bases as a Managed, Per-Use-Case Retrieval Backend |
| [ADR-020](adr/ADR-020-bedrock-agent-runtime-legacy.md) | Remove the bedrock-agent Runtime |
| [ADR-021](adr/ADR-021-service-network.md) | Conditional VPC Endpoints and a Public Service Network |
| [ADR-022](adr/ADR-022-use-case-audience.md) | Internal and External Use Cases in One Deployment |
