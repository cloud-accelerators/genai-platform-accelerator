# AWS GenAI Accelerator — Design Envelope

**Version:** 1.4 — 07-11-2026
**Audience:** Enterprise teams evaluating the accelerator for adoption

This document answers the question *"is this accelerator right for us?"* It defines what the platform is designed to do, the operational parameters it is tuned for, what it assumes from your existing environment, and what it deliberately does not own. Read this alongside the [Architecture ADRs](architecture/adr/) for the full picture.

---

## What it is

An AWS enterprise GenAI platform that provides a governed, multi-use-case AI framework sitting between raw Amazon Bedrock models and enterprise users. It is a **managed API layer**, not an application — consumers POST a query to a single endpoint, receive an answer from the appropriate runtime, and never touch Bedrock directly.

One deployment can serve the organisation's own staff and its customers side by side: an HR assistant on the intranet next to a patient assistant in a customer portal and mobile app. See [Who it serves](#who-it-serves).

**Core capabilities:**

- Multi-use-case routing: a single API endpoint dispatches to the right runtime (RAG, Strands agent or pipeline) based on a registered use-case configuration
- Retrieval-augmented generation with streaming, conversation history, and semantic caching
- LLM-as-Judge quality validation with automatic HITL escalation when confidence falls below threshold
- Pre-validation (image moderation via Rekognition, PII and language detection via Comprehend)
- Bedrock Guardrails enforcing topic denials, PII handling, and competitor blocking
- Per-use-case daily token budgets, automatic model failover, and circuit-breaking
- Nightly RAGAS-style evaluation against a golden dataset
- Per-request audit log (DynamoDB) + structured observability (CloudWatch EMF + X-Ray)

---

## What it is not

| Not designed for | Why / alternative |
|---|---|
| Fine-tuning or pre-training models | Bedrock Custom Model Jobs or SageMaker serve this |
| Frontend / UX | The platform is a pure REST API — you bring the UI or client application |
| Real-time streaming data ingestion | Document ingestion is S3-triggered batch only |
| Multi-region active-active | Single-region; no cross-region DR built in |
| ETL / data lake pipelines | Bring your own ingestion pipeline to the S3 landing zone |
| Hyperscale consumer workloads | Designed for an organisation's staff and customers within the [scale envelope](#scale-envelope). Customer-facing use cases are in scope ([Who it serves](#who-it-serves)); tens of thousands of requests a second need a different design (multi-Region, provisioned model throughput, no synchronous Lambda chain) |
| Replacing your compliance/governance layer | The platform delegates to your Landing Zone for network controls, CloudTrail, AWS Config, and SCPs |
| Multi-cloud | AWS-native (Bedrock, S3 Vectors or OpenSearch Serverless, DynamoDB, Cognito) |

---

## Who it serves

