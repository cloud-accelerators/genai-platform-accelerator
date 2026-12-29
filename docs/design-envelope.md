# GenAI Platform Accelerator — Design Envelope

**Version:** 1.9 — 26 Nov 2026
**Audience:** Enterprise teams evaluating the accelerator for adoption

This document answers the question *"is this accelerator right for us?"* It defines what the platform is designed to do, the operational parameters it is tuned for, what it assumes from your existing environment, and what it deliberately does not own. Read this alongside the [Architecture ADRs](architecture/adr/) for the full picture.

---

## What it is

An AWS enterprise GenAI platform that provides a governed, multi-use-case AI framework sitting between raw Amazon Bedrock models and enterprise users. It is a **managed API layer**, not an application — consumers POST a query to a single endpoint, receive an answer from the appropriate runtime, and never touch Bedrock directly.

Its purpose is to make every assistant safe and responsible by default. The controls for the risks every assistant faces, and the checks and records responsible use needs, sit between every assistant and the models, so no assistant goes without them ([Why a platform](../README.md#why-a-platform)).

One deployment can serve the organisation's own staff and its customers side by side: an HR assistant on the intranet next to a patient assistant in a customer portal and mobile app. See [Who it serves](#who-it-serves).

**Core capabilities:**

- Multi-use-case routing: a single API endpoint dispatches to the right runtime (RAG, Strands agent, managed agent or pipeline) based on a registered use-case configuration
- Retrieval-augmented generation with streaming, conversation history, and semantic caching
- LLM-as-Judge quality validation, with automatic human review (HITL) when an answer's score falls below the use case's confidence threshold
- Pre-validation (PII and language detection via Comprehend)
- Bedrock Guardrails enforcing topic denials, PII handling, and competitor blocking
- Per-use-case daily token budgets, automatic model failover, and circuit-breaking
- Nightly RAGAS-style evaluation of each Simple RAG use case that has a golden dataset
- Per-request audit log (DynamoDB) + structured observability (CloudWatch EMF + X-Ray)

---

## What it is not

| Not designed for | Why / alternative |
|---|---|
| ETL / data lake pipelines | Bring your own ingestion pipeline to the S3 landing zone |
| Fine-tuning or pre-training models | Bedrock Custom Model Jobs or SageMaker serve this |
| Frontend / UX | The platform is a pure REST API — you bring the UI or client application |
| Hyperscale consumer workloads | Designed for an organisation's staff and customers within the [scale envelope](#scale-envelope). Customer-facing use cases are in scope ([Who it serves](#who-it-serves)); tens of thousands of requests a second need a different design (multi-Region, provisioned model throughput, no synchronous Lambda chain) |
| Multi-cloud | AWS-native (Bedrock, S3 Vectors or OpenSearch Serverless, DynamoDB, Cognito) |
| Multi-region active-active | Single-region; no cross-region DR built in |
| Real-time streaming data ingestion | Document ingestion is S3-triggered batch only |
| Replacing your compliance/governance layer | The platform delegates to your Landing Zone for network controls, CloudTrail, AWS Config, and SCPs |

---

## Who it serves

Each use case has an audience: **internal** (the organisation's staff) or **external** (its customers, partners or the public). One deployment can hold both. What differs between them is who signs in and what data the answers hold, more than how many people use them.

| | Internal use case | External use case |
|---|---|---|
| Data in answers | Usually general | General, personal, or special-category (such as health) |
| Example | HR assistant: staff ask about leave and policy, from the intranet | Patient assistant: a healthcare provider's patients ask about services and their own appointments, from its portal and mobile app |
| Users | Hundreds to thousands of staff, signed in through the workforce identity provider | Many more registered users, signed in through a customer identity provider, but few active at once |
| What it needs | Access limited to the right staff groups | Its own sign-in, rate limits that can't be shared out by IP, a guardrail, a per-user cache for personal answers, and for health data the controls in [Regulated data](security.md#regulated-data) |

[ADR-022](architecture/adr/ADR-022-use-case-audience.md) (Proposed) makes the audience and data class something each use case declares, with the platform applying the controls each needs. Until it's built, an external use case can run only with care. Each remaining gap below is tracked in the [requirements](requirements.md):

| Needed for external use cases | Today |
|---|---|
| A customer closing their account has all their data erased | Only one session at a time can be deleted |
| Agent tools read only the signed-in user's own records | Built: tools get a caller assertion the platform signs, naming the user ([ADR-025](architecture/adr/ADR-025-caller-identity-for-tools.md)) |
| Customers and staff sign in through different identity providers | One identity provider per deployment |
| Escalations go only to that use case's reviewers | Every escalation goes to one reviewer address |
| Mobile apps keep working across releases | No stated API compatibility rule |
| Only allowed users reach a use case | Built: each use case's `allowedGroups` says which groups can ask it ([ADR-023](architecture/adr/ADR-023-roles-and-use-case-access.md)) |
| Only the deployment's own web origins | CORS allows any origin |
| Personal answers aren't shared | The semantic cache is shared by every user of a use case, though an answer that used an agent's tool is never cached; turn the cache off for personal use cases |
| Rate limits per user and per use case | Per-IP only, hardcoded at 1,000 requests in 5 minutes, which blocks a portal backend that calls from one IP |
| The user gets their reviewed answer | The decision shows in the user's conversation (`GET /sessions/{sessionId}`, as the example chat app shows it); only users an administrator subscribed are emailed |
| Users are told they're talking to an AI | No disclosure text or AI-generated flag in the response |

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
| Active users | 100 – 2,000 | API Gateway + Lambda scale horizontally; the constraint is Bedrock throughput and the account's Lambda concurrency. Registered users can be many more |
| Conversation turns | Up to 20 (configurable) | Controlled by `maxConversationTurns`; longer histories increase Bedrock input token cost |
| Document chunks per index | Up to ~500k | S3 Vectors (default) and OpenSearch Serverless both scale past this; with OpenSearch Serverless, cost rises with index size |
| Global daily token budget (`globalDailyTokenBudget`) | 5,000,000 (configurable) | Enforced by `CostEnforcer`; split across use-cases via `dailyTokenBudget` per use case |
| HITL reviewer window | 24 hours (configurable) | Step Functions `WAIT_FOR_TASK_TOKEN` timeout, set by `hitlTimeoutHours`; a change needs a deploy |
| Ingestion document size | Up to 50 MB per S3 object | Lambda memory 1,024 MB; larger files need chunked pre-processing |
| Max output tokens per response | 2,048 (configurable) | `maxTokens` in config; increase for long-form generation use cases |
| Per-user daily token budget (`perUserDailyTokenBudget`) | 100,000 (configurable) | Enforced per `sub` claim; prevents runaway per-user usage |
| Query rate | 20 requests a second sustained, bursts to 100 | About 2,000 active users each asking a question every two minutes. The API stage throttle (100 a second, burst 200) is the ceiling today, hardcoded. See [From users to load](#from-users-to-load) |
| Semantic cache entries | Up to 5,000 unexpired for each use case | Each lookup compares all of them, so it slows down and costs more as they grow. Past 5,000, those that expire first are skipped, and `CacheEntriesSkipped` counts those lookups. Not measured on a deployment at this size. ADR-002 describes moving to a vector index |
| Use cases registered | Up to 200 | Each query reads its use case by key, so the count doesn't slow queries. The limit is running them: each needs an owner, documents, a golden dataset and reviewers, and past a few dozen teams need to administer their own. Each one with a golden dataset also adds a nightly evaluation run. Cached answers for one use case don't slow another's lookups |

### From users to load

Size a deployment by requests a second, not users:

1. **Requests a second** = active users in the busiest hour × questions per user in that hour ÷ 3,600.
2. **Lambda concurrency** ≈ requests a second × seconds per answer × 2–3, because a sync query keeps the runtime router and the runtime running throughout, and retrieval and the judge part of the time. Compare it with the account's Lambda concurrent executions quota: 1,000 by default, and as low as 10 in a new account. At the quota, Lambda refuses new invocations. Inside the platform these are retried: a runtime or pipeline step, and a runtime's call to `inbound-rag`, for 7.5 to 11 seconds (counted by the `RuntimeInvokeThrottled` metric), and a Step Functions task for up to about 30 seconds. At the front door nothing can retry for you: when API Gateway can't start the runtime router, the client gets `500 Internal server error` and should try again. Raise the quota rather than rely on retries; [Retries and back-off](architecture/data-flows.md#retries-and-back-off) lists every retry.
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
| Pre-validation (Comprehend) | < 2s | Included in the simple-RAG P99 |
| Semantic cache hit | < 200ms (DynamoDB read) | Not separately alarmed |
| Simple-RAG (sync, non-streaming) | P99 < 30s | CloudWatch alarm at 30s |
| Simple-RAG streaming, when the judge or human review is off (first token) | < 5s | Not separately alarmed |
| Strands, managed agent and pipeline (async) | Returns 202 once the router has made its checks, without waiting for the agent; result available within 15s – 5 min | Alarm on failed executions (a step that times out ends the execution as failed) |

Latency is dominated by Bedrock inference time. Enabling semantic caching (default: on) eliminates Bedrock latency entirely for cache hits.

---

## Availability model

The platform inherits the availability of its constituent services:

| Component | AWS SLA |
|---|---|
| Amazon Bedrock | 99.9% |
| API Gateway | 99.95% |
| DynamoDB | 99.999% |
| Lambda | 99.95% |
| OpenSearch Serverless (if chosen) | 99.9% |

The default vector store, S3 Vectors, isn't listed; check its current SLA.

**No multi-region HA is built in.** A regional outage of Bedrock, the vector store or another service the platform uses will degrade or stop query processing. The automatic model failover feature (ADR-010) handles *model-level* failures, and the default `eu.` inference profiles route model calls across EU Regions (ADR-017), but nothing else fails over to another Region.

DynamoDB point-in-time recovery is enabled on the conversations, metrics (audit), review queue, semantic cache, use-case history and use-case registry tables, so each can be restored to any second in the last 35 days. The other tables don't have it: they hold counters, connections and agent results that expire within days, or document ingestion records, which uploading the documents again rebuilds. The knowledge and feedback buckets keep old versions of files for 90 days, and vector indexes are rebuilt from the documents. The steps are in [Restoring Data](runbooks/restoring-data.md). They're run by hand, so how long a restore takes depends on how soon someone starts it and how much there is to restore.

---

## Security posture

The platform builds in sign-in (Cognito, OIDC, IAM or API keys), AWS WAF, input checks, Bedrock Guardrails, an audit record of every request and least-privilege IAM roles. It relies on your Landing Zone for CloudTrail, AWS Config, SCPs, Security Hub, GuardDuty and the network baseline. It can encrypt every store with a customer managed key, one it creates or your own. The main gaps for regulated workloads: audit records that aren't tamper-proof and are kept for 90 days, and no pattern for credentials to systems outside AWS.

The full detail, including what regulated data needs, is in [Security](security.md).

---

## Cost model (indicative)

Costs are dominated by Bedrock inference, which grows with every question answered. The largest fixed costs are the VPC interface endpoints, with `serviceNetwork: "vpc"`, and OpenSearch Serverless if you choose it; the default vector store, S3 Vectors, is pay-per-use. The cost of each step of a question, and worked examples for dev and small production, are in [Running costs](running-costs.md).

| Component | Typical cost driver |
|---|---|
| API Gateway | $3.50/million API calls |
| Bedrock Guardrails + Comprehend | About $0.001–0.002 per answer for Guardrails, and $0.0006 per question for pre-validation |
| Bedrock inference | Model rate × input/output tokens: about $0.01–0.02 per answer with Claude Sonnet 4.6, plus $0.002–0.005 for a Claude Haiku 4.5 judge, on the models you choose. See [Amazon Bedrock pricing](https://aws.amazon.com/bedrock/pricing/) |
| CloudWatch metrics | Some metrics carry a use case dimension, so the custom-metric charge grows with each use case |
| DynamoDB | PAY_PER_REQUEST. Small, except semantic cache lookups: each one reads the vectors of the use case's unexpired cached answers, up to 5,000, so at high volume a busy use case's can cost hundreds of dollars a month (ADR-002 describes moving them to a vector index) |
| Lambda | Arm64 + Graviton2 — negligible at enterprise query volumes |
| OpenSearch Serverless (if chosen) | $0.24/OCU-hour (min 2 OCUs = ~$345/month with data) |
| S3 Vectors (default) | Pay per GB stored, per request and per query — small at enterprise internal volumes |
| Semantic cache | Each hit skips the model, judge and Guardrails, so a 40% hit rate cuts those costs by about 40% |
| VPC interface endpoints | None with `serviceNetwork: "public"`. With `"vpc"`, ~$15/month each, whatever the traffic, created only when a feature uses them: ~$45/month for the three created with the other settings at their defaults, ~$60/month in the private network modes. `"vpc"` also needs a NAT or other egress from your Landing Zone |

A deployment with moderate usage (50,000 questions a day, 40% answered from the cache, `simple-rag` answered by Claude Sonnet 4.6 and judged by Claude Haiku 4.5) runs roughly **$13,000–27,000/month**: about $8,000–18,000 for the answering model, $2,000–5,000 for the judge, $2,000–3,000 for Guardrails and pre-validation, up to $800–1,000 for cache lookups (if most questions are for one use case), and a few hundred dollars for everything else. The answering model is the biggest lever: a cheaper model, a higher cache hit rate or shorter answers lower the total most. Use `globalDailyTokenBudget` to limit spending (it isn't a hard cap).

---

## Consumer pre-requisites

You must have the following before deploying:

| Pre-requisite | Notes |
|---|---|
| A machine to deploy from | Node.js, Python, the AWS CLI and Docker, running: the deploy builds some Lambda packages and the Strands agent's container image in Docker ([deployment guide](guides/deployment.md#before-you-start)) |
| Amazon Bedrock region | Not all Bedrock models are available in all regions — verify model availability before choosing a region |
| API Gateway CloudWatch Logs role | An account-wide setting, once per Region; Landing Zones often set it already. Without it, the Orchestration deploy fails ([deployment guide](guides/deployment.md#api-gateway-cloudwatch-logs-role)) |
| AWS Landing Zone | An existing VPC with private subnets and NAT (or equivalent egress), unless the deployment uses `serviceNetwork: "public"`, which needs no VPC and is allowed only with `regional-waf` and without OpenSearch Serverless |
| Bedrock model access | Models are enabled on first call, but Claude needs Anthropic's one-time use-case form and an admin with AWS Marketplace permissions to make that first call. Check the configured models are still Active — see [Bedrock Model Access](runbooks/bedrock-model-access.md) |
| CDK bootstrap | `cdk bootstrap aws://{account}/{region}` in the target account |
| Cognito or OIDC IdP | Required for `cognito` (default) or `oidc` auth modes |
| Email addresses for alerts and reviews | `alarmEmailAddress` and `hitlNotificationEmail` receive SNS subscription emails to confirm after the first deploy; no SES setup is needed |
| Lambda and Bedrock quotas | Lambda concurrent executions and Bedrock tokens and requests per minute big enough for the expected load — see [From users to load](#from-users-to-load). Raise them through Service Quotas |

Optional pre-requisites (features degrade gracefully without them):

| Optional | Feature affected |
|---|---|
| A golden dataset per use case in S3 | Nightly RAGAS evaluation. A use case without one isn't evaluated, and the evaluation alarms show OK; only the dashboard's count of use cases without a dataset shows the gap |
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
| [ADR index](architecture/adr/) | Architecture decision records — rationale for all significant design choices |
| [Architecture diagrams](architecture/) | Mermaid diagrams — request flows and data flows |
| [Configuration reference](configuration.md) | All `env.<env>.json` fields with types, defaults, and descriptions |
| [Runbooks](runbooks/README.md) | What to do when something goes wrong in operation |
| [Running costs](running-costs.md) | The cost of each step of a question, and worked examples |
| [Security](security.md) | Controls, Landing Zone assumptions, secrets, audit records, gaps and regulated data |
