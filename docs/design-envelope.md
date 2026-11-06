# AWS GenAI Accelerator — Design Envelope

**Version:** 1.1 — 2026-11-06
**Audience:** Enterprise teams evaluating the accelerator for adoption

This document answers the question *"is this accelerator right for us?"* It defines what the platform is designed to do, the operational parameters it is tuned for, what it assumes from your existing environment, and what it deliberately does not own. Read this alongside the [Architecture ADRs](architecture/adr/) for the full picture.

---

## What it is

An AWS enterprise GenAI platform that provides a governed, multi-use-case AI framework sitting between raw Amazon Bedrock models and enterprise users. It is a **managed API layer**, not an application — consumers POST a query to a single endpoint, receive an answer from the appropriate runtime, and never touch Bedrock directly.

**Core capabilities:**

- Multi-use-case routing: a single API endpoint dispatches to the right runtime (RAG, Strands agent or pipeline) based on a registered use-case configuration
- Retrieval-augmented generation with streaming, conversation history, and semantic caching
- LLM-as-Judge quality validation with automatic HITL escalation when confidence falls below threshold
- Pre-validation (image moderation via Rekognition, PII and language detection via Comprehend)
- Bedrock Guardrails enforcing topic denials, PII handling, and competitor blocking
- Per-use-case daily token budgets, automatic model failover, and circuit-breaking
- Nightly RAGAS-style evaluation against a golden dataset
- Immutable audit log (DynamoDB) + structured observability (CloudWatch EMF + X-Ray)

---

## What it is not

| Not designed for | Why / alternative |
|---|---|
| Fine-tuning or pre-training models | Bedrock Custom Model Jobs or SageMaker serve this |
| Frontend / UX | The platform is a pure REST API — you bring the UI or client application |
| Real-time streaming data ingestion | Document ingestion is S3-triggered batch only |
| Multi-region active-active | Single-region; no cross-region DR built in |
| ETL / data lake pipelines | Bring your own ingestion pipeline to the S3 landing zone |
| Hyperscale public-facing workloads | Designed for enterprise internal use (hundreds to low thousands of concurrent users) |
| Replacing your compliance/governance layer | The platform delegates to your Landing Zone for network controls, CloudTrail, AWS Config, and SCPs |
| Multi-cloud | AWS-native (Bedrock, S3 Vectors or OpenSearch Serverless, DynamoDB, Cognito) |

---

## Scale envelope

These are the parameters the platform is designed and tested for. Operating outside them requires architectural changes (documented where relevant).

| Dimension | Design target | Notes |
|---|---|---|
| Concurrent users | 100 – 2,000 | API Gateway + Lambda scale horizontally; the constraint is Bedrock throughput |
| Use cases registered | Up to 50 | DynamoDB lookup per request; no meaningful limit in practice |
| Document chunks per index | Up to ~500k | S3 Vectors (default) and OpenSearch Serverless both scale past this; with OpenSearch Serverless, cost rises with index size |
| Semantic cache entries | Up to ~5,000 | O(n) DynamoDB scan — degrades past this; ADR-002 documents migration to kNN (FR-78) |
| Conversation turns | Up to 20 (configurable) | Controlled by `maxConversationTurns`; longer histories increase Bedrock input token cost |
| Global daily token budget (`globalDailyTokenBudget`) | 5,000,000 (configurable) | Enforced by `CostEnforcer`; split across use-cases via `dailyTokenBudget` per use case |
| Per-user daily token budget (`perUserDailyTokenBudget`) | 100,000 (configurable) | Enforced per `sub` claim; prevents runaway per-user usage |
| Max output tokens per response | 2,048 (configurable) | `maxTokens` in config; increase for long-form generation use cases |
| HITL reviewer window | 24 hours (configurable) | Step Functions `WAIT_FOR_TASK_TOKEN` timeout, set by `hitlTimeoutHours`; a change needs a deploy |
| Ingestion document size | Up to 50 MB per S3 object | Lambda memory 1,024 MB; larger files need chunked pre-processing |

---

## Latency targets

