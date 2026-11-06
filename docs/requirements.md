# AWS GenAI Accelerator — Requirements Specification

**Version:** 1.12 — 2026-11-06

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
| 1.7 | 2026-11-06 | Every requirement's description rewritten as what the platform must do, why, and for open ones the gap; no requirement added, removed or reprioritised |
| 1.8 | 2026-11-06 | Added from a review of the docs against the code: FR-75 (private deployment with no internet egress), FR-76 (load test), FR-77 (restore procedure), FR-78 (semantic cache beyond ~5,000 entries) |
| 1.9 | 2026-11-06 | Added FR-79 (pluggable vector store extension point) and FR-80 (other vector stores through a Bedrock Knowledge Base); shipping further stores stays out of scope |
| 1.10 | 2026-11-06 | Added FR-81 (image input in questions): pre-validation's Rekognition check exists but no request can carry an image. FR-40 creates the Rekognition endpoint only with image input |
| 1.11 | 2026-11-06 | Added FR-82 (multi-page scanned PDFs): Textract OCR reads single-page scans only |
| 1.12 | 2026-11-06 | Added FR-83 (use case access control, before first real users), FR-84 (end-user feedback), FR-85 (upgrading a deployment), FR-86 (users' access to their own data) and FR-87 (cost per use case) |

Versions 1.0–1.4 record changes to the requirements before this document was written; they're taken from the ADRs of the same dates. This document starts at 1.5.

**Changing this document.** Bump the minor version and add a row when a requirement is added, removed or reprioritised, or a phase changes; a new ADR usually means one. A status change alone doesn't need a new version.

**IDs.** Every requirement has a permanent ID, numbered in one sequence (FR-1, FR-2 … and NFR-1, NFR-2 …), with no phase in it. Its phase is the table it sits in: reprioritising a requirement moves its row, and its ID stays. A new requirement takes the next free number, now FR-88; a removed one moves to [10. Explicitly Out of Scope](#10-explicitly-out-of-scope-for-now) and its ID isn't reused.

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
| **B** | **Before first real users.** Gaps that make the platform unsafe or unsupportable for real users: reviewer and admin roles, per-use-case access, model retirement alerts, a repeatable container build and complete erasure. Nothing here is optional before production. |
| **C** | **Architecture improvements.** Cost, security depth, retrieval quality and new runtimes — wanted, but a deployment can go live without them. |
| **D** | **Completeness and polish.** Enterprise depth and nice-to-haves: build each when a deployment needs it, not speculatively. |

**Current order of work:** FR-40 (conditional VPC endpoints and a public service network), then FR-41 (AgentCore harness runtime), then FR-38 (build the Strands container in CDK). FR-36, FR-37 and FR-83 are needed before the first real users, whatever else is in progress.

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
| API: endpoints, request and response shapes, async and WebSocket behaviour, idempotency | [README — API reference](../README.md#-api-reference) |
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
- Reviewers have `hitlTimeoutHours` to decide, 24 hours by default (the Step Functions task-token timeout).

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

Each description says what the platform **must** do and **why**. A requirement that isn't done also has the **gap**: what's missing today, and any agreed approach.

### Phase A — Core platform (built)

| FR&nbsp;No&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp; | Title | Description | Priority | Status |
|---|---|---|---|---|
| FR-1 | Single query endpoint | **Must:** answer every use case through one authenticated endpoint, `POST /query?useCaseId=…`, applying the same checks (see [5.1 Request pipeline](#51-request-pipeline-phase-a)) before dispatching to the use case's runtime. **Why:** clients integrate once, and no use case can skip authentication, budgets, guardrails or the audit log by having an entry point of its own. | Critical | Done |
| FR-2 | Use case registry | **Must:** let administrators add, change and retire use cases at runtime through `/registry`, validating each against what the deployment supports. **Why:** a new use case should take minutes, not a release; validation stops one pointing at a runtime or backend that doesn't exist. | Critical | Done |
| FR-3 | `simple-rag` runtime | **Must:** answer questions from a use case's own documents, with conversation context and optional token streaming, within the API Gateway timeout. **Why:** document Q&A is the most common enterprise use case, and answering from the use case's documents rather than the model's memory is what makes an answer checkable. | Critical | Done |
| FR-4 | `strands` runtime | **Must:** run tool-using agents, in the shared AgentCore Runtime container or a use case's own agent Lambda, with knowledge search, MCP or AgentCore Gateway tools, and per-user long-term memory ([AgentCore](architecture/agentcore.md)). **Why:** some tasks need several steps across several systems; AgentCore gives agents session isolation and identity without the platform running servers (ADR-006, ADR-012). | High | Done |
| FR-5 | `pipeline` runtime | **Must:** chain registered use cases in sequence, each step's answer becoming the next step's context, judged once on the final answer. **Why:** many tasks are "retrieve, then reformat" or "draft, then check"; composing existing use cases avoids writing an agent for them. | Medium | Done |
| FR-6 | Async execution | **Must:** accept agent requests at once (`202` with a `requestId`), run them in a workflow, and return the result from `GET /query/{requestId}`. **Why:** agents can take minutes, longer than API Gateway's 29-second limit, and a Lambda held open would pay for the waiting (ADR-011). | Critical | Done |
| FR-7 | Async failure handling | **Must:** record a failed agent execution as `FAILED` and tell the caller. **Why:** otherwise a polling client waits until the result expires, with no answer and no error. | High | Done |
| FR-8 | WebSocket push | **Must:** push async results and streamed tokens to the signed-in caller's own WebSocket connection, and tell a client its `connectionId`. **Why:** polling adds delay and load, and push gives a chat UI live answers; delivering only to the caller's own connection stops results reaching other users (ADR-014). | Medium | Done |
| FR-9 | Document ingestion | **Must:** index any PDF, DOCX or text document uploaded to a use case's folder, chunked at sentence boundaries by default or by the use case's strategy, with no other step. **Why:** knowledge goes stale unless updating it is as easy as copying a file; sentence-boundary chunks keep meaning together, which improves retrieval (ADR-003). | Critical | Done |
| FR-10 | Stale chunk clean-up | **Must:** replace a document's earlier chunks when it's uploaded again. **Why:** old chunks would be retrieved alongside the new version and give contradictory answers. | High | Done |
| FR-11 | Pluggable vector stores | **Must:** store and search vectors in S3 Vectors (default), OpenSearch Serverless or an Amazon Bedrock Knowledge Base, chosen by configuration. **Why:** needs differ: S3 Vectors is pay-per-use for small deployments, OpenSearch Serverless suits large indexes, and a Knowledge Base gives AWS-managed parsing and sync (ADR-007, ADR-019). | Critical | Done |
| FR-12 | Per-use-case backend | **Must:** let each use case use any backend the deployment created ([per-use-case backends](configuration.md#per-use-case-backends)). **Why:** one deployment can serve a use case that needs a Knowledge Base alongside others on the cheaper default. OpenSearch Serverless stays deployment-wide because its collection has a fixed cost. | Medium | Done |
| FR-13 | Semantic cache | **Must:** answer a question from a stored answer when it's close enough to one already asked of the same use case (see [5.3 Cache and sessions](#53-cache-and-sessions-phase-a)). **Why:** repeat questions are common, and a cached answer costs no tokens and returns in milliseconds; scoping the cache to the use case stops one domain's answers reaching another (ADR-002). | High | Done |
| FR-14 | Conversation memory | **Must:** keep each user's conversation with each use case so follow-up questions have context, and give agent runtimes long-term memory across sessions. **Why:** users ask follow-ups ("and for part-time staff?") that make no sense on their own. | High | Done |
| FR-15 | LLM-as-Judge | **Must:** score every answer from 1 to 5 against its sources before it's returned, using a separate, cheaper model. **Why:** models can answer confidently without support from the sources; scoring each answer is what lets a doubtful one go to a person instead of the user. | Critical | Done |
| FR-16 | Use-case-scoped judge grounding | **Must:** when the judge grounds against a Knowledge Base, limit it to the use case's own documents ([judge grounding](configuration.md#judge-grounding-source)). **Why:** grounding against other use cases' documents could pass an answer that its own sources don't support. | Medium | Done |
| FR-17 | Human review | **Must:** send an answer scored below the use case's threshold to a reviewer, wait up to `hitlTimeoutHours` (default 24 hours) for an approve-or-reject decision, and index an approved correction into the use case's knowledge. **Why:** some answers need a person to vouch for them, and each correction improves the next answer to the same question; the workflow waits without holding a Lambda (ADR-011). | Critical | Done |
| FR-18 | Review notifications | **Must:** email reviewers about each escalation, and send outcomes to the users subscribed to them. **Why:** a review queue nobody knows about isn't reviewed within the 24 hours. | High | Done |
| FR-19 | Guardrails | **Must:** apply a Bedrock Guardrail to every question and answer: denied topics, PII, competitor names, prompt attacks and grounding. A blocked request is returned as a refusal, not an answer. **Why:** content policy has to hold for every use case and model, whatever the system prompt says. | Critical | Done |
| FR-20 | Pre-validation | **Must:** check a request before any model call: moderate images with Rekognition, and detect PII and language with Comprehend. **Why:** refusing an unsuitable request before inference avoids paying for it, and stops PII reaching the model. | Medium | Done |
| FR-21 | Token budgets | **Must:** enforce daily token budgets, global, per user and per use case, before any model call, changeable without a deploy. **Why:** GenAI cost grows with use; without limits, one user, a runaway loop or a popular use case can run up an unbounded bill. | High | Done |
| FR-22 | Model failover | **Must:** switch to a fallback model after repeated failures of the primary, and retry a failed call on the fallback. **Why:** throttling or an outage of one model shouldn't take every use case down (ADR-010). | High | Done |
| FR-23 | Prompt management | **Must:** let a use case use a versioned prompt from Bedrock Prompt Management, falling back to its inline prompt, and let a new version be tested before it goes live. **Why:** prompts change more often than code; versions give review, rollback and a test step without a deploy. | Medium | Done |
| FR-24 | Intelligent prompt routing | **Must:** accept a Bedrock prompt router as the model, for the models AWS supports ([guide](guides/intelligent-prompt-routing.md)). **Why:** sending simple prompts to a cheaper model cuts cost without changing any use case (ADR-016). | Low | Done |
| FR-25 | Nightly evaluation | **Must:** score each use case every night against a golden dataset, with RAGAS-style metrics or Bedrock Model Evaluation, and alarm when scores drop. **Why:** answer quality drifts as documents, prompts and models change, and nobody notices until users complain (ADR-005). Deployers supply the golden dataset; until they do, the alarms have no data. | Medium | Done |
| FR-26 | Idempotent queries | **Must:** return the first response when the same user repeats an `X-Idempotency-Key` within 5 minutes. **Why:** a client retrying after a timeout shouldn't pay for the same answer twice, or audit it twice. | Medium | Done |
| FR-27 | Audit log | **Must:** keep an immutable record of every request: user, use case, question, answer, sources, tokens, judge score, guardrail and cache outcome. **Why:** an organisation must be able to show what the system said, to whom, and on what basis. | Critical | Done |
| FR-28 | PII scrubbing in the audit log | **Must:** remove PII from the question and answer before the audit write, when `enablePiiScrubbing` is on. **Why:** the audit log is kept for 90 days and read by operators; it shouldn't become a store of personal data. | High | Done |
| FR-29 | Session erasure | **Must:** delete everything kept about a user's session when they ask (GDPR Article 17), through `DELETE /sessions/{sessionId}`. **Why:** users have a legal right to erasure. **Gap:** conversation turns are deleted, but AgentCore Memory isn't (FR-39). | High | Partial |
| FR-30 | Auth modes | **Must:** authenticate every call with the deployment's chosen method: Cognito with MFA, any OIDC issuer, IAM SigV4 or API keys. **Why:** an enterprise already has an identity provider, and service-to-service callers need sign-in without a person (ADR-009). | Critical | Done |
| FR-31 | Network modes | **Must:** deploy as a Regional API, or privately inside the organisation's network (`private`, `private-alb-waf`), always behind AWS WAF. **Why:** some organisations forbid internet-facing endpoints, and others need browser access without a VPN (ADR-008). | Critical | Done |
| FR-32 | Per-deployment naming | **Must:** start every resource and stack name with the deployment's `appName`. **Why:** names must follow the organisation's naming standard and never collide with other workloads in the account. | High | Done |
| FR-33 | Example use cases | **Must:** provide one working example use case per runtime, through the API or the optional UseCases stack ([examples](examples/getting-started.md)). **Why:** a new team learns the platform fastest from something that runs. | Medium | Done |
| FR-34 | Example frontends | **Must:** provide a chat UI and a reviewer UI that show how to call the API ([example frontends](guides/example-frontends.md)). **Why:** the platform is an API; the examples show sign-in, polling and WebSocket handling. They're references, not production UIs. | Low | Done |
| FR-35 | Claude Code skills | **Must:** provide Claude Code skills for the common extension tasks ([README — Claude Code skills](../README.md#-claude-code-skills)). **Why:** they carry the conventions, so adding a use case, Lambda or runtime follows the patterns without explaining the codebase each time. | Low | Done |

### Phase B — Before first real users

| FR&nbsp;No&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp; | Title | Description | Priority | Status |
|---|---|---|---|---|
| FR-36 | Reviewer and admin roles | **Must:** let only reviewers decide reviews, and only administrators change use cases, in every auth mode. **Why:** today any signed-in user can do both, so a user could approve their own escalated answer, which then feeds the knowledge base, or rewrite a system prompt. **Gap:** add Cognito groups (for example `reviewers` and `admins`) in the Security stack, check `cognito:groups` in the review API and the registry, and give the `iam`, `oidc` and `api-key` modes an equivalent. | Critical | Not&nbsp;started |
| FR-37 | Model lifecycle alerts | **Must:** warn operators well before a configured model is retired. **Why:** a retired model makes every call fail (Claude 3 Haiku's end of life on 2026-09-10 broke the default judge), and Bedrock gives at least 6 months' notice that nobody sees today. **Gap:** only a manual check in the [model access runbook](runbooks/bedrock-model-access.md). Approach: an EventBridge rule sending AWS Health notifications about Bedrock model retirements to the alarm topic. | High | Not&nbsp;started |
| FR-38 | Build the Strands container in CDK | **Must:** build the Strands container and roll it out as part of `cdk deploy`, tagged by its content. **Why:** a manual build and push between stacks is easy to get wrong; the Runtime's mutable `latest` tag means a deploy doesn't roll out new code; and the repository can't use ECR tag immutability (Security Hub ECR.2). **Gap:** built and pushed by hand. Approach: a `DockerImageAsset`, which needs Docker on the deploying machine. | High | Not&nbsp;started |
| FR-39 | Erase AgentCore Memory with a session | **Must:** delete a session's AgentCore Memory events and extracted memories along with its conversation turns. **Why:** erasure is incomplete while they remain, and they last 90 days, longer than the month GDPR allows for acting on a request. **Gap:** `DELETE /sessions/{sessionId}` leaves them; use the AgentCore Memory APIs available. | High | Not&nbsp;started |
| FR-83 | Use case access control | **Must:** let administrators limit each use case to the users or groups allowed to use it, enforced on every query, in every auth mode. **Why:** any signed-in user can query any use case, so anyone with an account can ask the HR, legal or finance assistant and get answers drawn from documents meant for others. **Gap:** nothing in the registry restricts a use case. Add an allowed-groups field, checked by the router against the caller's groups (`cognito:groups`, or the equivalent claim with `oidc`), with a rule for `iam` and `api-key` callers. Builds on the groups FR-36 adds. | High | Not&nbsp;started |

### Phase C — Architecture improvements

| FR&nbsp;No&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp; | Title | Description | Priority | Status |
|---|---|---|---|---|
| FR-40 | Conditional VPC endpoints and a public service network | **Must:** create only the network resources the deployment's settings use, and let a deployment run its Lambdas outside a VPC where it needs no private network. **Why:** idle cost should follow what's switched on. Five interface endpoints cost about $73/month whatever the config, the largest fixed cost of a dev deployment, and Lambda network interfaces make a failed deploy or a deletion wait 10–40 minutes. **Gap:** the endpoints are created unconditionally. Agreed approach (2026-11-04): create each only when used (Rekognition with image input (FR-81), Comprehend with pre-validation or PII scrubbing, execute-api in private modes), and add `serviceNetwork: "vpc" \| "public"` (default `vpc`); `public` refuses the private network modes and OpenSearch Serverless. The design is in [ADR-021](architecture/adr/ADR-021-service-network.md) (Proposed). | High | Not&nbsp;started |
| FR-41 | AgentCore harness runtime | **Must:** run agents defined entirely by configuration (model, instructions and tools) on the AgentCore managed harness. **Why:** many agents need no custom code, and teams moving from Bedrock Agents, now in maintenance mode, need a configuration-driven equivalent (ADR-020). **Gap:** a runtime adapter on the existing async path, a CDK construct, registry fields and an example. ADR first; check the harness is available in the deployment Regions. | High | Not&nbsp;started |
| FR-42 | CI pipeline | **Must:** run the verification gate on every pull request, on GitHub's runners. **Why:** the pre-push hook only protects pushes from a machine that has it installed; outside contributions, and prompt regression testing (FR-63), need a gate nobody can skip. **Gap:** no CI yet; [CONTRIBUTING](../CONTRIBUTING.md#cicd-pipeline) describes the target pipeline. | High | Not&nbsp;started |
| FR-43 | WebSocket API throttling | **Must:** limit the rate of WebSocket connections and messages. **Why:** the WebSocket API can't have AWS WAF, and its stage sets no throttling, so a flood of `$connect` attempts could use up the account-wide API Gateway limit it shares with the REST API. **Gap:** rate and burst limits from new config fields, with conservative defaults. | High | Not&nbsp;started |
| FR-44 | Per-user request rate limiting | **Must:** limit how many requests each user can make per minute. **Why:** daily token budgets don't stop a burst that uses up the model quota, or the platform's capacity, for everyone else. **Gap:** a WAF rate-based rule keyed on the JWT `sub` claim. | Medium | Not&nbsp;started |
| FR-45 | External credentials pattern | **Must:** give use cases one standard, secure way to use credentials for systems outside AWS, such as CRMs, ticketing and third-party APIs. **Why:** without one, each integration invents its own, and secrets end up in environment variables or code. **Gap:** `get_secret(name)` in `utils.py`, backed by Secrets Manager, and a convention for using it. | Medium | Not&nbsp;started |
| FR-46 | Evaluation model comparison | **Must:** score a candidate model against the golden dataset before it replaces the live one. **Why:** today evaluation uses only the live `bedrockModelId`, so switching models is untested until users see the answers. **Gap:** an optional `evaluationModelId`. | Medium | Not&nbsp;started |
| FR-47 | Cost dashboard | **Must:** show estimated spend in dollars, and alert at a dollar threshold. **Why:** token counts don't tell a budget holder what the platform costs. **Gap:** a dashboard widget and an AWS Budgets alarm. The `costAlertThresholdUsd` setting already exists for the alarm's threshold, but nothing reads it yet. | Medium | Not&nbsp;started |
| FR-48 | Per-use-case review routing | **Must:** send each use case's escalations to its own reviewers. **Why:** HR, legal and finance answers need different experts, and one shared address shows every reviewer everything. **Gap:** all escalations go to `hitlNotificationEmail`; route them with SNS filter policies on `useCaseId`. | Medium | Not&nbsp;started |
| FR-49 | Hybrid search and reranking | **Must:** find chunks by exact terms as well as meaning, and rank them before they reach the model. **Why:** vector search alone misses exact names, codes and IDs, and the nearest vectors aren't always the most useful chunks. **Gap:** retrieval is kNN only; add BM25 alongside it, and Bedrock Rerank. | Medium | Not&nbsp;started |
| FR-50 | Point-in-time recovery on the review queue | **Must:** make the review queue recoverable to any point in the last 35 days. **Why:** it holds pending reviews and reviewers' decisions; losing it loses work nobody can recreate. **Gap:** the semantic cache, metrics, registry and conversations tables have point-in-time recovery, the HITL queue doesn't. Consider the ingestion table too. | Medium | Not&nbsp;started |
| FR-75 | Private deployment with no internet egress | **Must:** let a deployment run with no route to the internet, reaching every AWS service it uses through VPC endpoints. **Why:** some organisations forbid internet egress from workload VPCs, and today AppConfig, SNS, Step Functions, S3 Vectors, AgentCore, the Knowledge Base APIs and Prompt Management are reached through the NAT, so even a `private` deployment needs one. **Gap:** endpoints exist only for S3, DynamoDB, Bedrock Runtime, `execute-api`, Rekognition, Comprehend and Textract, plus OpenSearch Serverless when it's the backend. Add an option, off by default, that creates an endpoint for every service the deployment's settings use: each interface endpoint costs about $15/month in two Availability Zones, so this pulls against FR-40's aim of creating only what's used. Check first which of these services offer endpoints in the deployment Regions. | Medium | Not&nbsp;started |
| FR-76 | Load test against the scale envelope | **Must:** show by test that the platform meets its design targets (NFR-6, NFR-7), and find what limits it first. **Why:** the targets have never been measured. The first limits are likely Bedrock throughput quotas, Lambda concurrency and the semantic cache's scan (FR-78), and they should be found before real users find them. **Gap:** no load test or tooling. A repeatable test against a dev deployment, with the results recorded in the [design envelope](design-envelope.md). | Medium | Not&nbsp;started |
| FR-84 | End-user feedback | **Must:** let a user rate an answer (helpful or not, with an optional comment), linked to its request, and report the ratings per use case. **Why:** the judge only checks an answer against its sources, so it can't spot one that's grounded but unhelpful; users' ratings are the cheapest signal of that, and low-rated answers are candidates for review and for the golden dataset. **Gap:** no feedback endpoint. Add one (for example `POST /query/{requestId}/feedback`), store the rating with the request's audit record, publish a metric and add a dashboard widget. | Medium | Not&nbsp;started |
| FR-85 | Upgrading a deployment | **Must:** give every release a documented upgrade path from the previous one: what changed for deployers, config changes, steps before or after deploying, and whether any data is affected. **Why:** adopters must be able to move a live deployment to a new release safely. Some changes replace named resources and lose their data (a new `appName`, for example), and the CHANGELOG lists commits, not steps. **Gap:** no upgrade guide or deployer notes per release. Add them to each release, flag breaking changes with the conventional-commit `!`, and test each upgrade on dev before releasing. | Medium | Not&nbsp;started |
| FR-51 | Per-use-case chunk settings | **Must:** let each use case set its own chunk size and overlap. **Why:** short FAQs and long contracts chunk best at different sizes. **Gap:** `chunkSize` and `chunkOverlap` are deployment-wide. Ingestion already reads the use case's registry entry, so it needs two more fields and their validation. | Low | Not&nbsp;started |
| FR-52 | Several guardrails | **Must:** let different use cases use different guardrails. **Why:** domains need different content policies, and lighter guardrails for internal traffic would cut one of the largest costs per query. **Gap:** one guardrail is created from config. | Low | Not&nbsp;started |
| FR-53 | SAML identity providers | **Must:** sign users in through identity providers that support only SAML. **Why:** some enterprises' identity providers don't support OIDC. **Gap:** the Cognito app client supports Cognito users only. | Low | Not&nbsp;started |
| FR-54 | Knowledge Base on OpenSearch Serverless | **Must:** create a Knowledge Base on OpenSearch Serverless, not just use an existing one. **Why:** a deployment already on OpenSearch Serverless may want a single store. **Gap:** Foundation creates Knowledge Bases on S3 Vectors only; this needs a store setting, a vector index, a network policy for Bedrock and a data access policy. Low priority: S3 Vectors gives the same managed pipeline without the ~$350/month collection. | Low | Not&nbsp;started |

### Phase D — Completeness and polish

| FR&nbsp;No&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp; | Title | Description | Priority | Status |
|---|---|---|---|---|
| FR-55 | Reasoning-model support | **Must:** work with reasoning models, which return a reasoning block before the answer. **Why:** choosing a model is meant to be configuration (NFR-9), but these models fail today. **Gap:** `invoke_model` reads the first content block as text; pick the first text block instead, and check streaming handles reasoning deltas. | Medium | Not&nbsp;started |
| FR-56 | Structured judge output | **Must:** get the judge's verdict in a form that always parses. **Why:** a reply with invalid JSON (trailing commas, single quotes) breaks the judge, so the answer is misjudged or escalated for no reason. **Gap:** on models that support forced tool use, define the verdict as a tool with a JSON schema; keep the current parser as the fallback. | Medium | Not&nbsp;started |
| FR-57 | Data residency controls | **Must:** keep data and inference in the deployment's chosen jurisdiction, and make audit and knowledge records tamper-proof. **Why:** EU and regulated deployments must show where data is processed and that records can't be altered. **Gap:** inference already stays in EU Regions (ADR-017). Still needed: document the single-Region constraint, and add S3 Object Lock in compliance mode on the audit and knowledge buckets. | Medium | Partial |
| FR-58 | Customer-managed KMS keys | **Must:** encrypt every store with a customer-managed KMS key when one is configured. **Why:** HIPAA, FedRAMP and some GDPR positions require the organisation to control the keys. **Gap:** AWS-managed keys only; add a `kmsKeyArn` option. | Medium | Not&nbsp;started |
| FR-59 | Review outcomes for the asker | **Must:** give the person who asked a reviewed question the outcome, in the UI and by email. **Why:** today they hear only if an administrator subscribed them, and the UI keeps showing the escalation message, so most never get their answer. **Gap:** record the decision against the request so `GET /query/{requestId}` returns it, push it to the asker's WebSocket connection, and email the user directly. Needs a short ADR. | Medium | Not&nbsp;started |
| FR-60 | SLOs and SLIs | **Must:** define service-level objectives, alarm on them, and document what each alarm means. **Why:** thresholds set by instinct either alert for nothing or miss real problems, and operators can't tell what an alarm means for users. **Gap:** none defined. | Medium | Not&nbsp;started |
| FR-61 | Synthetic canary | **Must:** test the full query path every few minutes, whether or not anyone is using it. **Why:** alarms only see real traffic, so with none an outage goes unnoticed until the first user hits it. **Gap:** a CloudWatch Synthetics canary on `POST /query` every 5 minutes, against a `canary` use case. | Medium | Not&nbsp;started |
| FR-62 | Review notification channels | **Must:** notify reviewers in the tools they work in: Slack, Teams, or ServiceNow and Jira. **Why:** email is easy to miss within a 24-hour window. **Gap:** email only. | Medium | Not&nbsp;started |
| FR-63 | Prompt regression testing in CI | **Must:** block a prompt change that lowers golden-dataset scores beyond a threshold. **Why:** one prompt edit can quietly make every answer of a use case worse. **Gap:** `/test-prompt` is manual; this needs CI (FR-42). | Medium | Not&nbsp;started |
| FR-64 | Long-term audit retention | **Must:** keep audit records for as long as a regulated deployment requires. **Why:** they expire after 90 days, shorter than many retention rules. **Gap:** export them to S3 through DynamoDB Streams. | Medium | Not&nbsp;started |
| FR-79 | Pluggable vector store extension point | **Must:** let a deployer add a vector store by implementing one documented interface, with a guide, a `/add-vector-store` Claude Code skill and shared tests every backend must pass. **Why:** some organisations already run, or must use, a particular store (pgvector, Pinecone and others), and a Knowledge Base (FR-80) doesn't suit everyone: it does its own chunking, syncs in minutes rather than seconds, and needs its own table layout. The stores are already pluggable (ADR-007), but adding one means reading every Lambda that uses them. **Gap:** the `VectorStore` interface in `utils.py` (`index_chunk`, `delete_by_document`, `query`) has no written contract, and a new backend has to be wired by hand into `get_vector_store()`, the `vectorStoreBackend` setting, registry validation, IAM, ingestion, retrieval, the feedback loop and clean-up. Write the contract and the wiring checklist, add conformance tests, and make registering a backend one change. The platform still ships only S3 Vectors and OpenSearch Serverless. | Medium | Not&nbsp;started |
| FR-81 | Image input in questions | **Must:** accept an image with a question in `POST /query`, moderate it before any model call, and pass it to runtimes that can use it. **Why:** many enterprise questions come with an image — a screenshot of an error, a photo of damage for a claim, an invoice or form to check, a diagram to explain — and the default model accepts images through the Converse API. Moderating them first stops unsuitable images reaching the model. **Gap:** pre-validation can already moderate an image with Rekognition, but nothing reaches it: `POST /query` has no image field, the router passes pre-validation only the question, and the runtimes send only text to the model. Add the field, its size limits and validation, pass it through the router, pre-validation and runtimes, and decide in an ADR whether Rekognition or Bedrock Guardrails' image filters moderates it. | Medium | Not&nbsp;started |
| FR-82 | Multi-page scanned PDFs | **Must:** extract the text of a scanned PDF of any length, not just one page. **Why:** scanned contracts, signed forms and archived records are usually several pages, and today a multi-page scan can't be ingested at all: it fails, retries three times and ends in the dead-letter queue. **Gap:** for a PDF with no text layer, ingestion calls Textract's synchronous `DetectDocumentText`, which reads single-page documents only. Use the asynchronous API (`StartDocumentTextDetection`, then collect the result when the job completes, by polling or an SNS notification), within the ingestion Lambda's timeout or as a separate step for long documents. Image files (`.png`, `.jpg`), which ingestion rejects today, could use the same path. Doesn't apply to Knowledge Base use cases, where Bedrock parses documents. | Medium | Not&nbsp;started |
| FR-86 | Users' access to their own data | **Must:** let a user get a copy of the data held about them: conversation turns, audit records, reviews of their questions and AgentCore Memory. **Why:** GDPR Article 15 gives users a right of access, which the deployer must answer within a month; today an operator would have to query several stores by hand. **Gap:** erasure exists for conversations (FR-29), but nothing exports a user's data. Add an endpoint or an operator script that collects it. | Medium | Not&nbsp;started |
| FR-87 | Cost per use case | **Must:** report the estimated cost of each use case per day and per month, from its token use and the model's price, for chargeback. **Why:** a shared platform is usually paid for by the teams that use it, and each business owner needs to see what their use case costs. **Gap:** every audit record already holds the use case, model and token counts, but nothing turns them into cost. Add a report (a dashboard or a scheduled export) with configurable model prices. FR-47 is the related alarm on total spend. | Medium | Not&nbsp;started |
| FR-65 | Lambda aliases and canary deploys | **Must:** send a new version of the runtime router a share of traffic first, and roll back automatically on errors. **Why:** every deploy switches all traffic at once, so a bad change reaches every user, and rolling back means deploying again. **Gap:** a `live` alias on the router, API Gateway pointing at it, and CodeDeploy shifting traffic, rolling back on the router's alarms. | Low | Not&nbsp;started |
| FR-66 | Dead-letter queue for failed agent requests | **Must:** keep failed agent requests so they can be inspected and replayed. **Why:** a failure is recorded and alarmed (FR-7), but the request itself is lost. **Gap:** a dead-letter queue holding the failed request. | Low | Not&nbsp;started |
| FR-67 | Agent tool-call observability | **Must:** show agent tool calls per execution, with their error rate and latency. **Why:** when an agent is slow or wrong the cause is usually a tool, and traces alone are slow to read. **Gap:** dashboard widgets. | Low | Not&nbsp;started |
| FR-68 | More Strands agent examples | **Must:** provide more than one example agent Lambda. **Why:** one example shows the shape; several show the common tool patterns. **Gap:** `research-assistant` is the only one. | Low | Not&nbsp;started |
| FR-69 | Bedrock Data Automation pre-processing | **Must:** extract structured content from scanned PDFs, tables and diagrams before ingestion. **Why:** text extraction loses tables and images, so their content can't be retrieved. **Gap:** an optional upstream Lambda using Bedrock Data Automation. Not needed for Knowledge Base use cases. | Low | Not&nbsp;started |
| FR-70 | Claim-level provenance | **Must:** record which chunks support each factual claim in an answer. **Why:** a regulated use case may have to show the source of each statement, not just the answer's sources. **Gap:** not recorded. | Low | Not&nbsp;started |
| FR-71 | Strands token streaming | **Must:** stream an agent's answer as it's generated. **Why:** agents are the slowest runtime, so they'd gain most from it. **Gap:** the agent makes several model calls, and which tokens a client wants isn't settled; implement once real usage shows it (ADR-004, ADR-013). | Low | Not&nbsp;started |
| FR-72 | Cross-Region disaster recovery | **Must:** keep answering when the deployment's Region is unavailable. **Why:** a Regional outage stops every use case. **Gap:** model calls already route across EU Regions (ADR-017); full disaster recovery needs DynamoDB global tables, S3 replication, a vector store in the second Region and Route 53 failover. | Low | Partial |
| FR-73 | Agent Skills for Strands | **Must:** let an agent load procedures when it needs them, instead of carrying them in its prompt. **Why:** long procedures in a system prompt cost tokens on every call and crowd out context. **Gap:** the Strands `AgentSkills` plugin, skills shipped in the image, and a `skills` registry field ([ADR-018](architecture/adr/ADR-018-agent-skills.md), Proposed). | Low | Not&nbsp;started |
| FR-74 | Bring your own agent framework | **Must:** run agents written in frameworks other than Strands. **Why:** teams with LangChain or LangGraph agents shouldn't have to rewrite them, and it proves the runtime design isn't tied to one framework. **Gap:** a `langgraph` runtime on AgentCore Runtime, with an ADR; meanwhile, call LangChain or LangGraph from a Strands tool. Revisit after the first deploy, or when a deployer asks. | Low | Not&nbsp;started |
| FR-77 | Restore procedure | **Must:** document and rehearse how to bring the service back after data loss or a bad change: DynamoDB tables from point-in-time recovery, the versioned S3 buckets from earlier versions, and vector indexes by re-ingesting. **Why:** point-in-time recovery restores into a new table, so getting back to service takes steps nobody has written down, and recovery that has never been tried can't be relied on. **Gap:** no runbook; the design envelope says recovery time depends on a procedure that doesn't exist. | Low | Not&nbsp;started |
| FR-78 | Semantic cache beyond ~5,000 entries | **Must:** keep cache lookups fast and cheap however many answers are cached. **Why:** each lookup scans the whole cache table and filters to the use case afterwards, so it slows down and costs more reads as every use case's cache grows, and degrades past ~5,000 entries (ADR-002). A busy deployment can reach that within the 24-hour cache lifetime. **Gap:** move lookups to a vector index, as ADR-002 describes, for example in S3 Vectors or OpenSearch Serverless. | Low | Not&nbsp;started |
| FR-80 | Other vector stores through a Bedrock Knowledge Base | **Must:** support, test and document using a Bedrock Knowledge Base on another vector store (Aurora PostgreSQL with pgvector, Pinecone, Redis Enterprise, MongoDB Atlas or Neptune Analytics) as the `bedrock-kb` backend. **Why:** it's the route to those stores with no code, with AWS running parsing, embedding and sync, and it should be a known, supported setup rather than an assumption. **Gap:** an existing Knowledge Base can be passed in (`bedrockKnowledgeBaseId`), but none on another store has been tried. Test one on Aurora pgvector, confirm retrieval still filters each use case to its own documents (the store must support metadata filtering on the fields ingestion writes), and document the setup. | Low | Not&nbsp;started |

## 8. Non-Functional Requirements

Priority scale and description format as in [7. Functional Requirements](#7-functional-requirements). The targets and limits behind these are in the [design envelope](design-envelope.md).

| NFR&nbsp;No&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp; | Title | Description | Priority | Status |
|---|---|---|---|---|
| NFR-1 | Least privilege | **Must:** give every component only the access it uses: each Lambda its own role with scoped grants, and Bedrock access limited to the configured models and inference profiles. **Why:** a compromised or faulty component should be able to reach as little as possible. | Critical | Done |
| NFR-2 | Protected entry point | **Must:** protect every entry point against common web exploits and excessive traffic, and require sign-in (Cognito with MFA by default). **Why:** the API is the platform's attack surface, and every request it accepts costs money. **Gap:** AWS WAF guards the REST API in every network mode, but the WebSocket API can't have WAF and has no throttling (FR-43). | Critical | Partial |
| NFR-3 | Encryption | **Must:** encrypt all data in transit and at rest. **Why:** conversations, documents and audit records are confidential. Customer-managed keys are FR-58. | Critical | Done |
| NFR-4 | No secrets in code or config | **Must:** keep secrets out of the repository: AWS access through IAM roles, settings as configuration, and `env.<env>.json` never committed. **Why:** anything committed can leak, and stays in the history. | Critical | Done |
| NFR-5 | Observability | **Must:** emit structured logs, metrics and traces across API Gateway, every Lambda and the workflows, with alarms and a dashboard on the platform's own metrics. **Why:** operators must see failures, follow one request end to end, and be alerted before users report a problem. | High | Done |
| NFR-6 | Latency | **Must:** answer sync queries with a P99 under 30 seconds, alarmed, and accept async requests at once ([latency targets](design-envelope.md#latency-targets)). **Why:** API Gateway cuts off a request at 29 seconds, and users give up on slow answers. | High | Done |
| NFR-7 | Scale | **Must:** serve 100–2,000 concurrent users and up to 50 use cases ([scale envelope](design-envelope.md#scale-envelope)). **Why:** that's the enterprise internal use it's designed for; beyond it the design needs changes. **Gap:** not load-tested (FR-76), and the semantic cache's scan degrades past ~5,000 entries (FR-78, ADR-002). | High | Partial |
| NFR-8 | Availability and recovery | **Must:** keep working when a model fails, and be recoverable after data is lost or deleted. **Why:** one model's outage or one mistaken delete shouldn't stop or lose the service. **Gap:** single-Region (FR-72); point-in-time recovery on most durable tables but not the review queue (FR-50); no written restore procedure (FR-77). | High | Partial |
| NFR-9 | Model portability | **Must:** make the model a configuration choice, with no code assuming a model family. **Why:** models are retired and better ones arrive; changing one should be a config change. **Gap:** reasoning models aren't handled (FR-55). | High | Partial |
| NFR-10 | Partition portability | **Must:** deploy to any AWS partition, including GovCloud and China. **Why:** public-sector and China deployments need them, and a literal `arn:aws:` would break the stacks there. | Medium | Done |
| NFR-11 | Cost proportionate to use | **Must:** keep idle cost low and make cost grow with use: pay-per-use services by default, and budgets checked before any model call. **Why:** a dev or low-traffic deployment shouldn't cost much while nobody uses it. **Gap:** VPC endpoints are most of the fixed cost (FR-40), plus OpenSearch Serverless if chosen ([running costs](../README.md#-running-costs)). | High | Partial |
| NFR-12 | Data residency | **Must:** keep data and inference in the deployment's chosen jurisdiction. **Why:** EU and regulated deployments must show where data is processed. **Gap:** inference stays in EU Regions by default (ADR-017), and data in the deployment's Region; Object Lock and residency documentation are FR-57. | Medium | Partial |
| NFR-13 | Repeatable deployment | **Must:** let a deployment be built from scratch, checked and torn down with the documented steps, with one AWS account per environment. **Why:** environments must be reproducible, and separate accounts keep a mistake in dev away from production. **Gap:** the Strands image is pushed by hand (FR-38). | High | Partial |
| NFR-14 | Testable without AWS | **Must:** test every Lambda, the CDK stacks and the frontends with mocks and no AWS credentials. **Why:** tests must run on any machine and in CI, quickly and at no cost. | High | Done |
| NFR-15 | Verification gate | **Must:** pass type-check, lint, unit tests, synth and security checks before any change lands. **Why:** a problem caught before merge costs far less than one found in a deployment. **Gap:** enforced only by a pre-push hook, not yet by CI (FR-42). | High | Partial |
| NFR-16 | Supply-chain checks | **Must:** check dependencies and code for known vulnerabilities (`pip-audit`, `audit-ci`, `bandit`), with every accepted advisory justified. **Why:** most vulnerabilities arrive through dependencies. | High | Done |
| NFR-17 | Decisions documented | **Must:** record every non-obvious structural or technology decision as an ADR when it's made ([ADRs](architecture/adr/)). **Why:** later maintainers need the reasons, not just the result. | Medium | Done |
| NFR-18 | Docs in sync | **Must:** change the docs in the same commit as the code they describe, with [configuration.md](configuration.md) the single source for config fields ([sync rules](../CONTRIBUTING.md#documentation-sync-rules)). **Why:** deployers act on the docs, and stale docs cause failed deploys. | Medium | Done |

## 9. Ways of Working, Testing, Deployment and Git

| Topic | Where |
|---|---|
| Branching, commits, releases, verification gate, PRs, documentation sync | [CONTRIBUTING](../CONTRIBUTING.md) |
| Code conventions for Lambdas, CDK, comments and tests | [CLAUDE.md](../CLAUDE.md) |
| Running the tests | [README — Running tests](../README.md#-running-tests) |
| Deploying, removing a deployment | [README — Getting started](../README.md#-getting-started), the `/deploy` skill, [CDK deploy failures](runbooks/cdk-deploy-failures.md) |
| Checking a deployment end to end | [Smoke test](guides/smoke-test.md) |
| Planned CI/CD | [CONTRIBUTING — CI/CD pipeline](../CONTRIBUTING.md#cicd-pipeline) (FR-42) |

## 10. Explicitly Out of Scope (for now)

The design envelope's [What it is not](design-envelope.md#what-it-is-not) and [Explicitly out of scope](design-envelope.md#explicitly-out-of-scope) lists hold the standing exclusions: fine-tuning, a production frontend, real-time streaming ingestion, multi-cloud and so on. These items were considered and dropped:

| Item | Why |
|---|---|
| Bedrock multi-agent collaboration | Builds on Bedrock Agents Classic, which is in maintenance mode ([ADR-020](architecture/adr/ADR-020-bedrock-agent-runtime-legacy.md)). Multi-agent work goes through `pipeline` and AgentCore. |
| Bedrock Prompt Flows runtime | No step-level hooks for the judge, human review or per-step cost tracking ([ADR-015](architecture/adr/ADR-015-prompt-flows-not-adopted.md)). Revisit if AWS adds step-level callbacks. |
| `bedrock-agent` runtime | Removed: Bedrock Agents Classic is in maintenance mode, and accounts that haven't used it can't create agents ([ADR-020](architecture/adr/ADR-020-bedrock-agent-runtime-legacy.md)). FR-41 replaces it. |
| Pipeline token streaming | With several steps, what to stream (the last step, every step, or steps with separators) has no settled answer, and the cost outweighs the benefit; results arrive by push or polling ([ADR-013](architecture/adr/ADR-013-pipeline-streaming-not-supported.md)). |
