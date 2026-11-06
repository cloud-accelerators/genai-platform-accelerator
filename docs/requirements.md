# AWS GenAI Accelerator — Requirements Specification

**Version:** 1.6 — 2026-11-06

What the platform must do, what's built and what's still to do. Statuses reflect `main`: a PR that delivers a requirement, or part of one, updates its status in the same change.

| Version | Date | Requirement change |
|---|---|---|
| 1.0 | 2026-09-15 | Original scope: ADR-001–016 and the [design envelope](design-envelope.md) v1.0 |
| 1.1 | 2026-09-30 | Default models move to EU cross-Region inference profiles (ADR-017) |
| 1.2 | 2026-10-04 | Agent Skills for Strands proposed (ADR-018, FR-73) |
| 1.3 | 2026-11-03 | Bedrock Knowledge Bases become a backend each use case can choose (ADR-019) |
| 1.4 | 2026-11-04 | `bedrock-agent` runtime removed; AgentCore harness runtime added (ADR-020, FR-41) |
| 1.5 | 2026-11-06 | Requirements written up as this document, replacing the README roadmap; resources and stacks named after `appName`; gaps found in the code added as FR-39, FR-50, FR-64 and FR-66 |
| 1.6 | 2026-11-06 | Requirements numbered in one sequence with no phase in the ID (FR-1 … FR-74, NFR-1 … NFR-18); this document is the roadmap, and roadmap numbers are retired |

Versions 1.0–1.4 record changes to the requirements before this document was written; they're taken from the ADRs of the same dates. This document starts at 1.5.

**Changing this document.** Bump the minor version and add a row when a requirement is added, removed or reprioritised, or a phase changes; a new ADR usually means one. A status change alone doesn't need a new version.

**IDs.** Every requirement has a permanent ID, numbered in one sequence (FR-1, FR-2 … and NFR-1, NFR-2 …), with no phase in it. Its phase is the table it sits in: reprioritising a requirement moves its row, and its ID stays. A new requirement takes the next free number, now FR-75; a removed one moves to §13 and its ID isn't reused.

## Glossary

- **Use case**: one registered application of the platform — a system prompt, a runtime, a knowledge index and its settings — identified by `useCaseId` and stored in the registry. Registered at runtime through `POST /registry`, with no deploy.
- **Runtime**: how a use case answers. `simple-rag` (retrieve, then answer, synchronously), `strands` (an agent with tools, asynchronously) or `pipeline` (use cases chained in sequence, asynchronously).
- **Runtime router**: the entry point for every query; runs the checks below, then dispatches to the use case's runtime.
- **Sync / async**: `simple-rag` answers in the response; `strands` and `pipeline` return `202` and a `requestId`, and the answer is polled from `GET /query/{requestId}` or pushed over the WebSocket.
- **Judge**: the LLM-as-Judge that scores every answer from 1 to 5 against its sources before it's returned.
- **HITL (human in the loop)**: escalation of an answer scored below the use case's `judgeConfidenceThreshold` to a human reviewer, who approves (optionally with a corrected answer) or rejects it.
- **Correction**: an approved reviewer answer, indexed back into the use case's knowledge by the feedback loop.
- **Semantic cache**: stored answers matched by embedding similarity, scoped to one use case (its **namespace**).
- **Session**: one user's conversation with one use case; its turns give multi-turn context.
- **Token budget**: a daily limit on tokens — global, per user and per use case — checked before any model call.
- **Circuit breaker / failover**: AppConfig feature flags, including the switch to the fallback model after repeated model failures.
- **Guardrail**: the Amazon Bedrock Guardrail applied to questions and answers (topic denial, PII, prompt attacks, grounding).
- **Pre-validation**: Rekognition and Comprehend checks on a request before it reaches a model.
- **Vector store backend**: where a use case's chunks live — S3 Vectors (default), OpenSearch Serverless or an Amazon Bedrock Knowledge Base. A use case's **knowledge index** names its index within it.
- **Golden dataset**: curated questions and expected answers for a use case, scored by the nightly evaluation.
- **`appName`**: the deployment's name; it starts every resource and stack name. One deployment per AWS account.

## 1. Vision