Each use case has an audience: **internal** (the organisation's staff) or **external** (its customers, partners or the public). One deployment can hold both. What differs between them is who signs in and what data the answers hold, more than how many people use them.

| | Internal use case | External use case |
|---|---|---|
| Example | HR assistant: staff ask about leave and policy, from the intranet | Patient assistant: a healthcare provider's patients ask about services and their own appointments, from its portal and mobile app |
| Users | Hundreds to thousands of staff, signed in through the workforce identity provider | Many more registered users, signed in through a customer identity provider, but few active at once |
| Data in answers | Usually general | General, personal, or special-category (such as health) |
| What it needs | Access limited to the right staff groups | Its own sign-in, rate limits that can't be shared out by IP, a guardrail, a per-user cache for personal answers, and for health data the controls in [Regulated data](#regulated-data) |

[ADR-022](architecture/adr/ADR-022-use-case-audience.md) (Proposed) makes the audience and data class something each use case declares, with the platform applying the controls each needs. Until it's built, an external use case can run only with care. Each gap below is tracked in the [requirements](requirements.md):

| Needed for external use cases | Today |
|---|---|
| Only allowed users reach a use case | Any signed-in user can query any use case |
| Customers and staff sign in through different identity providers | One identity provider per deployment |
| Personal answers aren't shared | The semantic cache is shared by every user of a use case; turn it off for personal use cases |
| Rate limits per user and per use case | Per-IP only, hardcoded at 1,000 requests in 5 minutes, which blocks a portal backend that calls from one IP |
| Only the deployment's own web origins | CORS allows any origin |
| Agent tools read only the signed-in user's own records | No pattern for acting as the user |
| Mobile apps keep working across releases | No stated API compatibility rule |
| Escalations go only to that use case's reviewers | Every escalation goes to one reviewer address |
| The user gets their reviewed answer | Only users an administrator subscribed hear the outcome |
| Users are told they're talking to an AI | No disclosure text or AI-generated flag in the response |
| A customer closing their account has all their data erased | Only one session at a time can be deleted |

### When to use a separate deployment

Mixing audiences is supported, not required. Use a separate deployment, in its own account, when a use case:

- needs its own compliance boundary, for example a healthcare service under HIPAA or the NHS DSP Toolkit, and you don't want the whole shared platform in scope
- needs a stronger availability promise than the others
- would use enough model quota or capacity to crowd out the rest.

---

## Scale envelope

These are the parameters the platform is designed for. They haven't been load-tested yet. Operating outside them requires architectural changes (documented where relevant).

| Dimension | Design target | Notes |
|---|---|---|
| Query rate | 20 requests a second sustained, bursts to 100 | About 2,000 active users each asking a question every two minutes. The API stage throttle (100 a second, burst 200) is the ceiling today, hardcoded. See [From users to load](#from-users-to-load) |
| Active users | 100 – 2,000 | API Gateway + Lambda scale horizontally; the constraint is Bedrock throughput and the account's Lambda concurrency. Registered users can be many more |
| Use cases registered | Up to 200 | Each query reads its use case by key, so the count doesn't slow queries. The limit is running them: each needs an owner, documents, a golden dataset and reviewers, and past a few dozen teams need to administer their own. More use cases also fill the shared semantic cache faster, and nightly evaluation scores one dataset, not each use case |
| Document chunks per index | Up to ~500k | S3 Vectors (default) and OpenSearch Serverless both scale past this; with OpenSearch Serverless, cost rises with index size |
| Semantic cache entries | Up to ~5,000 | O(n) DynamoDB scan — degrades past this; ADR-002 documents migration to kNN |
| Conversation turns | Up to 20 (configurable) | Controlled by `maxConversationTurns`; longer histories increase Bedrock input token cost |
| Global daily token budget (`globalDailyTokenBudget`) | 5,000,000 (configurable) | Enforced by `CostEnforcer`; split across use-cases via `dailyTokenBudget` per use case |
| Per-user daily token budget (`perUserDailyTokenBudget`) | 100,000 (configurable) | Enforced per `sub` claim; prevents runaway per-user usage |
| Max output tokens per response | 2,048 (configurable) | `maxTokens` in config; increase for long-form generation use cases |
| HITL reviewer window | 24 hours (configurable) | Step Functions `WAIT_FOR_TASK_TOKEN` timeout, set by `hitlTimeoutHours`; a change needs a deploy |
| Ingestion document size | Up to 50 MB per S3 object | Lambda memory 1,024 MB; larger files need chunked pre-processing |

### From users to load

Size a deployment by requests a second, not users:

1. **Requests a second** = active users in the busiest hour × questions per user in that hour ÷ 3,600.
2. **Lambda concurrency** ≈ requests a second × seconds per answer × 2–3, because a sync query keeps the runtime router and the runtime running throughout, and retrieval and the judge part of the time. Compare it with the account's Lambda concurrent executions quota: 1,000 by default, and as low as 10 in a new account. At the quota, Lambda refuses new invocations. Inside the platform these are retried: a runtime or pipeline step for 7.5 to 11 seconds (counted by the `RuntimeInvokeThrottled` metric), and a Step Functions task for up to about 30 seconds. At the front door nothing can retry for you: when API Gateway can't start the runtime router, the client gets `500 Internal server error` and should try again. Raise the quota rather than rely on retries; [Retries and back-off](architecture/data-flows.md#retries-and-back-off) lists every retry.
3. **Model tokens a minute** ≈ requests a second × 60 × (1 − cache hit rate) × tokens per answer, counting the judge's call as well as the answer's. Compare it with the account's Bedrock tokens-per-minute and requests-per-minute quotas for each configured model and inference profile.

Both quotas can be raised through Service Quotas; ask well before go-live, since an increase isn't immediate.

| Example | Busiest hour | Requests a second | Lambda concurrency (assumed 15 seconds per answer) | Model tokens a minute (assumed 6,000 tokens per answer, 40% cache hits) |
|---|---|---|---|---|
| HR assistant, 10,000 staff | 1,000 staff ask 3 questions | ~1 | ~25–40 | ~0.2 million |
| Patient assistant, 1,000,000 registered patients | 3,000 patients (2% active that day, 15% of them in the busiest hour) ask 5 questions | ~4 | ~125–190 | ~0.9 million |
| The design target | — | 20 | ~600–900 | ~4.3 million |

Tokens per answer depend on the prompt, the retrieved chunks, the conversation history and the judge; measure yours from the audit log before relying on these figures.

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

DynamoDB point-in-time recovery is enabled on the semantic cache, metrics (audit), use-case registry and conversations tables, so each can be restored to any second in the last 35 days. The HITL review queue doesn't have it yet. RTO depends on your restoration procedure, which isn't written or automated yet.

---

## Security posture

### Built into the platform

| Control | Implementation |
|---|---|
| Authentication | Cognito JWT, OIDC (any JWKS IdP), IAM SigV4, or API keys — selectable per deployment |
| Network perimeter | AWS WAF (OWASP managed rules + rate limiting) in front of the REST API in every network mode. The WebSocket API (`regional-waf` only) can't have WAF; `$connect` requires sign-in, and the stage has no throttling of its own |
| Input validation | Rekognition (image moderation), Comprehend (PII detection + language check) |
| Content policy | Bedrock Guardrails: topic deny, PII block/anonymise, competitor blocking, prompt injection, grounding checks |
| Audit | Per-request audit record in DynamoDB (`genai-accelerator-metrics`), kept 90 days; optional PII scrubbing via Comprehend. Not tamper-proof: platform Lambdas can update and delete records |
| Network egress | With `serviceNetwork: "public"`, the Lambdas run outside any VPC and call AWS services over their public endpoints (TLS, IAM-signed). With the default `"vpc"`: gateway endpoints for S3 and DynamoDB; interface endpoints for Bedrock Runtime and Textract, plus Comprehend when pre-validation or PII scrubbing is on, API Gateway (`execute-api`) in the private network modes, and OpenSearch Serverless when it's the backend. Calls to other AWS services — for example Rekognition, AppConfig, SNS, Step Functions, S3 Vectors, AgentCore, Bedrock Knowledge Bases and Prompt Management — leave through the VPC's NAT or other egress |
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
| HIPAA / PCI / FedRAMP compliance | The platform provides supporting controls — you are responsible for the full compliance posture. See [Regulated data](#regulated-data) |
| Network-level DLP | Content inspection at the network layer is outside scope |
| CloudFormation Guard rules | Compliance enforcement is expected from your Landing Zone's Config rules and SCPs |

### Regulated data

A use case whose answers hold health or other special-category data needs more than the defaults. Before accepting one:

- **Agreements:** for HIPAA, accept the AWS Business Associate Addendum in AWS Artifact, and use only HIPAA-eligible services. Check each service the deployment uses against AWS's HIPAA eligible services list; newer ones, such as S3 Vectors and AgentCore, may not be on it yet.
- **Keys:** use customer-managed KMS keys, which the stacks don't support yet.
- **Where the data goes:** turn on audit PII scrubbing and turn the semantic cache off (a per-user cache isn't built yet). Review emails include the question and draft answer, so keep human review off until they carry only a link.
- **Retention:** audit records expire after 90 days, shorter than most health-record rules.
- **Clinical safety:** in the UK, a patient-facing assistant needs a clinical safety case (DCB0129 and DCB0160) and the NHS DSP Toolkit; whether it counts as a medical device is the deployer's assessment.

A checked baseline and a full guide are planned (see the [requirements](requirements.md)).

---

## Cost model (indicative)

Costs are dominated by Bedrock inference. The largest fixed costs are the VPC interface endpoints, with `serviceNetwork: "vpc"`, and OpenSearch Serverless if you choose it; the default vector store, S3 Vectors, is pay-per-use. Semantic caching significantly reduces Bedrock spend for repetitive queries.

| Component | Typical cost driver |
|---|---|
| Bedrock inference | Model rate × input/output tokens. See [Amazon Bedrock pricing](https://aws.amazon.com/bedrock/pricing/) for the configured model (default Claude Sonnet 4.6) |
| S3 Vectors (default) | Pay per GB stored, per request and per query — small at enterprise internal volumes |
| OpenSearch Serverless (if chosen) | $0.24/OCU-hour (min 2 OCUs = ~$345/month with data) |
| VPC interface endpoints | None with `serviceNetwork: "public"`. With `"vpc"`, ~$15/month each, whatever the traffic, created only when a feature uses them: ~$44/month for the three a default deployment creates, ~$58/month in the private network modes. `"vpc"` also needs a NAT or other egress from your Landing Zone |
| DynamoDB | PAY_PER_REQUEST — negligible at enterprise query volumes |
| Lambda | Arm64 + Graviton2 — negligible at enterprise query volumes |
| API Gateway | $3.50/million API calls |
| CloudWatch metrics | Some metrics carry a use case dimension, so the custom-metric charge grows with each use case |
| Semantic cache | Reduces repeat-query Bedrock cost by ~80% at >50% cache hit rate |

A deployment with moderate usage (50k queries/day, 40% cache hit rate) typically runs **$500–$2,000/month** depending on model choice and document index size. Use the `globalDailyTokenBudget` config to cap spend.

---

## Consumer pre-requisites

You must have the following before deploying:

| Pre-requisite | Notes |
|---|---|
| AWS Landing Zone | An existing VPC with private subnets and NAT (or equivalent egress), unless the deployment uses `serviceNetwork: "public"`, which needs no VPC and is allowed only with `regional-waf` and without OpenSearch Serverless |
| Lambda and Bedrock quotas | Lambda concurrent executions and Bedrock tokens and requests per minute big enough for the expected load — see [From users to load](#from-users-to-load). Raise them through Service Quotas |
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
- **Shipping vector stores beyond S3 Vectors, OpenSearch Serverless and Amazon Bedrock Knowledge Bases** — the platform doesn't include Pinecone, pgvector, self-managed Elasticsearch or others. Using them through a Bedrock Knowledge Base on that store, or adding a backend through a vector store extension point, is planned
- **Identity provider management** — the platform integrates with your IdP, it does not operate one
- **Multi-tenant data isolation at the storage layer** — use-case namespacing is logical (index name + cache namespace), not physical storage isolation. Give each customer organisation with its own documents its own use case
- **A quota service beyond budgets and rate limits** — daily token budgets, plus planned per-minute limits per user and per use case, are the limits the platform will have; no tiers, plans or billing
- **Cross-account document ingestion** — the S3 trigger assumes documents land in the same account

---

## Related documents

| Document | Purpose |
|---|---|
| [CLAUDE.md](../CLAUDE.md) | Conventions, stack map, and operational runbook |
| [ADR index](architecture/adr/) | Architecture decision records — rationale for all significant design choices |
| [Architecture diagrams](architecture/) | Mermaid diagrams — request flows and data flows |
| [Configuration reference](configuration.md) | All `env.json` fields with types, defaults, and descriptions |