| Path | Target | Alarm threshold |
|---|---|---|
| Simple-RAG (sync, non-streaming) | P99 < 30s | CloudWatch alarm at 30s |
| Simple-RAG streaming (first token) | < 5s | Not separately alarmed |
| Strands / pipeline (async) | Returns 202 immediately; result available within 15s – 5 min | Alarm on failed executions (a step that times out ends the execution as failed) |
| Semantic cache hit | < 200ms (DynamoDB read) | Not separately alarmed |
| Pre-validation (Rekognition + Comprehend) | < 2s | Included in P99 above |

Latency is dominated by Bedrock inference time. Enabling semantic caching (default: on) eliminates Bedrock latency entirely for cache hits.

---

## Availability model

The platform inherits the availability of its constituent services:

| Component | AWS SLA |
|---|---|
| API Gateway | 99.95% |
| Lambda | 99.95% |
| DynamoDB | 99.999% |
| OpenSearch Serverless (if chosen) | 99.9% |
| Amazon Bedrock | 99.9% |

The default vector store, S3 Vectors, isn't listed; check its current SLA.

**No multi-region HA is built in.** A regional outage of Bedrock, the vector store or another service the platform uses will degrade or stop query processing. The automatic model failover feature (ADR-010) handles *model-level* failures, and the default `eu.` inference profiles route model calls across EU Regions (ADR-017), but nothing else fails over to another Region.

DynamoDB point-in-time recovery is enabled on the semantic cache, metrics (audit), use-case registry and conversations tables, so each can be restored to any second in the last 35 days. The HITL review queue doesn't have it yet (FR-50 in the [requirements](requirements.md)). RTO depends on your restoration procedure, which isn't written or automated yet (FR-77).

---

## Security posture

### Built into the platform

| Control | Implementation |
|---|---|
| Authentication | Cognito JWT, OIDC (any JWKS IdP), IAM SigV4, or API keys — selectable per deployment |
| Network perimeter | AWS WAF (OWASP managed rules + rate limiting) in front of the REST API in every network mode. The WebSocket API (`regional-waf` only) can't have WAF; `$connect` requires sign-in, and throttling is FR-43 |
| Input validation | Rekognition (image moderation), Comprehend (PII detection + language check) |
| Content policy | Bedrock Guardrails: topic deny, PII block/anonymise, competitor blocking, prompt injection, grounding checks |
| Audit | Immutable per-request audit record in DynamoDB (`genai-accelerator-metrics`); optional PII scrubbing via Comprehend |
| Network egress | Gateway endpoints for S3 and DynamoDB; interface endpoints for Bedrock Runtime, API Gateway (`execute-api`), Rekognition, Comprehend and Textract, plus OpenSearch Serverless when it's the backend. Calls to other AWS services — for example AppConfig, SNS, Step Functions, S3 Vectors, AgentCore, Bedrock Knowledge Bases and Prompt Management — leave through the VPC's NAT or other egress |
| IAM | Per-trust-boundary Lambda execution roles; no wildcard resource policies |
| Secrets | Model IDs, thresholds, and guardrail config are CDK config — no API keys in code |

### Assumed from your Landing Zone

The platform is designed to sit on top of an existing AWS Landing Zone. The following controls are **not duplicated** — they are expected to exist at the organisation level:

- CloudTrail organisation-level logging
- AWS Config rules for baseline resource compliance
- Service Control Policies (SCPs) for account-level guardrails
- Network baseline: VPC, subnets, NACLs, and any Transit Gateway or Direct Connect routing
- Security Hub standards (FSBP, CIS)
- GuardDuty threat detection

### Explicitly not provided

| Gap | Notes |
|---|---|
| Customer-managed KMS | Default uses AWS-owned/managed keys on DynamoDB, S3, S3 Vectors and OpenSearch Serverless. Add CMK per table/bucket if HIPAA or GDPR key control is required |
| HIPAA / PCI / FedRAMP compliance | The platform provides supporting controls — you are responsible for the full compliance posture |
| Network-level DLP | Content inspection at the network layer is outside scope |
| CloudFormation Guard rules | Compliance enforcement is expected from your Landing Zone's Config rules and SCPs |

---

## Cost model (indicative)