A governed, multi-use-case GenAI layer between Amazon Bedrock and enterprise users, deployed into an existing AWS Landing Zone. It's an accelerator, not a product: it gives a delivery team the infrastructure and governance a production GenAI service needs — authentication, guardrails, cost limits, quality checks, human review, audit and observability — so their effort goes into the use cases, the knowledge and the evaluation criteria.

The platform is a REST API. New use cases are data, registered at runtime; runtimes are pluggable behind one router; models are configuration, called through the model-agnostic Converse API. Who it's for, what it's designed to carry and what it deliberately isn't are in the [design envelope](design-envelope.md) and the README's [What it is](../README.md#-what-it-is).

## 2. Phasing & Priorities

| Phase | Scope |
|---|---|
| **A** | **Core platform — built.** Everything released so far (v0.1–v0.3): the three runtimes, ingestion, retrieval, judge, human review, guardrails, cost controls, auth and network modes, observability and the examples. |
| **B** | **Before first real users.** Gaps that make the platform unsafe or unsupportable for real users: access roles, model retirement alerts, a repeatable container build and complete erasure. Nothing here is optional before production. |
| **C** | **Architecture improvements.** Cost, security depth, retrieval quality and new runtimes — wanted, but a deployment can go live without them. |
| **D** | **Completeness and polish.** Enterprise depth and nice-to-haves: build each when a deployment needs it, not speculatively. |

**Current order of work:** FR-40 (conditional VPC endpoints and a public service network), then FR-41 (AgentCore harness runtime), then FR-38 (build the Strands container in CDK). FR-36 and FR-37 are needed before the first real users, whatever else is in progress.

**Statuses:** **Done** — built and on `main`. **Partial** — some of it is built; the description says what's missing. **Not started.**

## 3. User Flow Requirements

The flows are drawn as sequence diagrams in [Request flows](architecture/request-flows.md) (sync query, async query, human review) and [Data flows](architecture/data-flows.md) (ingestion, retrieval, nightly evaluation). In outline:

**FR-Flow1 — Register a use case.** An administrator registers a use case through `POST /registry`; it's usable at once, with no deploy. Deregistering keeps the record, inactive, and it can be registered again.

**FR-Flow2 — Add knowledge.** Documents uploaded to `documents/{useCaseId}/` in the knowledge bucket are chunked, embedded and indexed into the use case's backend, or synced into the Knowledge Base, with no other step.

**FR-Flow3 — Ask a question (sync).** A signed-in user sends `POST /query?useCaseId=…`. The router applies the circuit breaker, budgets, pre-validation, registry lookup and cache; the runtime retrieves and answers; the judge scores the answer; the user gets the answer, its sources and the score.

**FR-Flow4 — Ask an agent (async).** For `strands` and `pipeline`, the user gets `202` and a `requestId` at once, then polls `GET /query/{requestId}` or receives the result on their WebSocket connection.

**FR-Flow5 — Human review.** An answer scored below the threshold is escalated: the user is told an expert will review it, and the reviewers are notified. A reviewer approves, optionally with a corrected answer, or rejects; an approved correction is indexed into the use case's knowledge.

**FR-Flow6 — Erase a session.** A user deletes their conversation with `DELETE /sessions/{sessionId}`.

## 4. Data Contract & Public Boundary

Each part of the contract has one home, and this document doesn't repeat it:

| Contract | Defined in |
|---|---|
| API: endpoints, request and response shapes, async and WebSocket behaviour, idempotency | README [API reference](../README.md#-api-reference) |
| Deployment configuration: every `AcceleratorConfig` field, its default and the mode comparisons | [Configuration](configuration.md) |
| Use case registry fields and the runtime contract | [Building use cases](guides/building-use-cases.md), [Runtimes](architecture/runtimes.md) |
| Stores and their keys | [Architecture overview](architecture/README.md) (DynamoDB tables) |

Boundary rules:

- A use case is data, never code: adding or changing one never needs a deploy. Code is needed only for a new runtime or a use case's own agent Lambda.
- Every call is authenticated by the deployment's auth mode; there is no anonymous access.
- Every resource name comes from `appName`, and every Lambda reads the names it needs from its environment, with no fallback.
- Model IDs are configuration; nothing in the code assumes a model family.

## 5. Domain Rules & Validations

### 5.1 Request pipeline (Phase A)
- The router runs, in order: circuit breaker flags, token budgets, pre-validation, registry lookup, semantic cache, runtime. A request that fails a check gets an error, and no model is called.
- An inactive or unknown use case is refused.

### 5.2 Answer quality (Phase A)
- Every answer is judged unless judging is off for the use case. A score below the use case's `judgeConfidenceThreshold` (default 3) escalates it to human review.
- An answer the guardrail blocked is returned as the guardrail's message, with `guardrailIntervened: true` and no score. It isn't judged, escalated, cached or kept in the conversation, but it is audited.
- Reviewers have 24 hours to decide (the Step Functions task-token timeout).

### 5.3 Cache and sessions (Phase A)
- Cached answers are scoped to one use case and matched at `similarityThreshold` (default 0.92); they last 24 hours.
- The cache is skipped when a conversation has earlier turns, since context changes the right answer.
- A session is one user with one use case. Turns are kept for 7 days, up to `maxConversationTurns` (default 20).

### 5.4 Cost and availability (Phase A)
- Budgets are checked before any model call, globally, per user and per use case; an exhausted budget returns `429`.
- After `modelFailoverThreshold` failures the circuit breaker promotes the fallback model; the AppConfig flags can also be changed by hand ([runbook](runbooks/circuit-breaker-failover.md)).

### 5.5 Data retention (Phase A)
- Audit records expire after 90 days; async results and WebSocket connections after 24 hours.
- With `enablePiiScrubbing`, the question and answer are scrubbed of PII before the audit write.

## 6. Expected State Changes & Side Effects

| Action | State change | Side effects |
|---|---|---|
| Register a use case | Registry record created, or a deregistered one reactivated | None; usable at once |
| Deregister a use case | Record marked inactive | Its documents and vectors stay until removed |
| Upload a document | Ingestion record `PROCESSING` → `COMPLETE` or `FAILED` | Earlier chunks of the same document are replaced; a Knowledge Base document waits for a sync |
| Ask a question (sync) | Audit record written; conversation turn added; answer cached if it qualifies | Token usage counted against the budgets; metrics and traces emitted |
| Ask a question (async) | Async result `RUNNING` → `COMPLETED`, `ESCALATED` or `FAILED` | The same as sync, run by the agent-execution workflow; the result is pushed to the caller's WebSocket connection if given |
| Answer escalated | Review record `PENDING`; human review workflow waiting | Expert notification email |
| Review approved | Review `RESOLVED`; workflow `SUCCEEDED` | Correction saved and indexed into the use case's knowledge; outcome notification to subscribed users |
| Review rejected | Review `RESOLVED`; workflow `SUCCEEDED` | Outcome notification; no correction |
| Delete a session | The session's conversation turns deleted | AgentCore Memory events stay until they expire (FR-39) |

## 7. Functional Requirements

**Priority scale** — how important each requirement is to its phase:

| Priority | Definition |
|---|---|
| **Critical** | The platform or phase can't work without it; its absence blocks that phase |
| **High** | Significant for users or for the system's integrity; ships with the phase in nearly all cases |
| **Medium** | Adds real value; the phase could ship without it, noticeably less complete |
| **Low** | Improves the experience; fine to defer beyond the phase |

### Phase A — Core platform (built)

| FR No | Title | Description | Priority | Status |
|---|---|---|---|---|
| FR-1 | Single query endpoint | `POST /query` serves every use case; the runtime router applies the request pipeline (§5.1) and dispatches to the use case's runtime. | Critical | Done |
| FR-2 | Use case registry | Register, list, read, update and deregister use cases at runtime through `/registry`, with validation of runtime, backend and threshold fields. | Critical | Done |
| FR-3 | `simple-rag` runtime | Retrieve from the use case's index, answer through the Converse API, with conversation history and optional token streaming. | Critical | Done |
| FR-4 | `strands` runtime | A Strands agent in the shared AgentCore Runtime container, or a use case's own agent Lambda; knowledge-base search tool, MCP servers or AgentCore Gateway tools, AgentCore Memory and Identity ([AgentCore](architecture/agentcore.md), ADR-006, ADR-012). | High | Done |
| FR-5 | `pipeline` runtime | Chain use cases in sequence, each step's answer becoming the next step's context; judged once on the final answer. | Medium | Done |
| FR-6 | Async execution | Agent runtimes return `202` and run in a Step Functions workflow, avoiding the API Gateway timeout; results are polled from `GET /query/{requestId}` (ADR-011). | Critical | Done |
| FR-7 | Async failure handling | A failed agent execution is caught, written as `FAILED` and pushed to the caller, so a polling client gets an error instead of waiting forever. | High | Done |
| FR-8 | WebSocket push | Signed-in WebSocket connections receive their own async results and streamed tokens; any message on a connection returns its `connectionId` (ADR-014). | Medium | Done |
| FR-9 | Document ingestion | S3-triggered chunking (sentence-boundary by default, other strategies per use case), PDF and DOCX extraction, embedding and indexing (ADR-003). | Critical | Done |
| FR-10 | Stale chunk clean-up | Re-uploading a document replaces its earlier chunks instead of adding duplicates. | High | Done |
| FR-11 | Pluggable vector stores | S3 Vectors by default, OpenSearch Serverless, or an Amazon Bedrock Knowledge Base, created by Foundation or passed in (ADR-007, ADR-019). | Critical | Done |
| FR-12 | Per-use-case backend | A use case's `vectorStoreBackend` picks any backend the deployment created; OpenSearch Serverless stays deployment-wide because of its fixed cost ([per-use-case backends](configuration.md#per-use-case-backends)). | Medium | Done |
| FR-13 | Semantic cache | Per-use-case embedding cache that answers repeat questions without a model call (§5.3, ADR-002). | High | Done |
| FR-14 | Conversation memory | Multi-turn sessions per user and use case; long-term AgentCore Memory for agent runtimes. | High | Done |
| FR-15 | LLM-as-Judge | Every answer scored 1–5 against its sources by a separate, cheaper model, in `rag` or `coherence` grounding mode. | Critical | Done |
| FR-16 | Use-case-scoped judge grounding | With `judgeGroundingSource: "bedrock-kb"`, the judge grounds against the use case's own documents, falling back to the retrieved chunks where that can't work ([judge grounding](configuration.md#judge-grounding-source)). | Medium | Done |
| FR-17 | Human review | Escalation workflow waiting up to 24 hours for a reviewer's decision, the review API, and the feedback loop indexing approved corrections (ADR-011). | Critical | Done |
| FR-18 | Review notifications | Expert and user SNS topics: reviewers get an email per escalation; users subscribed with a `userId` filter get their outcomes. | High | Done |
| FR-19 | Guardrails | One Bedrock Guardrail from config — topic denial, PII handling, competitor blocking, prompt-attack filter, grounding — applied to questions and answers. | Critical | Done |
| FR-20 | Pre-validation | Rekognition image moderation and Comprehend PII and language checks before a request reaches a model. | Medium | Done |
| FR-21 | Token budgets | Daily global, per-user and per-use-case budgets, read from AppConfig flags, enforced before any model call. | High | Done |
| FR-22 | Model failover | Circuit breaker that promotes the fallback model after repeated failures; `invoke_model` retries on the fallback (ADR-010). | High | Done |
| FR-23 | Prompt management | Use cases can use versioned Bedrock Prompt Management prompts, with the inline prompt as fallback; `/test-prompt` checks a version through a staging use case. | Medium | Done |
| FR-24 | Intelligent prompt routing | A Bedrock prompt router ARN can be the model ID, for the models AWS supports ([guide](guides/intelligent-prompt-routing.md), ADR-016). | Low | Done |
| FR-25 | Nightly evaluation | RAGAS-style scoring or Bedrock Model Evaluation against a golden dataset, with alarms on degraded scores (ADR-005). Deployers supply the golden dataset; until then the alarms have no data. | Medium | Done |
| FR-26 | Idempotent queries | An `X-Idempotency-Key` repeated by the same user within 5 minutes returns the first response without running inference again. | Medium | Done |
| FR-27 | Audit log | An immutable record of every request: user, use case, question, answer, sources, tokens, judge score, guardrail and cache outcome. | Critical | Done |
| FR-28 | PII scrubbing in the audit log | With `enablePiiScrubbing`, Comprehend removes PII from the question and answer before the audit write. | High | Done |
| FR-29 | Session erasure | `DELETE /sessions/{sessionId}` deletes a session's conversation turns (GDPR Article 17). AgentCore Memory isn't erased yet (FR-39). | High | Partial |
| FR-30 | Auth modes | `cognito` (MFA, admin-created users), `oidc` (any JWKS issuer), `iam` (SigV4) or `api-key`, per deployment (ADR-009). | Critical | Done |
| FR-31 | Network modes | `regional-waf`, `private` and `private-alb-waf`, all behind AWS WAF (ADR-008). | Critical | Done |
| FR-32 | Per-deployment naming | Every resource and stack name starts with `appName`, so several deployments can't collide and names can follow an organisation's standard. | High | Done |
| FR-33 | Example use cases | One example per runtime, through the API or the optional UseCases stack ([examples](examples/getting-started.md)). | Medium | Done |
| FR-34 | Example frontends | A chat UI and a reviewer UI showing how to call the API; reference only ([example frontends](guides/example-frontends.md)). | Low | Done |
| FR-35 | Claude Code skills | Skills for adding use cases, Lambdas and runtimes, deploying, debugging requests and writing tests (README [Claude Code skills](../README.md#-claude-code-skills)). | Low | Done |

### Phase B — Before first real users

| FR No | Title | Description | Priority | Status |
|---|---|---|---|---|
| FR-36 | Reviewer and admin roles | Any signed-in user can approve or reject reviews and change use cases, so a user could approve their own escalated answer, which then feeds the knowledge base, or change a system prompt. Add Cognito groups (for example `reviewers` and `admins`) in the Security stack, have the review API and the registry check `cognito:groups`, and give the `iam`, `oidc` and `api-key` modes an equivalent. | Critical | Not started |
| FR-37 | Model lifecycle alerts | Bedrock retires models, and a retired model makes every call fail (Claude 3 Haiku's end of life on 2026-09-10 broke the default judge). The [model access runbook](runbooks/bedrock-model-access.md) has a manual check only. Route AWS Health notifications about Bedrock model retirements to the alarm topic through an EventBridge rule, so the Legacy notice, at least 6 months ahead, reaches operators. | High | Not started |
| FR-38 | Build the Strands container in CDK | A first deploy needs a manual `docker build` and push between stacks, the Runtime uses the mutable `latest` tag so `cdk deploy` doesn't roll out a new image, and the repository can't use ECR tag immutability (Security Hub ECR.2). A `DockerImageAsset` tagged by content hash fixes all three; Docker is then needed on the deploying machine. | High | Not started |
| FR-39 | Erase AgentCore Memory with a session | `DELETE /sessions/{sessionId}` leaves the session's AgentCore Memory events and extracted memories, which expire after 90 days. Delete them with the session, using the AgentCore Memory APIs available. | High | Not started |

### Phase C — Architecture improvements

| FR No | Title | Description | Priority | Status |
|---|---|---|---|---|
| FR-40 | Conditional VPC endpoints and a public service network | Five interface endpoints (~$73/month) are created whatever the config — the largest fixed cost of a dev deployment. Create each only when used: Rekognition with pre-validation, Comprehend with pre-validation or PII scrubbing, execute-api in private modes. Add `serviceNetwork: "vpc" \| "public"` (default `vpc`): `public` runs the Lambdas outside the VPC, with no endpoints or security group, and refuses the private network modes and OpenSearch Serverless. Design agreed 2026-11-04; ADR-021 comes first. | High | Not started |
| FR-41 | AgentCore harness runtime | A runtime on the AgentCore managed harness, which defines an agent's model, instructions and tools as configuration: for config-driven agents and teams moving from Bedrock Agents (ADR-020). A runtime adapter on the existing async path, a CDK construct, registry fields and an example. ADR first; check the harness is available in the deployment Regions. | High | Not started |
| FR-42 | CI pipeline | Run the verification gate on every pull request. Needed before accepting contributions, and the base for prompt regression testing (FR-63). [CONTRIBUTING](../CONTRIBUTING.md#cicd-pipeline) describes the target pipeline. | High | Not started |
| FR-43 | WebSocket API throttling | In `regional-waf` the WebSocket API is reachable without AWS WAF, which can't be attached to it, and its stage sets no throttling, so it shares the account-wide API Gateway limit with the REST API. Set rate and burst limits from new config fields with conservative defaults. | High | Not started |
| FR-44 | Per-user request rate limiting | Budgets limit tokens per day, not requests per minute. Add a WAF rate-based rule keyed on the JWT `sub` claim. | Medium | Not started |
| FR-45 | External credentials pattern | No pattern exists for credentials to systems outside AWS (CRMs, ticketing, third-party APIs). Add `get_secret(name)` in `utils.py`, backed by Secrets Manager, and a convention for using it. | Medium | Not started |
| FR-46 | Evaluation model comparison | Both evaluation modes use the live `bedrockModelId`. An optional `evaluationModelId` would score a candidate model against the golden dataset before it's promoted. | Medium | Not started |
| FR-47 | Cost dashboard | No widget shows estimated spend in dollars. Add one, with an AWS Budgets dollar-threshold alarm. | Medium | Not started |
| FR-48 | Per-use-case review routing | All escalations go to one `hitlNotificationEmail`. Route them per use case with SNS filter policies on `useCaseId`. | Medium | Not started |
| FR-49 | Hybrid search and reranking | Retrieval is kNN only. Add BM25 alongside it for exact entity names, and Bedrock Rerank before chunks reach the model. | Medium | Not started |
| FR-50 | Point-in-time recovery on the review queue | The semantic cache, metrics, registry and conversations tables have point-in-time recovery; the HITL queue, which holds pending reviews and decisions, doesn't. Enable it there, and on the ingestion table if its status history matters. | Medium | Not started |
| FR-51 | Per-use-case chunk settings | `chunkSize` and `chunkOverlap` are deployment-wide. Ingestion already reads the use case's registry entry, so it needs only two more fields and their validation. | Low | Not started |
| FR-52 | Several guardrails | One guardrail is created from config. A list of guardrail definitions would give each domain its own, and allow lighter, cheaper ones for internal traffic. | Low | Not started |
| FR-53 | SAML identity providers | No direct SAML path: the Cognito client supports Cognito users only. Add federation for SAML-only identity providers. | Low | Not started |
| FR-54 | Knowledge Base on OpenSearch Serverless | Foundation creates Knowledge Bases on S3 Vectors only; one on OpenSearch Serverless works only as an existing one. Creating one needs a store setting, a vector index, a network policy for Bedrock and a data access policy. Low priority: S3 Vectors gives the same pipeline without the ~$350/month collection. | Low | Not started |

### Phase D — Completeness and polish

| FR No | Title | Description | Priority | Status |
|---|---|---|---|---|
| FR-55 | Reasoning-model support | `invoke_model` reads the first content block as text; reasoning models return a reasoning block first. Pick the first text block, and check streaming handles reasoning deltas. | Medium | Not started |
| FR-56 | Structured judge output | The judge parses JSON from its reply, which fails on invalid JSON. On models that support forced tool use, define the verdict as a tool with a schema; keep the parser as the fallback. | Medium | Not started |
| FR-57 | Data residency controls | Inference already stays in EU Regions through the `eu.` profiles (ADR-017). Still needed: document the single-Region constraint, and add S3 Object Lock in compliance mode on the audit and knowledge buckets. | Medium | Partial |
| FR-58 | Customer-managed KMS keys | Every store uses AWS-managed keys. Add a `kmsKeyArn` option for regulated workloads. | Medium | Not started |
| FR-59 | Review outcomes for the asker | An outcome reaches the asker only by email, and only if an administrator subscribed them; the UI keeps showing the escalation message. Record the decision against the request so `GET /query/{requestId}` returns it, push it to the asker's WebSocket, and email the user directly. Needs a short ADR. | Medium | Not started |
| FR-60 | SLOs and SLIs | Alarm thresholds were set by instinct. Define service-level objectives, wire them into the alarms, and document what each alarm means. | Medium | Not started |
| FR-61 | Synthetic canary | A CloudWatch Synthetics canary on `POST /query` every 5 minutes, against a `canary` use case. | Medium | Not started |
| FR-62 | Review notification channels | Notifications are email only. Add Slack, Teams, or ServiceNow and Jira tickets. | Medium | Not started |
| FR-63 | Prompt regression testing in CI | Run the golden dataset against a new prompt in CI and block deployment when scores drop beyond a threshold. Needs FR-42. | Medium | Not started |
| FR-64 | Long-term audit retention | Audit records expire after 90 days. Export them to S3, through DynamoDB Streams, for regulated workloads that must keep them longer. | Medium | Not started |
| FR-65 | Lambda aliases and canary deploys | Every deploy switches all traffic at once. Give the runtime router a `live` alias, point API Gateway at it, and shift traffic gradually with CodeDeploy, rolling back on the router's alarms. | Low | Not started |
| FR-66 | Dead-letter queue for failed agent requests | Failed agent executions are written as `FAILED` (FR-7) and alarmed, but not kept for replay. Add a dead-letter queue holding the failed request. | Low | Not started |
| FR-67 | Agent tool-call observability | Dashboard widgets for AgentCore tool calls: calls per execution, error rate and latency. | Low | Not started |
| FR-68 | More Strands agent examples | `research-assistant` is the only example agent Lambda. | Low | Not started |
| FR-69 | Bedrock Data Automation pre-processing | Extract structured content from scanned PDFs, tables and diagrams before ingestion, as an optional upstream Lambda. Not needed for Knowledge Base use cases. | Low | Not started |
| FR-70 | Claim-level provenance | Record which chunks supported each factual claim in an answer, for regulated use cases. | Low | Not started |
| FR-71 | Strands token streaming | `strands` doesn't stream: the agent makes several model calls, and which tokens a client wants isn't settled. Implement once real usage shows it (ADR-004, ADR-013). | Low | Not started |
| FR-72 | Cross-Region disaster recovery | Single-Region. The `eu.` profiles already route model calls to other EU Regions (ADR-017), but a Regional outage of the other services stops queries. Full DR needs DynamoDB global tables, S3 replication, a vector store in the second Region and Route 53 failover. | Low | Partial |
| FR-73 | Agent Skills for Strands | Load procedures on demand through the Strands `AgentSkills` plugin, with skills shipped in the image and a `skills` registry field ([ADR-018](architecture/adr/ADR-018-agent-skills.md), Proposed). | Low | Not started |
| FR-74 | Bring your own agent framework | Add a `langgraph` runtime on AgentCore Runtime to prove the design isn't tied to Strands; meanwhile, call LangChain or LangGraph from a Strands tool. Needs an ADR; revisit after the first deploy or when a deployer asks. | Low | Not started |

## 8. Non-Functional Requirements

Priority scale as in §7. The targets and limits behind these are in the [design envelope](design-envelope.md).

| NFR No | Title | Description | Priority | Status |
|---|---|---|---|---|
| NFR-1 | Least privilege | Every Lambda has its own role with only the grants it uses; Bedrock access is scoped to the configured models and inference profiles. | Critical | Done |
| NFR-2 | Protected entry point | AWS WAF (managed rules and rate limiting) in front of the REST API in every network mode; Cognito with MFA by default. The WebSocket API can't have WAF and lacks throttling (FR-43). | Critical | Partial |
| NFR-3 | Encryption | All data encrypted in transit and at rest, with AWS-managed keys; customer-managed keys are FR-58. | Critical | Done |
| NFR-4 | No secrets in code or config | Model IDs, thresholds and guardrail settings are configuration; AWS access is through IAM roles; `env.<env>.json` is never committed. | Critical | Done |
| NFR-5 | Observability | Structured logs, CloudWatch EMF metrics and X-Ray traces across API Gateway, every Lambda and the workflows; alarms and a dashboard on the platform's own metrics, which see their data since the fix in v0.3.0. | High | Done |
| NFR-6 | Latency | P99 under 30 seconds for sync queries, alarmed; async requests return `202` at once ([latency targets](design-envelope.md#latency-targets)). | High | Done |
| NFR-7 | Scale | Designed for 100–2,000 concurrent users and up to 50 use cases ([scale envelope](design-envelope.md#scale-envelope)); the semantic cache's scan degrades past ~5,000 entries (ADR-002). Not load-tested. | High | Partial |
| NFR-8 | Availability and recovery | Inherits the AWS services' availability, with model-level failover. Single-Region (FR-72); point-in-time recovery on most tables but not the review queue (FR-50). | High | Partial |
| NFR-9 | Model portability | Model-agnostic through the Converse API: changing models is configuration. Reasoning models aren't handled yet (FR-55). | High | Partial |
| NFR-10 | Partition portability | No literal `arn:aws:`; ARNs use the stack's partition, so the stacks deploy to GovCloud and China. | Medium | Done |
| NFR-11 | Cost proportionate to use | Pay-per-use services by default (S3 Vectors, on-demand DynamoDB, Lambda on Arm), budgets before any model call. The fixed cost is mostly VPC endpoints (FR-40) and, if chosen, OpenSearch Serverless ([running costs](../README.md#-running-costs)). | High | Partial |
| NFR-12 | Data residency | Inference stays in EU Regions by default (ADR-017); data stays in the deployment's Region. Object Lock and residency documentation are FR-57. | Medium | Partial |
| NFR-13 | Repeatable deployment | One account per environment; a deployment can be built from scratch, smoke-tested and torn down with the documented steps. The Strands image is pushed by hand (FR-38). | High | Partial |
| NFR-14 | Testable without AWS | Every Lambda, the CDK stacks and the frontends are tested with mocks and no credentials. | High | Done |
| NFR-15 | Verification gate | Type-check, lint, unit tests, synth and security checks before every push (pre-push hook); not yet in CI (FR-42). | High | Partial |
| NFR-16 | Supply-chain checks | `pip-audit`, `audit-ci` and `bandit` in the gate, with every allowlisted advisory justified. | High | Done |
| NFR-17 | Decisions documented | Every non-obvious structural or technology decision is an ADR, written when it's made ([ADRs](architecture/adr/)). | Medium | Done |
| NFR-18 | Docs in sync | Docs change in the same commit as the code they describe; [configuration.md](configuration.md) is the single source for config fields ([sync rules](../CONTRIBUTING.md#documentation-sync-rules)). | Medium | Done |

## 9–12. Ways of Working, Testing, Deployment and Git

These already have homes, and stay there:

| Topic | Where |
|---|---|
| Branching, commits, releases, verification gate, PRs, documentation sync | [CONTRIBUTING](../CONTRIBUTING.md) |
| Code conventions for Lambdas, CDK, comments and tests | [CLAUDE.md](../CLAUDE.md) |
| Running the tests | README [Running tests](../README.md#-running-tests) |
| Deploying, removing a deployment | README [Getting started](../README.md#-getting-started), the `/deploy` skill, [CDK deploy failures](runbooks/cdk-deploy-failures.md) |
| Checking a deployment end to end | [Smoke test](guides/smoke-test.md) |
| Planned CI/CD | [CONTRIBUTING — CI/CD pipeline](../CONTRIBUTING.md#cicd-pipeline) (FR-42) |

## 13. Explicitly Out of Scope (for now)

The design envelope's [What it is not](design-envelope.md#what-it-is-not) and [Explicitly out of scope](design-envelope.md#explicitly-out-of-scope) lists hold the standing exclusions: fine-tuning, a production frontend, real-time streaming ingestion, multi-cloud and so on. These items were considered and dropped:

| Item | Why |
|---|---|
| Bedrock multi-agent collaboration | Builds on Bedrock Agents Classic, which is in maintenance mode ([ADR-020](architecture/adr/ADR-020-bedrock-agent-runtime-legacy.md)). Multi-agent work goes through `pipeline` and AgentCore. |
| Bedrock Prompt Flows runtime | No step-level hooks for the judge, human review or per-step cost tracking ([ADR-015](architecture/adr/ADR-015-prompt-flows-not-adopted.md)). Revisit if AWS adds step-level callbacks. |
| `bedrock-agent` runtime | Removed: Bedrock Agents Classic is in maintenance mode, and accounts that haven't used it can't create agents ([ADR-020](architecture/adr/ADR-020-bedrock-agent-runtime-legacy.md)). FR-41 replaces it. |
| Pipeline token streaming | With several steps, what to stream (the last step, every step, or steps with separators) has no settled answer, and the cost outweighs the benefit; results arrive by push or polling ([ADR-013](architecture/adr/ADR-013-pipeline-streaming-not-supported.md)). |
