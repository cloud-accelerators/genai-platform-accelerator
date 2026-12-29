# Architecture Overview

GenAI Platform Accelerator is a governed multi-use-case AI platform built on AWS CDK (TypeScript) and Python Lambdas. It provides a managed layer between Amazon Bedrock and an organisation's users, with built-in RAG, semantic caching, HITL review, async agent execution, and RAGAS-style evaluation. Those users are its own staff today; customer-facing use cases in the same deployment are planned ([ADR-022](adr/ADR-022-use-case-audience.md)).

**Further reading:**
- [Choosing a runtime](../guides/choosing-a-runtime.md) — when to use simple-rag, strands, managed-agent or pipeline
- [Request Flows](request-flows.md) — sync query, async agent, and HITL escalation sequence diagrams
- [Data Flows](data-flows.md) — document ingestion pipeline and RAG retrieval path
- [Platform Rules and State Changes](platform-rules.md) — the order of a request's checks, cache and session rules, and what each action changes
- [AgentCore features](agentcore.md) — Runtime, Memory and Identity, and the AgentCore features not used
- [Architecture Decision Records](adr/README.md) — every design decision, with its status, date and what it decided
- Diagrams for presentations and papers, in draw.io: [accelerator-layers.drawio.svg](accelerator-layers.drawio.svg), the platform's layers on one page, which the README shows, and [accelerator-architecture.drawio.svg](accelerator-architecture.drawio.svg), the services and request paths in detail, shown below. Open them in draw.io, diagrams.net or the VS Code draw.io extension, which also export them as PNG. Each `.drawio.svg` file is both the image and its source: edit it in draw.io and save, and the image updates


![GenAI Platform Accelerator architecture. Users reach API Gateway through AWS WAF, signed in with Cognito, as in the default regional-waf network mode; a note says how the private modes differ. The runtime router checks the circuit breaker, token budgets, Comprehend and the use case registry and semantic cache, then sends the question to a runtime: simple-rag synchronously, or the strands, managed-agent and pipeline runtimes asynchronously through the agent execution workflow, polled with GET /query/{id}. Runtimes call Amazon Bedrock through the Converse API, retrieve through inbound-rag from S3 Vectors, OpenSearch Serverless or Bedrock Knowledge Bases, and are checked by Bedrock Guardrails and the LLM-as-Judge; low-scored answers go to the human review workflow, where reviewers decide. Documents uploaded to S3 are queued to the ingestion Lambda, which chunks, embeds and indexes them. DynamoDB, CloudWatch, X-Ray, EventBridge and SNS sit underneath.](accelerator-architecture.drawio.svg)

---

## Why this architecture?