Costs are dominated by Bedrock inference. The largest fixed costs are the VPC interface endpoints and, if you choose it, OpenSearch Serverless; the default vector store, S3 Vectors, is pay-per-use. Semantic caching significantly reduces Bedrock spend for repetitive queries.

| Component | Typical cost driver |
|---|---|
| Bedrock inference | Model rate × input/output tokens. See [Amazon Bedrock pricing](https://aws.amazon.com/bedrock/pricing/) for the configured model (default Claude Sonnet 4.6) |
| S3 Vectors (default) | Pay per GB stored, per request and per query — small at enterprise internal volumes |
| OpenSearch Serverless (if chosen) | $0.24/OCU-hour (min 2 OCUs = ~$345/month with data) |
| VPC interface endpoints | ~$73/month for the five created today, whatever the traffic (FR-40 makes them conditional) |
| DynamoDB | PAY_PER_REQUEST — negligible at enterprise query volumes |
| Lambda | Arm64 + Graviton2 — negligible at enterprise query volumes |
| API Gateway | $3.50/million API calls |
| Semantic cache | Reduces repeat-query Bedrock cost by ~80% at >50% cache hit rate |

A deployment with moderate usage (50k queries/day, 40% cache hit rate) typically runs **$500–$2,000/month** depending on model choice and document index size. Use the `globalDailyTokenBudget` config to cap spend.

---

## Consumer pre-requisites

You must have the following before deploying:

| Pre-requisite | Notes |
|---|---|
| AWS Landing Zone | An existing VPC with private subnets and NAT (or equivalent egress), required in every network mode today; FR-40 would make it optional for `regional-waf` |
| Bedrock model access | Models are enabled on first call, but Claude needs Anthropic's one-time use-case form and an admin with AWS Marketplace permissions to make that first call. Check the configured models are still Active — see [Bedrock Model Access](runbooks/bedrock-model-access.md) |
| CDK bootstrap | `cdk bootstrap aws://{account}/{region}` in the target account |
| Cognito or OIDC IdP | Required for `cognito` (default) or `oidc` auth modes |
| Email addresses for alerts and reviews | `alarmEmailAddress` and `hitlNotificationEmail` receive SNS subscription emails to confirm after the first deploy; no SES setup is needed |
| Amazon Bedrock region | Not all Bedrock models are available in all regions — verify model availability before choosing a region |

Optional pre-requisites (features degrade gracefully without them):

| Optional | Feature affected |
|---|---|
| Golden dataset in S3 | Nightly RAGAS evaluation — alarms remain `INSUFFICIENT_DATA` without it |
| A Strands agent Lambda of your own | A `strands` use case runs in the shared AgentCore container unless it names its own agent Lambda (`strandsAgentFunctionName`), which must exist first |

---

## Explicitly out of scope

The following are design decisions, not gaps — the platform will not grow to cover these without a formal ADR:

- **Model fine-tuning or RLHF** — the platform is inference-only
- **Batch inference / asynchronous bulk processing** — Bedrock Batch Inference is a separate surface
- **Shipping vector stores beyond S3 Vectors, OpenSearch Serverless and Amazon Bedrock Knowledge Bases** — the platform doesn't include Pinecone, pgvector, self-managed Elasticsearch or others. Use them through a Bedrock Knowledge Base on that store (FR-80 in the [requirements](requirements.md)), or add a backend through the vector store interface (FR-79)
- **Identity provider management** — the platform integrates with your IdP, it does not operate one
- **Multi-tenant data isolation at the storage layer** — use-case namespacing is logical (index name + cache namespace), not physical storage isolation
- **Query quota management beyond daily token budgets** — no per-minute rate limiting at the application layer (WAF handles network-layer rate limiting)
- **Cross-account document ingestion** — the S3 trigger assumes documents land in the same account

---

## Related documents

| Document | Purpose |
|---|---|
| [CLAUDE.md](../CLAUDE.md) | Conventions, stack map, and operational runbook |
| [ADR index](architecture/adr/) | Architecture decision records — rationale for all significant design choices |
| [Architecture diagrams](architecture/) | Mermaid diagrams — request flows and data flows |
| [Configuration reference](configuration.md) | All `env.json` fields with types, defaults, and descriptions |