A raw Bedrock Lambda call works in a demo, but leaves each team to secure it, check its answers and account for it. The Accelerator puts those controls in one layer every use case goes through ([Why a platform](../../README.md#why-a-platform)), and adds what production needs.

| Capability | Naive Bedrock Lambda | Accelerator |
|---|---|---|
| **Answer quality** | LLM output delivered as-is | LLM-as-Judge scores each answer from documents (1–5) against its sources; answers scored below the use case's confidence threshold go to human review before delivery |
| **Audit trail** | None | Per-request DynamoDB audit record; X-Ray trace per invocation; CloudWatch EMF metric per use case |
| **Cost control** | Uncapped — one misconfigured prompt can exhaust a budget | Per-user, per-use-case and overall daily token budgets, checked *before* any model is called. They limit spending but aren't a hard cap ([cost budgets](../guides/cost-budgets.md#what-a-refusal-covers)) |
| **Developer experience** | Write everything from scratch | All operations work via standard AWS CLI and CDK commands; optional Claude Code skills available for common tasks (`/add-use-case`, `/deploy`, `/debug-request`, `/troubleshoot-ingestion`) |
| **Human escalation** | Out of scope | WAIT_FOR_TASK_TOKEN Step Functions pattern; reviewers have 24 hours by default (`hitlTimeoutHours`) to approve or correct; they can add an approved answer to the use case's knowledge |
| **Long-running agents** | API Gateway 29 s timeout kills the request | Step Functions async execution returns 202 without waiting for the agent; client receives result via WebSocket push or polling |
| **Model failures** | First throttle or outage is a 5xx to the user | Automatic fallback model retry within the invocation; after repeated failures in 15 minutes, requests call that model's fallback first, until it recovers |
| **Model quality over time** | No evaluation | Nightly [RAGAS](../runbooks/ragas-evaluation.md#what-ragas-is)-style evaluation: each `simple-rag` use case with a golden dataset is asked its questions through its own retrieval, prompt and models, and its answers scored, with CloudWatch alarms and email alerts when scores drop |
| **Model retirement** | A retired model fails every call, and nobody sees the notice | A daily check of every model in use, from the settings and the use cases, against Bedrock's lifecycle; email alerts from the day a model turns Legacy until it's replaced ([Retirement alerts](../runbooks/bedrock-model-access.md#retirement-alerts)) |
| **Repeated queries** | Full LLM round-trip every time | Semantic cache answers a question close to one already answered without calling the answering model, which skips most of the cost and the wait |
| **Retrieval quality** | Fixed chunking | Semantic sentence-boundary chunking; approved answers that reviewers choose to add are searched along with the use case's documents |
| **Security** | Manually wired (if at all) | WAF, Cognito MFA, Bedrock Guardrails (PII redaction, topic deny, prompt injection), Comprehend pre-validation (language and PII), with Rekognition image moderation once requests can carry images |
| **Throttling** | A busy moment fails requests | Throttled calls between the platform's own components are retried with exponential back-off and jitter, and only where a retry can't do the work twice ([Retries and back-off](data-flows.md#retries-and-back-off)) |

The design choices reinforce each other: the judge drives HITL, which lets reviewers add approved answers for later questions to use. The semantic cache reduces latency *and* cost. Cost controls feed directly into the observability dashboards. Nothing is bolt-on — each layer was designed to compose with the others.

---

## System Context

The Accelerator sits between an organisation's users and Amazon Bedrock, adding the governance, quality, and cost-control layers that a raw Bedrock Lambda call does not provide. Three types of principal interact with it: users querying through the API (staff, and later customers), human reviewers acting on HITL escalations, and platform admins managing use-case configuration via the registry API.

```mermaid
flowchart TB
    EU(["Users\nstaff · customers (planned)"])
    HR(["Human Reviewers"])
    ADM(["Platform Admins"])

    subgraph Accelerator ["GenAI Platform Accelerator"]
        SEC["Security Layer\nCognito · WAF · API Gateway"]
        ORCH["Orchestration Layer\nruntime-router · circuit-breaker\ncost-enforcer · pre-validation"]
        RT["Runtime Layer\nsimple-rag · strands · managed-agent · pipeline"]
        QUAL["Quality Layer\nllm-judge · HITL SFN · semantic-cache"]
        STORE["Storage Layer\nDynamoDB · S3 · S3 Vectors, OpenSearch Serverless\nor a Bedrock Knowledge Base"]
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

Five platform stacks and three optional example stacks, deployed in dependency order. Each stack exposes typed outputs consumed by the stacks below it. No platform stack depends on an example: Orchestration takes the example Gateway's ID from `agentcoreGatewayId` in the config, as it would a Gateway of your own, and the example frontends' app client is one of the user pool's clients like any UI's, which the APIs accept without knowing it.

```mermaid
graph TD
    FO["Foundation\nVPC endpoints (serviceNetwork vpc) · S3 + ingestion/feedback SQS queues\nDynamoDB tables · OpenSearch Serverless or S3 Vectors\nBedrock Knowledge Base (bedrock-kb) · AgentCore Memory"]
    SEC["Security\nCognito user pool · WAF ACL\nBedrock Guardrails · AgentCore Identity"]
    KN["Knowledge\nRetrieval (inbound RAG) · LLM-as-Judge\nQuality exception · Feedback loop"]
    ORC["Orchestration\nAPI Gateway (REST + WebSocket) · authorizer\nRuntime router · All runtimes · AgentCore Runtime\nStep Functions (HITL + Agent Exec)\nUse-case registry · Semantic cache · Ingestion\nAppConfig circuit breakers"]
    OBS["Observability\nCloudWatch dashboard · Alarms\nNightly evaluation Lambda + schedule · Daily model lifecycle check · Bedrock invocation logging"]
    UC["Use Cases (example)\nUse case CDK constructs\n(seeded at deploy time)"]
    ET["Example Tools (example)\nAgentCore Gateway · Lambda tools · mock MCP server"]
    EF["Example Frontends (example)\nCognito app client for the example UIs"]

    FO --> SEC
    FO --> KN
    FO --> ORC
    FO --> OBS
    FO --> UC
    FO --> ET
    SEC --> KN
    SEC --> EF
    SEC --> ORC
    SEC --> OBS
    KN --> ORC
    ORC --> OBS
    ORC --> UC
    ET -.->|"agentcoreGatewayId, mcpServers (config)"| ORC
```

Deploy order in production: `Foundation → Security → Knowledge → Orchestration → Observability`, by name. ExampleTools, ExampleFrontends and UseCases are dev and test examples, never deployed to production. In dev and test with the examples, the order is Foundation and ExampleTools, then ExampleTools' outputs in the configuration, then Security, Knowledge, Orchestration and Observability, then ExampleFrontends and UseCases ([stack order](../guides/deployment.md#stack-order)).

---

## Component Map

| Layer | Components |
|---|---|
| **Security** | WAF, Cognito, API Gateway REST, API Gateway WebSocket, Bedrock Guardrails |
| **Orchestration** | runtime-router, circuit-breaker, cost-enforcer, pre-validation, use-case-registry, use-case-history, documents, semantic-cache |
| **Runtimes** | simple-rag *(sync)*, strands, managed-agent and pipeline *(async via SFN)* |
| **Async Execution** | agent-dispatcher, async-postprocessor, query-status, `<appName>-agent-execution` SFN |
| **Quality** | llm-judge, quality-exception, hitl-notifier, hitl-review-api, `<appName>-hitl-workflow` SFN |
| **Knowledge** | ingestion, inbound-rag, S3 Vectors or OpenSearch Serverless, or Bedrock Knowledge Bases, S3 |
| **Evaluation** | `model-eval` Lambda (Observability stack), asking each use case through the simple-rag runtime, judge model, a golden dataset per use case at `eval/{useCaseId}/golden-dataset.jsonl` |
| **Frontend** | use-case-chat *(React/Vite)*, hitl-review *(React/Vite)*, frontend/shared *(npm lib)* |
| **Storage** | DynamoDB (10 tables), S3 (knowledge and feedback buckets) |
| **Observability** | CloudWatch EMF, X-Ray, the `platform-health` CloudWatch dashboard, alarms, nightly eval EventBridge schedule, `model-lifecycle` Lambda (daily retirement check); every alarm is listed in [Alarms and Metrics](../guides/alarms-and-metrics.md) |

---

## DynamoDB Tables

| Table | Purpose | Key Schema |
|---|---|---|
| `<appName>-async-results` | Async agent execution results (TTL 24 h) | `requestId` |
| `<appName>-conversations` | Conversations: each session's owner record and turns; index `byUser` lists a caller's | `sessionId` · `turnIndex` |
| `<appName>-cost-budgets` | Daily token counters: overall, per user and per use case; also each model's failures in 5-minute slots, for the circuit | `budgetKey` (date- or slot-scoped) |
| `<appName>-hitl-queue` | Pending human reviews | `reviewId` |
| `<appName>-ingestion` | Document ingestion status | `documentId` |
| `<appName>-metrics` | Audit log per request (90-day expiry) | `pk=REQUEST#{id}` · `sk=timestamp` |
| `<appName>-semantic-cache` | Embedding vectors + validated answers | `cacheKey` · index `byNamespace` (`namespace`, `ttl`) |
| `<appName>-use-case-history` | Every change to a use case's settings, with who, when and the settings before and after; kept for good | `useCaseId` · `changeId` |
| `<appName>-use-case-registry` | Use case configuration + runtime routing; also a record of each use case deleted for good, under `deletion#{useCaseId}#{startedAt}` | `useCaseId` |
| `<appName>-ws-connections` | Active WebSocket connections for async result push (TTL 24 h) | `connectionId` |

---

## Architecture Decision Records

The [ADR index](adr/README.md) lists every architecture decision record with its status, date and a summary of what it decided.
