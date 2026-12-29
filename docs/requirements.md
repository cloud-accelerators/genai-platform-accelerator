# GenAI Platform Accelerator — Requirements Specification

What the platform must do, what's built and what's still to do. Statuses reflect `main`: a PR that delivers a requirement, or part of one, ticks its acceptance criteria and updates its status in the same change. This document's history is in git (`git log -p docs/requirements.md`). [3. How to read this document](#3-how-to-read-this-document) explains each entry, and [4. Summary](#4-summary) lists every requirement with its status. The rules requests follow and what each action changes are in [Platform rules and state changes](architecture/platform-rules.md). Terms such as runtime, judge and knowledge index are explained in the [glossary](glossary.md).

**IDs.** Every requirement keeps its ID (FR-n or NFR-n) for good, numbered in one sequence; the next free number is FR-134. Its area is the part of the platform it mostly belongs to, matching the `area:` label on its issues. A removed requirement moves to [8. Explicitly Out of Scope](#8-explicitly-out-of-scope-for-now), and its ID isn't reused. A new feature gets a new requirement; a bug, or a fix that makes a requirement do what it already promises, is an unticked criterion in that requirement, which becomes Partial until it's fixed. A requirement found to be such a fix is merged the same way, and its entry stays, marked Merged.

**Order.** Entries are in ID order, functional then non-functional, so a new requirement goes last in its list. A change of priority or area doesn't move it. [2. Release gates](#2-release-gates) says what a deployment needs before real users.

**Open work.** This document says what each requirement is and how far it's built. Who's working on what, and in what order, is in GitHub Issues and the [Roadmap project](https://github.com/orgs/cloud-accelerators/projects/3). Each issue links to its requirement by ID and doesn't restate it. [Requirements and issues](../CONTRIBUTING.md#requirements-and-issues) explains how the two are kept in step.

## 1. Vision

A governed, multi-use-case GenAI layer between Amazon Bedrock and an organisation's users, its own staff and its customers alike, deployed into an existing AWS Landing Zone. It's an accelerator, not a product: it gives a delivery team the infrastructure and governance a GenAI service needs to be safe and responsible in production — authentication, guardrails, cost limits, quality checks, human review, audit and observability — for every use case, whoever builds it, so their effort goes into the use cases, the knowledge and the evaluation criteria.

The platform is a REST API. New use cases are data, registered at runtime; runtimes are pluggable behind one router; models are configuration, called through the model-agnostic Converse API. Who it's for, what it's designed to carry and what it deliberately isn't are in the [design envelope](design-envelope.md) and the README's [What it is](../README.md#-what-it-is).

## 2. Release gates

Some requirements must be met before a deployment takes on more risk, whatever their priority:

| Before | Needed |
|---|---|
| The first real users | FR-36, FR-37, FR-38, FR-39, FR-76, FR-83, FR-88, FR-117, FR-118, FR-121 and FR-130 |
| The first external use case ([ADR-022]) | Also FR-44, FR-48, FR-59, FR-90, FR-91, FR-92, FR-98, FR-99, FR-106 and FR-131 |
| A use case reached through a backend, chat channel or phone line | Also FR-111 and FR-112 |
| Any special-category data | Also FR-95 |
| A use case that collects identity, card or bank details | Also FR-126 |

This document sets what's needed and how important it is, not the order the work is done in. The order, and which work belongs to each milestone (Public alpha, Public beta and later releases), are on the [Roadmap project](https://github.com/orgs/cloud-accelerators/projects/3).

## 3. How to read this document

[4. Summary](#4-summary) lists every requirement on one line, with its area, priority and status, in two tables: [functional](#functional-requirements) and [non-functional](#non-functional-requirements). Each ID links to its entry in [5. Functional requirements](#5-functional-requirements) or [6. Non-functional requirements](#6-non-functional-requirements), which has:

| Part | What it holds |
|---|---|
| **Heading** | The permanent ID, FR-n or NFR-n, and a short name |
| **Priority** | How important it is (scale below) |
| **Status** | How much of it is built (statuses below) |
| **Area** | The part of the platform it mostly belongs to, matching the `area:` label on its issues |
| **Description** | What the platform must do, in plain English |
| **Acceptance criteria** | Pass/fail checks: the definition of done. Setting names and endpoints appear only where they help to check a criterion |
| **Why** | Why it's needed, linking the ADRs behind it |

**Acceptance criteria** are a checklist under that label:

| Mark | Meaning |
|---|---|
| Ticked (`- [x]`) | Met: built and on `main` |
| Unticked (`- [ ]`) | A gap: not met yet. A gap whose priority differs from the requirement's shows its own, such as **(Low)** |
| *(Optional)* | Worth doing, but not needed for the requirement to be Done |

**Statuses:** **Done**: every criterion is ticked, apart from optional ones. **Partial**: some are ticked; the unticked ones are what's missing. **Not started**: none are ticked. **Merged**: found to be a fix to another requirement and folded into it as a gap; the entry stays so its ID isn't reused.

**Priorities:**

| Priority | Definition |
|---|---|
| **Critical** | The platform can't work without it |
| **High** | Significant for users or for the system's integrity; needed before most real deployments |
| **Medium** | Adds real value; the platform works without it, noticeably less complete |
| **Low** | Improves the experience; fine to leave until a deployment needs it |

**Filtering:** `python src/scripts/requirements.py` lists requirements by status, area or priority, such as `--status Partial --area security`, and `--gaps` lists the unticked criteria. It also writes the summary from the entries (`--write`): edit an entry, then run it, rather than editing the summary by hand.

## 4. Summary

<!-- summary:start: written by src/scripts/requirements.py --write; edit the entries below instead -->
### Functional requirements

| ID | Feature | Area | Priority | Status |
|---|---|---|---|---|
| [FR&#8209;1](#fr-1-single-query-endpoint) | Single query endpoint | runtimes | Critical | Done |
| [FR&#8209;2](#fr-2-use-case-registry) | Use case registry | runtimes | Critical | Done |
| [FR&#8209;3](#fr-3-simple-rag-runtime) | Simple RAG runtime | runtimes | Critical | Partial |
| [FR&#8209;4](#fr-4-strands-runtime) | Strands runtime | runtimes | High | Done |
| [FR&#8209;5](#fr-5-pipeline-runtime) | Pipeline runtime | runtimes | Medium | Done |
| [FR&#8209;6](#fr-6-async-execution) | Async execution | runtimes | Critical | Partial |
| [FR&#8209;7](#fr-7-async-failure-handling) | Async failure handling | runtimes | High | Done |
| [FR&#8209;8](#fr-8-websocket-push) | WebSocket push | runtimes | Medium | Done |
| [FR&#8209;9](#fr-9-document-ingestion) | Document ingestion | knowledge | Critical | Partial |
| [FR&#8209;10](#fr-10-stale-chunk-clean-up) | Stale chunk clean-up | knowledge | High | Done |
| [FR&#8209;11](#fr-11-pluggable-vector-stores) | Pluggable vector stores | knowledge | Critical | Done |
| [FR&#8209;12](#fr-12-per-use-case-backend) | Per-use-case backend | knowledge | Medium | Done |
| [FR&#8209;13](#fr-13-semantic-cache) | Semantic cache | runtimes | High | Done |
| [FR&#8209;14](#fr-14-conversation-memory) | Conversation memory | runtimes | High | Done |
| [FR&#8209;15](#fr-15-llm-as-judge) | LLM-as-Judge | quality | Critical | Partial |
| [FR&#8209;16](#fr-16-use-case-scoped-judge-grounding) | Use-case-scoped judge grounding | quality | Medium | Done |
| [FR&#8209;17](#fr-17-human-review) | Human review | quality | Critical | Partial |
| [FR&#8209;18](#fr-18-review-notifications) | Review notifications | quality | High | Done |
| [FR&#8209;19](#fr-19-guardrails) | Guardrails | security | Critical | Partial |
| [FR&#8209;20](#fr-20-pre-validation) | Pre-validation | security | Medium | Done |
| [FR&#8209;21](#fr-21-token-budgets) | Token budgets | runtimes | High | Partial |
| [FR&#8209;22](#fr-22-model-failover) | Model failover | runtimes | High | Partial |
| [FR&#8209;23](#fr-23-prompt-management) | Prompt management | runtimes | Medium | Done |
| [FR&#8209;24](#fr-24-intelligent-prompt-routing) | Intelligent prompt routing | runtimes | Low | Done |
| [FR&#8209;25](#fr-25-nightly-evaluation) | Nightly evaluation | quality | High | Partial |
| [FR&#8209;26](#fr-26-idempotent-queries) | Idempotent queries | runtimes | Medium | Done |
| [FR&#8209;27](#fr-27-audit-log) | Audit log | security | Critical | Done |
| [FR&#8209;28](#fr-28-pii-scrubbing-in-the-audit-log) | PII scrubbing in the audit log | security | High | Done |
| [FR&#8209;29](#fr-29-session-erasure) | Session erasure | security | High | Partial |
| [FR&#8209;30](#fr-30-auth-modes) | Auth modes | security | Critical | Done |
| [FR&#8209;31](#fr-31-network-modes) | Network modes | infra | Critical | Partial |
| [FR&#8209;32](#fr-32-per-deployment-naming) | Per-deployment naming | infra | High | Done |
| [FR&#8209;33](#fr-33-example-use-cases) | Example use cases | frontends | Medium | Done |
| [FR&#8209;34](#fr-34-example-frontends) | Example frontends | frontends | Low | Done |
| [FR&#8209;35](#fr-35-claude-code-skills) | Claude Code skills | development | Low | Partial |
| [FR&#8209;36](#fr-36-reviewer-and-admin-roles) | Reviewer and admin roles | security | Critical | Done |
| [FR&#8209;37](#fr-37-model-lifecycle-alerts) | Model lifecycle alerts | observability | High | Done |
| [FR&#8209;38](#fr-38-build-the-strands-container-in-cdk) | Build the Strands container in CDK | infra | High | Done |
| [FR&#8209;39](#fr-39-erase-agentcore-memory-with-a-session) | Erase AgentCore Memory with a session | security | High | Done |
| [FR&#8209;40](#fr-40-conditional-vpc-endpoints-and-a-public-service-network) | Conditional VPC endpoints and a public service network | infra | High | Done |
| [FR&#8209;41](#fr-41-managed-agent-runtime) | Managed-agent runtime | runtimes | High | Done |
| [FR&#8209;42](#fr-42-ci-pipeline) | CI pipeline | development | High | Done |
| [FR&#8209;43](#fr-43-websocket-api-throttling) | WebSocket API throttling | security | High | Not&nbsp;started |
| [FR&#8209;44](#fr-44-per-user-request-rate-limiting) | Per-user request rate limiting | security | High | Not&nbsp;started |
| [FR&#8209;45](#fr-45-external-credentials-pattern) | External credentials pattern | security | Medium | Not&nbsp;started |
| [FR&#8209;46](#fr-46-evaluation-model-comparison) | Evaluation model comparison | quality | Medium | Not&nbsp;started |
| [FR&#8209;47](#fr-47-cost-dashboard) | Cost dashboard | observability | Medium | Not&nbsp;started |
| [FR&#8209;48](#fr-48-per-use-case-reviewers) | Per-use-case reviewers | security | High | Not&nbsp;started |
| [FR&#8209;49](#fr-49-hybrid-search-and-reranking) | Hybrid search and reranking | knowledge | High | Partial |
| [FR&#8209;50](#fr-50-point-in-time-recovery-on-the-review-queue) | Point-in-time recovery on the review queue | infra | — | Merged |
| [FR&#8209;51](#fr-51-per-use-case-chunk-settings) | Per-use-case chunk settings | knowledge | Low | Not&nbsp;started |
| [FR&#8209;52](#fr-52-several-guardrails) | Several guardrails | security | Medium | Partial |
| [FR&#8209;53](#fr-53-saml-identity-providers) | SAML identity providers | security | Low | Not&nbsp;started |
| [FR&#8209;54](#fr-54-knowledge-base-on-opensearch-serverless) | Knowledge Base on OpenSearch Serverless | knowledge | Low | Not&nbsp;started |
| [FR&#8209;55](#fr-55-reasoning-model-support) | Reasoning-model support | runtimes | — | Merged |
| [FR&#8209;56](#fr-56-structured-judge-output) | Structured judge output | quality | — | Merged |
| [FR&#8209;57](#fr-57-data-residency-controls) | Data residency controls | security | Medium | Partial |
| [FR&#8209;58](#fr-58-customer-managed-kms-keys) | Customer-managed KMS keys | security | Medium | Done |
| [FR&#8209;59](#fr-59-review-outcomes-for-the-asker) | Review outcomes for the asker | runtimes | High | Partial |
| [FR&#8209;60](#fr-60-slos-and-slis) | SLOs and SLIs | observability | Medium | Not&nbsp;started |
| [FR&#8209;61](#fr-61-synthetic-canary) | Synthetic canary | observability | Medium | Not&nbsp;started |
| [FR&#8209;62](#fr-62-review-notification-channels) | Review notification channels | observability | Medium | Not&nbsp;started |
| [FR&#8209;63](#fr-63-prompt-regression-testing-in-ci) | Prompt regression testing in CI | development | Medium | Not&nbsp;started |
| [FR&#8209;64](#fr-64-long-term-audit-retention) | Long-term audit retention | security | Medium | Not&nbsp;started |
| [FR&#8209;65](#fr-65-lambda-aliases-and-canary-deploys) | Lambda aliases and canary deploys | infra | Low | Not&nbsp;started |
| [FR&#8209;66](#fr-66-dead-letter-queue-for-failed-agent-requests) | Dead-letter queue for failed agent requests | runtimes | Low | Not&nbsp;started |
| [FR&#8209;67](#fr-67-agent-tool-call-observability) | Agent tool-call observability | observability | Low | Not&nbsp;started |
| [FR&#8209;68](#fr-68-more-strands-agent-examples) | More Strands agent examples | runtimes | Low | Not&nbsp;started |
| [FR&#8209;69](#fr-69-bedrock-data-automation-pre-processing) | Bedrock Data Automation pre-processing | knowledge | Low | Not&nbsp;started |
| [FR&#8209;70](#fr-70-claim-level-provenance) | Claim-level provenance | quality | Low | Not&nbsp;started |
| [FR&#8209;71](#fr-71-strands-token-streaming) | Strands token streaming | runtimes | Low | Not&nbsp;started |
| [FR&#8209;72](#fr-72-cross-region-disaster-recovery) | Cross-Region disaster recovery | infra | Low | Partial |
| [FR&#8209;73](#fr-73-agent-skills-for-strands) | Agent Skills for Strands | runtimes | Low | Not&nbsp;started |
| [FR&#8209;74](#fr-74-bring-your-own-agent-framework) | Bring your own agent framework | runtimes | Low | Not&nbsp;started |
| [FR&#8209;75](#fr-75-private-deployment-with-no-internet-egress) | Private deployment with no internet egress | infra | Medium | Not&nbsp;started |
| [FR&#8209;76](#fr-76-load-test-against-the-scale-envelope) | Load test against the scale envelope | infra | High | Not&nbsp;started |
| [FR&#8209;77](#fr-77-restore-procedure) | Restore procedure | infra | Low | Done |
| [FR&#8209;78](#fr-78-semantic-cache-beyond-5000-entries) | Semantic cache beyond ~5,000 entries | runtimes | Medium | Partial |
| [FR&#8209;79](#fr-79-pluggable-vector-store-extension-point) | Pluggable vector store extension point | knowledge | Medium | Not&nbsp;started |
| [FR&#8209;80](#fr-80-other-vector-stores-through-a-bedrock-knowledge-base) | Other vector stores through a Bedrock Knowledge Base | knowledge | Low | Not&nbsp;started |
| [FR&#8209;81](#fr-81-file-input-in-questions) | File input in questions | runtimes | Medium | Not&nbsp;started |
| [FR&#8209;82](#fr-82-multi-page-scanned-pdfs) | Multi-page scanned PDFs | knowledge | — | Merged |
| [FR&#8209;83](#fr-83-use-case-access-control) | Use case access control | security | High | Done |
| [FR&#8209;84](#fr-84-end-user-feedback) | End-user feedback | quality | Medium | Not&nbsp;started |
| [FR&#8209;85](#fr-85-upgrading-a-deployment) | Upgrading a deployment | infra | Medium | Not&nbsp;started |
| [FR&#8209;86](#fr-86-users-access-to-their-own-data) | Users' access to their own data | security | Medium | Not&nbsp;started |
| [FR&#8209;87](#fr-87-cost-per-use-case) | Cost per use case | observability | Medium | Not&nbsp;started |
| [FR&#8209;88](#fr-88-capacity-settings-and-service-quotas) | Capacity settings and service quotas | infra | High | Partial |
| [FR&#8209;89](#fr-89-per-use-case-request-limits) | Per-use-case request limits | runtimes | Medium | Not&nbsp;started |
| [FR&#8209;90](#fr-90-use-case-audience-and-data-class) | Use case audience and data class | security | High | Not&nbsp;started |
| [FR&#8209;91](#fr-91-several-identity-providers-in-one-deployment) | Several identity providers in one deployment | security | High | Not&nbsp;started |
| [FR&#8209;92](#fr-92-per-user-semantic-cache) | Per-user semantic cache | security | High | Not&nbsp;started |
| [FR&#8209;93](#fr-93-agent-tools-acting-as-the-signed-in-user) | Agent tools acting as the signed-in user | security | High | Partial |
| [FR&#8209;94](#fr-94-hardening-for-public-clients) | Hardening for public clients | security | Medium | Not&nbsp;started |
| [FR&#8209;95](#fr-95-special-category-data-baseline) | Special-category data baseline | security | Medium | Not&nbsp;started |
| [FR&#8209;96](#fr-96-api-compatibility-for-long-lived-clients) | API compatibility for long-lived clients | runtimes | Medium | Not&nbsp;started |
| [FR&#8209;97](#fr-97-delegated-use-case-administration) | Delegated use case administration | security | Medium | Not&nbsp;started |
| [FR&#8209;98](#fr-98-ai-disclosure) | AI disclosure | frontends | Medium | Not&nbsp;started |
| [FR&#8209;99](#fr-99-erasing-all-of-a-users-data) | Erasing all of a user's data | security | High | Not&nbsp;started |
| [FR&#8209;100](#fr-100-caller-identity-behind-the-internal-alb) | Caller identity behind the internal ALB | infra | — | Merged |
| [FR&#8209;101](#fr-101-every-lambda-and-the-agentcore-runtime-in-the-vpc) | Every Lambda and the AgentCore Runtime in the VPC | infra | High | Done |
| [FR&#8209;102](#fr-102-keeping-the-agentcore-runtime-out-of-the-vpc) | Keeping the AgentCore Runtime out of the VPC | infra | Medium | Done |
| [FR&#8209;103](#fr-103-each-use-case-choosing-its-agents-network) | Each use case choosing its agent's network | infra | Low | Not&nbsp;started |
| [FR&#8209;104](#fr-104-private-and-custom-models) | Private and custom models | runtimes | Low | Not&nbsp;started |
| [FR&#8209;105](#fr-105-system-tests-against-a-deployed-environment) | System tests against a deployed environment | quality | Medium | Partial |
| [FR&#8209;106](#fr-106-budgets-for-each-customer) | Budgets for each customer | runtimes | High | Not&nbsp;started |
| [FR&#8209;107](#fr-107-cache-freshness-per-use-case) | Cache freshness per use case | runtimes | Medium | Not&nbsp;started |
| [FR&#8209;108](#fr-108-alert-routing) | Alert routing | observability | Low | Not&nbsp;started |
| [FR&#8209;109](#fr-109-corrections-to-a-pipelines-answers) | Corrections to a pipeline's answers | quality | — | Merged |
| [FR&#8209;110](#fr-110-removing-access-at-once) | Removing access at once | security | High | Not&nbsp;started |
| [FR&#8209;111](#fr-111-callers-through-a-trusted-backend-or-channel) | Callers through a trusted backend or channel | security | High | Not&nbsp;started |
| [FR&#8209;112](#fr-112-minimum-assurance-per-use-case) | Minimum assurance per use case | security | High | Not&nbsp;started |
| [FR&#8209;113](#fr-113-callback-delivery-of-async-answers) | Callback delivery of async answers | runtimes | Medium | Not&nbsp;started |
| [FR&#8209;114](#fr-114-more-than-one-sign-in-method-per-deployment) | More than one sign-in method per deployment | security | Medium | Not&nbsp;started |
| [FR&#8209;115](#fr-115-tools-per-use-case) | Tools per use case | security | High | Done |
| [FR&#8209;116](#fr-116-bring-your-own-agent-container) | Bring your own agent container | runtimes | Medium | Not&nbsp;started |
| [FR&#8209;117](#fr-117-conversations-owned-and-listed-per-caller) | Conversations owned and listed per caller | security | High | Done |
| [FR&#8209;118](#fr-118-review-decisions-in-the-askers-conversation) | Review decisions in the asker's conversation | quality | High | Done |
| [FR&#8209;119](#fr-119-cache-hits-for-follow-up-questions) | Cache hits for follow-up questions | runtimes | Low | Not&nbsp;started |
| [FR&#8209;120](#fr-120-deleting-a-use-case-and-its-data) | Deleting a use case and its data | security | Medium | Done |
| [FR&#8209;121](#fr-121-allowed-models) | Allowed models | security | High | Done |
| [FR&#8209;122](#fr-122-malware-scanning-of-uploaded-documents) | Malware scanning of uploaded documents | security | Medium | Not&nbsp;started |
| [FR&#8209;123](#fr-123-a-landing-zones-shared-vpc-endpoints) | A Landing Zone's shared VPC endpoints | infra | Medium | Not&nbsp;started |
| [FR&#8209;124](#fr-124-private-api-callers-from-other-networks) | Private API callers from other networks | infra | Medium | Not&nbsp;started |
| [FR&#8209;125](#fr-125-mcp-servers-named-directly-by-managed-agents) | MCP servers named directly by managed agents | runtimes | Low | Not&nbsp;started |
| [FR&#8209;126](#fr-126-sensitive-input-outside-the-conversation) | Sensitive input outside the conversation | security | Medium | Not&nbsp;started |
| [FR&#8209;127](#fr-127-bedrock-rag-evaluation) | Bedrock RAG evaluation | quality | Medium | Not&nbsp;started |
| [FR&#8209;128](#fr-128-agent-tools-that-change-things) | Agent tools that change things | runtimes | Medium | Not&nbsp;started |
| [FR&#8209;129](#fr-129-autonomous-agents) | Autonomous agents | runtimes | Low | Not&nbsp;started |
| [FR&#8209;130](#fr-130-untrusted-content-in-prompts) | Untrusted content in prompts | security | High | Done |
| [FR&#8209;131](#fr-131-use-case-card) | Use case card | security | Medium | Not&nbsp;started |
| [FR&#8209;132](#fr-132-structured-answers) | Structured answers | runtimes | Medium | Not&nbsp;started |
| [FR&#8209;133](#fr-133-questions-over-structured-data) | Questions over structured data | knowledge | Low | Not&nbsp;started |

### Non-functional requirements

| ID | Feature | Area | Priority | Status |
|---|---|---|---|---|
| [NFR&#8209;1](#nfr-1-least-privilege) | Least privilege | security | Critical | Done |
| [NFR&#8209;2](#nfr-2-protected-entry-point) | Protected entry point | security | Critical | Partial |
| [NFR&#8209;3](#nfr-3-encryption) | Encryption | security | Critical | Done |
| [NFR&#8209;4](#nfr-4-no-secrets-in-code-or-config) | No secrets in code or config | security | Critical | Done |
| [NFR&#8209;5](#nfr-5-observability) | Observability | observability | High | Done |
| [NFR&#8209;6](#nfr-6-latency) | Latency | runtimes | High | Done |
| [NFR&#8209;7](#nfr-7-scale) | Scale | infra | High | Not&nbsp;started |
| [NFR&#8209;8](#nfr-8-availability-and-recovery) | Availability and recovery | infra | High | Partial |
| [NFR&#8209;9](#nfr-9-model-portability) | Model portability | runtimes | High | Partial |
| [NFR&#8209;10](#nfr-10-partition-portability) | Partition portability | infra | Medium | Done |
| [NFR&#8209;11](#nfr-11-cost-proportionate-to-use) | Cost proportionate to use | infra | High | Partial |
| [NFR&#8209;12](#nfr-12-data-residency) | Data residency | security | Medium | Partial |
| [NFR&#8209;13](#nfr-13-repeatable-deployment) | Repeatable deployment | infra | High | Done |
| [NFR&#8209;14](#nfr-14-testable-without-aws) | Testable without AWS | development | High | Done |
| [NFR&#8209;15](#nfr-15-verification-gate) | Verification gate | development | High | Done |
| [NFR&#8209;16](#nfr-16-supply-chain-checks) | Supply-chain checks | development | High | Done |
| [NFR&#8209;17](#nfr-17-decisions-documented) | Decisions documented | quality | Medium | Done |
| [NFR&#8209;18](#nfr-18-docs-in-sync) | Docs in sync | quality | Medium | Done |
| [NFR&#8209;19](#nfr-19-mixed-audiences) | Mixed audiences | security | High | Partial |
<!-- summary:end -->

## 5. Functional requirements

### FR-1 Single query endpoint

**Priority:** Critical · **Status:** Done · **Area:** runtimes

**Description:** Must answer every use case through one signed-in endpoint, with the same checks on every question before it reaches the use case's runtime.

**Acceptance criteria:**

- [x] `POST /query?useCaseId=…` serves every runtime
- [x] A request that isn't signed in is refused
- [x] The checks run in the order in the [platform rules](architecture/platform-rules.md#rules), and a failed check means no model is called

**Why:** Clients integrate once, and no use case can skip authentication, budgets, guardrails or the audit log by having an entry point of its own.

### FR-2 Use case registry

**Priority:** Critical · **Status:** Done · **Area:** runtimes

**Description:** Must let administrators add, change and retire use cases while the platform runs, checking each against what the deployment supports.

**Acceptance criteria:**

- [x] Use cases are registered, changed and deregistered through `/registry`, with no deploy
- [x] A use case naming a runtime or backend the deployment doesn't have is refused
- [x] Every question names a registered use case, and a document uploaded outside a use case's folder isn't indexed
- [x] One setting, `deploymentType`, decides whether a deployment gets dev's rules or production's, never the environment name. Without it, production's apply
- [x] New values of `ragTopK`, `maxTokens` and `maxConversationTurns` above their maximums are refused; use cases already above one keep working, and administrators see which
- [x] Each change to a use case is kept, with who made it, when, and its settings before and after, and administrators can list a use case's changes

**Why:** A new use case should take minutes, not a release. Without its past settings, nobody can say what a use case was set to when it gave an answer, or which change made its scores fall ([ADR-029], [ADR-030]).

### FR-3 Simple RAG runtime

**Priority:** Critical · **Status:** Partial · **Area:** runtimes

**Description:** Must answer questions from a use case's own documents, using the conversation so far, within the API's time limit.

**Acceptance criteria:**

- [x] `simple-rag` answers from the use case's documents, with its sources
- [x] Follow-up questions see the earlier turns
- [x] The answer can be streamed as it's written, when it can't be sent for human review. If the connection closes partway through, the answer is still finished, judged, saved and counted towards the budgets
- [ ] **(Medium)** Answers arrive within API Gateway's 29-second limit: the router passes the time left to each call it makes, so a slow call ends with an error the user can retry, not a timeout. Needs timing data from load testing (FR-76)

**Why:** Answering from documents is where many assistants start, and answering from the documents rather than the model's memory is what makes an answer checkable.

### FR-4 Strands runtime

**Priority:** High · **Status:** Done · **Area:** runtimes

**Description:** Must run agents that work in several steps and use tools, with document search and a long-term memory of each user.

**Acceptance criteria:**

- [x] `strands` runs in the shared AgentCore Runtime container or a use case's own agent Lambda
- [x] Tools: knowledge search, MCP servers and AgentCore Gateway
- [x] MCP servers over streamable HTTP or SSE, with keys kept in Secrets Manager, and their tools re-read every 5 minutes
- [x] MCP servers checked on dev in a VPC, with the example MCP server
- [x] Per-user long-term memory ([AgentCore](architecture/agentcore.md))

**Why:** Some tasks need several steps across several systems; AgentCore gives agents session isolation and identity without the platform running servers ([ADR-006], [ADR-012]).

### FR-5 Pipeline runtime

**Priority:** Medium · **Status:** Done · **Area:** runtimes

**Description:** Must chain registered use cases in order, each step's answer becoming the next step's context, judging only the final answer.

**Acceptance criteria:**

- [x] Each step's answer is passed to the next as context
- [x] The judge scores the final answer once
- [x] Each step runs where its use case does, including a `strands` step's agent Lambda or the shared container
- [x] The registry refuses a step that isn't registered or is itself a pipeline

**Why:** Many tasks are "retrieve, then reformat" or "draft, then check"; composing existing use cases avoids writing an agent for them.

### FR-6 Async execution

**Priority:** Critical · **Status:** Partial · **Area:** runtimes

**Description:** Must accept an agent request without waiting for the agent, run it in the background, and let the caller collect the answer.

**Acceptance criteria:**

- [x] Agent and pipeline requests return `202` with a `requestId` once the router has checked them, without waiting for the agent
- [x] They run in a Step Functions workflow
- [x] `GET /query/{requestId}` returns the result
- [ ] **(Low)** Pipeline steps run as Step Functions states, so the pipeline executor isn't held open for the whole pipeline

**Why:** Agents can take minutes, longer than API Gateway's 29-second limit ([ADR-011]). A Lambda still waits for each run: the agent dispatcher for the agent, and the pipeline executor for every step.

### FR-7 Async failure handling

**Priority:** High · **Status:** Done · **Area:** runtimes

**Description:** Must record a failed agent request as failed and tell the caller.

**Acceptance criteria:**

- [x] A failed execution is recorded as `FAILED`
- [x] The caller sees the failure by polling or push
- [x] An unexpected error, or a runtime's, gives the caller a general message and a request ID, with the details in the logs. A warning the user must act on, such as that an action may already have been made, is still shown

**Why:** Otherwise a polling client waits until the result expires, with no answer and no error.

### FR-8 WebSocket push

**Priority:** Medium · **Status:** Done · **Area:** runtimes

**Description:** Must push delayed answers and streamed text to the signed-in caller's own live connection.

**Acceptance criteria:**

- [x] Async results and streamed tokens are pushed to the caller's WebSocket connection
- [x] A client is told its `connectionId`
- [x] Results go only to the caller's own connection

**Why:** Polling adds delay and load, and push gives a chat UI live answers; delivering only to the caller stops results reaching other users ([ADR-014]).

### FR-9 Document ingestion

**Priority:** Critical · **Status:** Partial · **Area:** knowledge

**Description:** Must index any supported document uploaded to a use case's folder, with no other step.

**Acceptance criteria:**

- [x] PDFs are indexed whether digital, scanned or both, read page by page
- [x] Word (`.docx`), HTML, CSV, text and Markdown are indexed
- [x] A document too short to split is kept whole
- [x] Chunks split at sentence boundaries by default, or by the use case's strategy
- [x] An upload through the admin console or API records who uploaded it
- [x] Scanned pages are read on the Knowledge Base the platform creates, by a foundation model as its parser ([Vector store](configuration.md#vector-store-retrieval-backend))
- [ ] **(Low)** Image files (`.png`, `.jpg`) are indexed, read with Textract like scanned pages
- [ ] **(Low)** An upload through the console or API resumes after a dropped connection (files are at most 50 MB)
- [ ] *(Optional)* Ingestion reports the documents that contain personal details, so an administrator can check they belong in the use case's knowledge ([ADR-029])

**Why:** Knowledge goes stale unless updating it is as easy as copying a file; sentence-boundary chunks keep meaning together, which improves retrieval ([ADR-003]). Knowledge Base use cases are parsed by Bedrock instead, whose default parser reads only a document's text, so a scanned page is lost unless a foundation model parses it.

### FR-10 Stale chunk clean-up

**Priority:** High · **Status:** Done · **Area:** knowledge

**Description:** Must replace a document's old passages when it's uploaded again, remove them when it's deleted, and move them when its use case's index changes.

**Acceptance criteria:**

- [x] Uploading a document again replaces its earlier chunks
- [x] Deleting a document deletes its chunks
- [x] Changing a use case's index or backend moves its documents and reviewed answers to the new one, and deletes the old index if no other use case uses it
- [x] Indexes no registered use case uses are reported daily

**Why:** Old chunks would be retrieved alongside the new version and give contradictory answers, and a deleted document would still be quoted.

### FR-11 Pluggable vector stores

**Priority:** Critical · **Status:** Done · **Area:** knowledge

**Description:** Must store and search documents in S3 Vectors, OpenSearch Serverless or a Bedrock Knowledge Base, chosen by configuration.

**Acceptance criteria:**

- [x] S3 Vectors is the default; OpenSearch Serverless and Bedrock Knowledge Bases can be chosen
- [x] Titan Text Embeddings v1 and v2 and Cohere Embed v3 work with every backend and the semantic cache
- [x] Synth refuses any other embedding model
- [x] Every stored vector and cached answer records its embedding model, and searches compare only the current model's
- [x] The Bedrock Knowledge Bases backend passes the system tests on a deployment, with the Knowledge Base the platform creates and with one of the deployer's own
- [x] The OpenSearch Serverless backend passes the system tests on a deployment
- [x] After the deployment's backend or embedding model changes, one script ingests the documents and reviewed answers of every use case affected again

**Why:** Needs differ: S3 Vectors is pay-per-use for small deployments, OpenSearch Serverless suits large indexes, and a Knowledge Base gives AWS-managed parsing and sync ([ADR-007], [ADR-019]). Either change leaves the new index empty until every document is ingested again, which by hand would mean re-uploading each one.

### FR-12 Per-use-case backend

**Priority:** Medium · **Status:** Done · **Area:** knowledge

**Description:** Must let each use case use any vector store the deployment created.

**Acceptance criteria:**

- [x] A use case can choose any backend the deployment created ([letting use cases choose](guides/choosing-a-vector-store.md#letting-use-cases-choose))
- [x] OpenSearch Serverless stays deployment-wide

**Why:** One deployment can serve a use case that needs a Knowledge Base alongside others on the cheaper default; an OpenSearch Serverless collection has a fixed cost ([ADR-019]).

### FR-13 Semantic cache

**Priority:** High · **Status:** Done · **Area:** runtimes

**Description:** Must answer a question from a stored answer when it means the same as one already asked of the same use case.

**Acceptance criteria:**

- [x] Matches at `similarityThreshold` (default 0.92), within one use case
- [x] The cache and session rules in the [platform rules](architecture/platform-rules.md#rules) hold

**Why:** Repeat questions are common, and a cached answer costs no tokens and returns in milliseconds; scoping it to the use case stops one domain's answers reaching another ([ADR-002]).

### FR-14 Conversation memory

**Priority:** High · **Status:** Done · **Area:** runtimes

**Description:** Must keep each conversation so follow-up questions have context, and give agents a memory of each user across conversations.

**Acceptance criteria:**

- [x] Earlier turns are used with each follow-up
- [x] Strands agents remember each user's preferences across sessions (AgentCore Memory)
- [x] A use case only uses what it learned about a user itself, never what another use case or user's conversations taught it, and extracted memories have an expiry

**Why:** Users ask follow-ups ("and for part-time staff?") that make no sense on their own.

### FR-15 LLM-as-Judge

**Priority:** Critical · **Status:** Partial · **Area:** quality

**Description:** Must score each answer before it's returned, using a separate, cheaper model, for use cases that have the judge on.

**Acceptance criteria:**

- [x] Answers are scored 1–5 before they're returned
- [x] When the judge and human review are both on, an answer is released only after the judge passes it, and an escalated one is never streamed
- [x] In the default `grounded` mode, the judge checks that the claims are in the sources and that the answer addresses the question
- [x] The judge uses a different model from the answer
- [x] The judge's prompt keeps the content it marks inside delimiters the content can't imitate
- [x] A verdict with invalid JSON never breaks the judge: forced tool use with a JSON schema where the model supports it, the current parser as the fallback
- [x] The question and answer are checked for prompt attacks before the judge scores them; checking document passages is part of FR-130
- [ ] **(Low)** How often reviewers approve, unchanged, an answer the judge failed is reported per use case ([ADR-029])
- [ ] *(Optional)* A set share of the answers the judge passes goes to review, so a person checks it isn't passing wrong ones

**Why:** Models can answer confidently without support from the sources, or from the sources without answering the question; scoring each answer lets a doubtful one go to a person instead of the user.

### FR-16 Use-case-scoped judge grounding

**Priority:** Medium · **Status:** Done · **Area:** quality

**Description:** Must, when the judge checks against a Knowledge Base, use only the use case's own documents.

**Acceptance criteria:**

- [x] Grounding against a Knowledge Base is filtered to the use case's documents ([judge grounding](configuration.md#judge-grounding-source))

**Why:** Other use cases' documents could pass an answer that its own sources don't support.

### FR-17 Human review

**Priority:** Critical · **Status:** Partial · **Area:** quality

**Description:** Must send a low-scoring answer to a reviewer, wait for their decision, and use an approved correction to improve later answers.

**Acceptance criteria:**

- [x] An answer scored below the use case's threshold goes to review
- [x] The workflow waits up to `hitlTimeoutHours` (default 24) without holding a Lambda
- [x] A reviewer approves, optionally with a correction, or rejects
- [x] A reviewer can add an approved answer to the use case's knowledge. It's off by default
- [x] Only a redacted, general version of the question is indexed with it, never the user's own. The question is refused if personal details are found in it, and the answer if high-risk ones are
- [x] An answer is added only once its approval has gone through. A decision that fails, or is later changed, adds nothing
- [ ] **(Low)** A correction to a pipeline's answer is saved where one of its steps will find it

**Why:** Some answers need a person to vouch for them, and each correction improves the next answer to the same question ([ADR-011]).

### FR-18 Review notifications

**Priority:** High · **Status:** Done · **Area:** quality

**Description:** Must tell reviewers about each answer waiting for them, and tell subscribed users the outcome.

**Acceptance criteria:**

- [x] Reviewers are emailed about each escalation
- [x] Outcomes are sent to subscribed users

**Why:** A review queue nobody knows about isn't reviewed within the 24 hours.

### FR-19 Guardrails

**Priority:** Critical · **Status:** Partial · **Area:** security

**Description:** Must apply the same content safety rules to every question and answer.

**Acceptance criteria:**

- [x] A Bedrock Guardrail checks every question and answer: denied topics, PII, competitor names and prompt attacks
- [x] A blocked request gets a refusal, not an answer
- [x] Personal details in the user's messages are masked before any runtime's model sees them
- [ ] **(Medium)** Guardrails are used at a published version, not the working draft, so a change can be tested first and rolled back
- [ ] **(Medium)** Personal details are masked once, and only the masked text is sent on and stored

**Why:** Content policy has to hold for every use case and model, whatever the system prompt says.

### FR-20 Pre-validation

**Priority:** Medium · **Status:** Done · **Area:** security

**Description:** Must check a request before any model is called, and turn away unsuitable ones.

**Acceptance criteria:**

- [x] PII and language are detected with Comprehend
- [x] A request that fails is refused before any model call
- [x] A card, passport or US Social Security number anywhere in a question is refused when Comprehend is more than 90% sure of it
- [x] That check is a setting, on by default even when the guardrail handles PII

**Why:** Refusing an unsuitable request before inference avoids paying for it, and stops PII reaching the model. Checking images is part of file input (FR-81): pre-validation has an image check, but no request can carry an image yet.

### FR-21 Token budgets

**Priority:** High · **Status:** Partial · **Area:** runtimes

**Description:** Must enforce daily limits on AI model use, overall, per user and per use case, checking them before any model is called.

**Acceptance criteria:**

- [x] Global, per-user and per-use-case daily token budgets are checked before any model call
- [x] An exhausted budget returns `429`
- [x] Budgets change without a deploy
- [x] A question is refused with a `503` when a budget can't be checked, with an override for incidents; failing to check a budget or record use raises an alarm
- [x] The judge's reported tokens count towards every budget
- [x] Tokens reported by failed agent runs, and by first attempts before a fallback, count towards every budget. A run that crashes or times out before reporting its tokens can't be counted
- [x] An agent run in the shared Strands container stops when it reaches its step limit. Agent Lambdas run their own loops, so they set their own
- [ ] **(Medium)** A budget is a hard cap: tokens are reserved before a question runs, and each user has a limit on questions in progress. Until then, questions already running can go over
- [ ] **(Low)** Each use case gets a default share of the global budget unless it sets its own. Existing use cases over it keep working, and administrators see which

**Why:** Without limits, one user, a runaway loop or a popular use case can run up an unbounded bill.

### FR-22 Model failover

**Priority:** High · **Status:** Partial · **Area:** runtimes

**Description:** Must switch any model the platform calls to its backup after repeated failures, switch back once it recovers, and retry a failed call on the backup.

**Acceptance criteria:**

- [x] A use case's own model, the deployment's model and the judge's model all fail over
- [x] After `modelFailoverThreshold` failures in 15 minutes, the fallback is called first
- [x] The model is used again once the failures stop
- [x] The judge's models can be changed in AppConfig with no deploy
- [ ] **(Low)** Agent Lambdas are passed `fallbackModel`, the example agent retries once on it, and the handler contract says to use both

**Why:** Throttling or an outage of one model shouldn't take every use case down ([ADR-010]).

### FR-23 Prompt management

**Priority:** Medium · **Status:** Done · **Area:** runtimes

**Description:** Must let a use case use a versioned, managed prompt, and let a new version be tested before it goes live.

**Acceptance criteria:**

- [x] A use case can use a Bedrock Prompt Management prompt version
- [x] It falls back to its inline prompt
- [x] A new version can be tested through a staging use case (`/test-prompt`)

**Why:** Prompts change more often than code; versions give review, rollback and a test step without a deploy.

### FR-24 Intelligent prompt routing

**Priority:** Low · **Status:** Done · **Area:** runtimes

**Description:** Must let a deployment define up to three prompt routers in its configuration, and let administrators choose one as the model of a `simple-rag` use case, for the models AWS supports.

**Acceptance criteria:**

- [x] Up to three named routers in the configuration (`promptRouters`), each created from two models of the same provider or given by ARN; none is used unless a use case chooses it ([guide](guides/intelligent-prompt-routing.md))
- [x] Use cases save the router's name, not its ARN; a router ARN as a model is refused
- [x] Each router, and the models behind it, is an allowed model automatically (a router given by ARN: its models are listed by the deployer, as they aren't known at synth)
- [x] The registry and admin console offer a router only as the model of a `simple-rag` use case: never as a fallback model, a judge model or the deployment's model
- [x] An optional fallback model per router, used by its use cases that don't set their own
- [x] Taking a router, or either of its models, off the allowed models in AppConfig switches the router off
- [x] A use case whose router is removed or switched off keeps answering, with its fallback model or the deployment's, and an alarm, the daily model check's email and the admin console say so
- [x] Retirement of a router's model alerts early (270 days before end of life) and names the use cases on that router, which fall back to their fallback model at end of life
- [x] A metric shows which of a router's models answered
- [x] When a router is configured, the example use cases include a `simple-rag` use case that uses it
- [x] The documentation says which check catches an invalid router: synth, deploy, saving a use case or the daily model check

**Why:** Sending simple prompts to a cheaper model cuts cost without changing any use case, and a router defined in configuration is chosen deliberately, per use case, rather than pasted in as an ARN ([ADR-016]).

### FR-25 Nightly evaluation

**Priority:** High · **Status:** Partial · **Area:** quality

**Description:** Must score each use case every night against its own golden dataset, through its own retrieval, prompt and model, and alarm when the scores drop.

**Acceptance criteria:**

- [x] Each night, every active simple-rag use case with a dataset is asked its questions, with the settings and models a request would get
- [x] What it retrieves and answers is scored with RAGAS-style metrics; a score below its threshold or a failed run alarms
- [x] The nightly evaluation alarms when a score drops against the last run, and on the failed-question ratio
- [x] Context precision is scored only for rows with a ground_truth
- [x] Evaluation spends no token budget, uses no cache and opens no reviews
- [x] Administrators upload a dataset (checked line by line), see its last scores and start a run from the admin console or `/registry/{useCaseId}/golden-dataset`
- [x] The dashboard counts the use cases without a dataset
- [x] `evaluationMode` offers only evaluations that test the use case itself
- [ ] Agent and pipeline use cases are evaluated: their runtimes return the passages they used
- [ ] **(Low)** The nightly runs are spread out so they don't compete with live traffic for Lambda concurrency (with FR-88)
- [ ] **(Low)** Each dataset upload has its own holding key, and uploads never checked expire
- [ ] *(Optional)* Use cases without a dataset are scored on faithfulness and relevancy from a sample of their real questions
- [ ] *(Optional)* A dataset can pair questions that differ only in a personal detail, such as a name, and the run reports the pairs whose answers score differently

**Why:** Answer quality drifts as documents, prompts and models change, and nobody notices until users complain ([ADR-005]). The RAGAS library is offered only for a concrete need, such as a deployer that must report standard RAGAS scores.

### FR-26 Idempotent queries

**Priority:** Medium · **Status:** Done · **Area:** runtimes

**Description:** Must return the first answer when the same user repeats a request, rather than answering it again.

**Acceptance criteria:**

- [x] The same user repeating an `X-Idempotency-Key` within 5 minutes gets the first response
- [x] Requests with the same key sent at the same time are processed once, including async requests, and the header works in upper or lower case

**Why:** A client retrying after a timeout shouldn't pay for the same answer twice, or audit it twice.

### FR-27 Audit log

**Priority:** Critical · **Status:** Done · **Area:** security

**Description:** Must keep a record of every request.

**Acceptance criteria:**

- [x] Each record holds the user, use case, question, answer, sources, tokens, judge score, and guardrail and cache outcome
- [x] Records expire after 90 days

**Why:** An organisation must be able to show what the system said, to whom, and on what basis. Longer retention is FR-64; tamper-proof records are FR-57.

### FR-28 PII scrubbing in the audit log

**Priority:** High · **Status:** Done · **Area:** security

**Description:** Must remove personal details from questions and answers before they're written to the audit log, when switched on.

**Acceptance criteria:**

- [x] With `enablePiiScrubbing`, PII is removed before the audit write
- [x] Text of any length is checked in full. If that fails, the raw text is never stored

**Why:** The audit log is kept for 90 days and read by operators; it shouldn't become a store of personal data.

### FR-29 Session erasure

**Priority:** High · **Status:** Partial · **Area:** security

**Description:** Must delete everything kept about a user's session when they ask.

**Acceptance criteria:**

- [x] `DELETE /sessions/{sessionId}` deletes the conversation turns and AgentCore Memory
- [x] Every log group the deployment makes, and every old version of a file in its buckets, has a retention period
- [ ] The session's audit records are deleted within GDPR's month (they last 90 days)
- [ ] Reviews of its answers are deleted (they're kept with no expiry)

**Why:** Users have a legal right to erasure (GDPR Article 17).

### FR-30 Auth modes

**Priority:** Critical · **Status:** Done · **Area:** security

**Description:** Must check who every caller is, with the sign-in method the deployment chose.

**Acceptance criteria:**

- [x] Cognito with MFA, any OIDC issuer, IAM SigV4 and API keys are supported
- [x] No route accepts anonymous calls

**Why:** An enterprise already has an identity provider, and services need to sign in without a person ([ADR-009]).

### FR-31 Network modes

**Priority:** Critical · **Status:** Partial · **Area:** infra

**Description:** Must deploy either as a public Regional API or privately inside the organisation's network, always behind a web firewall.

**Acceptance criteria:**

- [x] Regional, `private` and `private-alb-waf` modes deploy
- [x] AWS WAF is in front in every mode
- [ ] **(High)** Behind the `private-alb-waf` internal ALB, each user is identified: `caller_id()` reads and verifies the ALB's signed `x-amzn-oidc-data` header
- [ ] **(High)** `private-alb-waf` is tested end to end on a deployment

**Why:** Some organisations forbid internet-facing endpoints, and others need browser access without a VPN ([ADR-008]). Behind the ALB, every user counts as one caller today, sharing sessions and budgets.

### FR-32 Per-deployment naming

**Priority:** High · **Status:** Done · **Area:** infra

**Description:** Must start every resource and stack name with the deployment's chosen name.

**Acceptance criteria:**

- [x] Every resource and stack name starts with `appName`

**Why:** Names must follow the organisation's naming standard and never collide with other workloads in the account.

### FR-33 Example use cases

**Priority:** Medium · **Status:** Done · **Area:** frontends

**Description:** Must provide one working example use case for each runtime.

**Acceptance criteria:**

- [x] One example per runtime, through the API or the optional UseCases stack ([examples](examples/README.md))

**Why:** A new team learns the platform fastest from something that runs.

### FR-34 Example frontends

**Priority:** Low · **Status:** Done · **Area:** frontends

**Description:** Must provide example chat and reviewer apps that show how to call the API.

**Acceptance criteria:**

- [x] A chat UI and an admin console ([example frontends](guides/example-frontends.md))
- [x] They show sign-in, polling and WebSocket handling

**Why:** The platform is an API; the examples are references, not production UIs.

### FR-35 Claude Code skills

**Priority:** Low · **Status:** Partial · **Area:** development

**Description:** Must provide Claude Code skills for the common extension tasks.

**Acceptance criteria:**

- [x] Skills for tasks such as adding a use case, a Lambda or a runtime ([skills](guides/claude-code-skills.md))
- [x] A skill that adds or changes a config field, with its table in the configuration reference, its key in the example config and, when every deployer must set it, the README's setup step ([`/add-config-field`](guides/claude-code-skills.md))
- [x] A skill that works out which unit, system and load tests a change needs, with the commands to run them and what the system tests cost ([`/test-plan`](guides/claude-code-skills.md))
- [x] A skill that changes a default model or replaces a retired one, keeping the config, construct defaults, handler fallbacks, permissions and docs in step ([`/update-model`](guides/claude-code-skills.md))
- [x] The same skill adds, removes or replaces a model in `allowedModelIds` or behind a prompt router, checking a model before it's added and moving the use cases that name one before it's removed
- [ ] The deploy skill checks a first deploy's prerequisites before it starts, each failing with what to do: the Python version and virtual environment, Docker running, the config's required fields, the API Gateway CloudWatch Logs role and the Lambda concurrency quota

**Why:** They carry the conventions, so extensions follow the patterns without explaining the codebase each time.

### FR-36 Reviewer and admin roles

**Priority:** Critical · **Status:** Done · **Area:** security

**Description:** Must let only reviewers decide reviews and only administrators change use cases, whichever sign-in method is used.

**Acceptance criteria:**

- [x] Callers' groups are read the same way in every auth mode
- [x] `adminGroups` is checked on the registry and `reviewerGroups` on the review API
- [x] Non-administrators see only a use case's public fields
- [x] An optional `userGroups` limits who may use the platform at all (session erasure excepted)
- [x] Registry changes record `createdBy` and `updatedBy`
- [x] No one, administrators included, decides a review of their own question

**Why:** Without roles any signed-in user could approve their own escalated answer, which then feeds the knowledge base, or rewrite a system prompt ([ADR-023]).

### FR-37 Model lifecycle alerts

**Priority:** High · **Status:** Done · **Area:** observability

**Description:** Must warn operators well before a model the platform uses is retired.

**Acceptance criteria:**

- [x] A daily check looks up every model in use (the model settings and each use case's model and fallback, through inference profiles and prompt routers) in Bedrock's lifecycle API
- [x] It emails the alert topic when a model turns Legacy, at set points before its end of life, daily in the last week, and daily for a model it can't find
- [x] An alarm fires the first day a problem appears
- [x] AWS Health events about Bedrock go to the alert topic
- [x] A prompt router is followed to both of its models and its default model, each through its inference profile, and is also reminded about 270 days before end of life, naming the use cases on it
- [x] The embedding model of each Knowledge Base the deployment searches is checked too: its own, created or existing (`bedrockKnowledgeBaseId`), and the judge's (`judgeKnowledgeBaseId`)

**Why:** A retired model makes every call fail: Claude 3 Haiku's end of life on 10 Sep 2026 broke the default judge, despite 6 months' notice that nobody saw.

### FR-38 Build the Strands container in CDK

**Priority:** High · **Status:** Done · **Area:** infra

**Description:** Must build the agent container and roll it out as part of the normal deploy.

**Acceptance criteria:**

- [x] `cdk deploy` builds the Strands image (ARM64) as a CDK asset
- [x] Images are tagged by content in the bootstrap repository, whose tags are immutable
- [x] A deploy with new agent code rolls it out

**Why:** A manual push between stacks was easy to get wrong, the mutable `latest` tag didn't roll out new code, and the old repository failed Security Hub ECR.2.

### FR-39 Erase AgentCore Memory with a session

**Priority:** High · **Status:** Done · **Area:** security

**Description:** Must delete a session's long-term memories along with its conversation.

**Acceptance criteria:**

- [x] `DELETE /sessions/{sessionId}` deletes the caller's AgentCore Memory events in the session and every memory extracted from them
- [x] Nobody else's memories are touched, even when one user's ID is the start of another's
- [x] Sending the request again deletes a memory that was still being extracted the first time

**Why:** Erasure is incomplete while the memories remain, and they have a 90-day expiry, longer than the month GDPR allows.

### FR-40 Conditional VPC endpoints and a public service network

**Priority:** High · **Status:** Done · **Area:** infra

**Description:** Must create only the network resources the deployment's settings use, and let a deployment run without a VPC when it needs no private network.

**Acceptance criteria:**

- [x] VPC interface endpoints are created only when used
- [x] `serviceNetwork: "public"`, the default, runs the Lambdas outside any VPC

**Why:** Each endpoint costs about $15/month idle, and Lambda network interfaces make a failed deploy or a deletion wait 10–40 minutes ([ADR-021]).

### FR-41 Managed-agent runtime

**Priority:** High · **Status:** Done · **Area:** runtimes

**Description:** Must run agents defined entirely by settings (model, instructions, documents and tools), with no code of their own.

**Acceptance criteria:**

- [x] One AgentCore Harness per deployment, with each use case's settings passed on every call
- [x] An adapter in agent-dispatcher runs the document search tool and returns the passages
- [x] Built-in tools are never allowed
- [x] Registry support
- [x] Console support, and an example
- [x] Gateway tools (`gateway:<target>`, or `["*"]` for every Gateway tool), which the harness calls itself
- [x] MCP servers through the Gateway, as its MCP server targets (checked on dev with the example MCP server); not named directly (`mcp:`), which FR-125 would add
- [x] Checked on dev in eu-west-2, public
- [x] Checked on dev in a VPC, with the harness in it too

**Why:** Many agents need no custom code, and teams moving off Bedrock Agents, now in maintenance mode, need a configuration-driven equivalent ([ADR-020]; designed in [ADR-024]).

### FR-42 CI pipeline

**Priority:** High · **Status:** Done · **Area:** development

**Description:** Must run the verification gate on every pull request.

**Acceptance criteria:**

- [x] CI runs the gate on GitHub's runners for every pull request, as the [maintainer guide](guides/maintaining.md#cicd-pipeline) describes
- [x] cdk-nag's AWS Solutions rules check every stack, across every auth mode, network mode and vector store backend, and each acknowledged finding says why

**Why:** The pre-push hook only protects machines that have it installed; outside contributions and prompt regression testing (FR-63) need a gate nobody can skip.

### FR-43 WebSocket API throttling

**Priority:** High · **Status:** Not started · **Area:** security

**Description:** Must limit how fast clients can open live connections and send messages.

**Acceptance criteria:**

- [ ] WebSocket rate and burst limits from new config fields, with conservative defaults

**Why:** The WebSocket API can't have AWS WAF, so a flood of connection attempts could use up the account-wide API Gateway limit it shares with the REST API.

### FR-44 Per-user request rate limiting

**Priority:** High · **Status:** Not started · **Area:** security

**Description:** Must limit how many requests each user can make per minute.

**Acceptance criteria:**

- [ ] A WAF rate-based rule keyed on the token's `sub` claim
- [ ] *(Optional)* A caller whose questions the guardrail keeps blocking as prompt attacks is slowed down for a while

**Why:** Daily budgets don't stop a burst that uses up the model quota for everyone else; customers are many, unknown and can't be told to stop ([ADR-022]).

### FR-45 External credentials pattern

**Priority:** Medium · **Status:** Not started · **Area:** security

**Description:** Must give use cases one standard, secure way to use credentials for systems outside AWS.

**Acceptance criteria:**

- [ ] `get_secret(name)` in `utils.py`, backed by Secrets Manager
- [ ] A documented convention for using it

**Why:** Without one, each integration invents its own, and secrets end up in environment variables or code.

### FR-46 Evaluation model comparison

**Priority:** Medium · **Status:** Not started · **Area:** quality

**Description:** Must score a candidate model against the golden dataset before it replaces the live one.

**Acceptance criteria:**

- [ ] An optional `evaluationModelId` is scored alongside the live model

**Why:** Switching models is untested until users see the answers; a staging use case with a copy of the dataset is the manual workaround.

### FR-47 Cost dashboard

**Priority:** Medium · **Status:** Not started · **Area:** observability

**Description:** Must show estimated spend in money, and alert at a set amount.

**Acceptance criteria:**

- [ ] A dashboard widget shows estimated spend
- [ ] An AWS Budgets alarm reads `costAlertThresholdUsd` (the field exists, but nothing reads it)

**Why:** Token counts don't tell a budget holder what the platform costs.

### FR-48 Per-use-case reviewers

**Priority:** High · **Status:** Not started · **Area:** security

**Description:** Must let each use case name its own reviewers, so only they see and decide its reviews, with no bypass for administrators.

**Acceptance criteria:**

- [ ] A `reviewerGroups` field on the use case, checked on `GET /hitl` and on `GET` and `PUT /hitl/{reviewId}`
- [ ] `GET /hitl` lists only the reviews the caller may see
- [ ] A use case without it falls back to the deployment's `reviewerGroups`
- [ ] Administrators outside the groups are refused
- [ ] Review emails are routed per use case (an SNS filter on `useCaseId`)

**Why:** HR, legal and finance answers need different experts, and reviews hold real users' questions; with mixed audiences, a patient's question would reach the HR reviewers ([ADR-022], [ADR-023]).

### FR-49 Hybrid search and reranking

**Priority:** High · **Status:** Partial · **Area:** knowledge

**Description:** Must find passages by exact terms as well as by meaning, and rank them before they reach the model.

**Acceptance criteria:**

- [x] Keyword (BM25) search alongside vector search, on the backends that offer it (OpenSearch Serverless)
- [x] Results reranked with Bedrock Rerank, on every backend
- [x] A use case can choose its own rerank model from those the deployment allows, or turn reranking off
- [ ] Each request's audit record says whether its passages were reranked, kept their search order because reranking failed, or weren't reranked

**Why:** Vector search alone misses exact names, codes and IDs, and the nearest vectors aren't always the most useful passages. S3 Vectors has no keyword search ([ADR-027]). A failed rerank still answers the question, so without the audit record nobody can tell which answers came from reranked passages.

### FR-50 Point-in-time recovery on the review queue

**Status:** Merged · **Area:** infra

**Description:** Merged into NFR-8. It was a gap in what NFR-8 already promised.

### FR-51 Per-use-case chunk settings

**Priority:** Low · **Status:** Not started · **Area:** knowledge

**Description:** Must let each use case set its own passage size and overlap.

**Acceptance criteria:**

- [ ] `chunkSize` and `chunkOverlap` on the use case, validated by the registry and used by ingestion

**Why:** Short FAQs and long contracts split best at different sizes.

### FR-52 Several guardrails

**Priority:** Medium · **Status:** Partial · **Area:** security

**Description:** Must let different use cases use different content safety rules.

**Acceptance criteria:**

- [x] A use case can name its own guardrail, which every runtime applies in place of the deployment's
- [ ] The deployment's config can define more than one guardrail, so a deployer doesn't have to build the others outside the platform

**Why:** Domains need different policies; external use cases need prompt-attack filtering, and a lighter guardrail for internal ones would cut one of the largest costs per question ([ADR-022]).

### FR-53 SAML identity providers

**Priority:** Low · **Status:** Not started · **Area:** security

**Description:** Must sign users in through identity providers that support only SAML.

**Acceptance criteria:**

- [ ] SAML federation through the Cognito app client

**Why:** Some enterprises' identity providers don't support OIDC.

### FR-54 Knowledge Base on OpenSearch Serverless

**Priority:** Low · **Status:** Not started · **Area:** knowledge

**Description:** Must be able to create a Knowledge Base on OpenSearch Serverless, not only use an existing one.

**Acceptance criteria:**

- [ ] A store setting, with the vector index, a network policy for Bedrock and a data access policy

**Why:** A deployment already on OpenSearch Serverless may want a single store. Low because S3 Vectors gives the same managed pipeline without the ~$350/month collection.

### FR-55 Reasoning-model support

**Status:** Merged · **Area:** runtimes

**Description:** Merged into NFR-9. It was a gap in what NFR-9 already promised.

### FR-56 Structured judge output

**Status:** Merged · **Area:** quality

**Description:** Merged into FR-15. It was a gap in what FR-15 already promised.

### FR-57 Data residency controls

**Priority:** Medium · **Status:** Partial · **Area:** security

**Description:** Must keep data and AI processing in the deployment's chosen jurisdiction, and make audit and knowledge records tamper-proof.

**Acceptance criteria:**

- [x] Inference stays in EU Regions ([ADR-017])
- [ ] The single-Region constraint is documented
- [ ] S3 Object Lock in compliance mode on the knowledge bucket and on the bucket FR-64 exports audit records to
- [ ] **(Low)** A rerank call never leaves the deployment's geography (US, Canada, the EU with the UK, Japan, Australia or the rest of Asia Pacific): synth stops when `rerankRegion` is in another geography
- [ ] **(Low)** Synth stops when a deployment asks for reranking its geography can't provide: no Region in it offers a rerank model, an allowed rerank model isn't offered in `rerankRegion`, or the deployment's own Region offers none and `rerankRegion` isn't set, in which case the message names a Region in its geography that does. A Region the platform doesn't know also stops synth

**Why:** EU and regulated deployments must show where data is processed and that records can't be altered. Reranking is the one call a deployment can send to a Region it names, because only a few Regions offer rerank models, so a mistaken `rerankRegion` could send questions and passages to another jurisdiction. A deployment that must keep data in one country, such as the UK only, sets no rerank model.

### FR-58 Customer-managed KMS keys

**Priority:** Medium · **Status:** Done · **Area:** security

**Description:** Must encrypt every store with a customer managed key when the deployment chooses one: a key the platform creates, or the organisation's own.

**Acceptance criteria:**

- [x] A `kmsEncryptionKey` setting: `aws-managed` (the default) keeps the keys AWS manages for each service, `create` has the platform create one customer managed key, and a key ARN uses an existing one
- [x] The chosen key encrypts every store, including the queues, log groups and Step Functions state, which can hold questions and answers
- [x] A key the platform creates rotates every year and is kept when its stack is deleted, like the data it encrypts; the teardown script schedules its deletion and prints how to cancel it
- [x] The teardown script never deletes a key passed in by ARN
- [x] Synth warns when a production deployment keeps `aws-managed`

**Why:** HIPAA, FedRAMP and some GDPR positions require the organisation to control the keys. A key the platform creates gives that control, with rotation, an audit trail of every use and the option to revoke access, without setting up a key in another account first. An organisation whose landing zone already provides keys passes its own, which stays with its security team.

### FR-59 Review outcomes for the asker

**Priority:** High · **Status:** Partial · **Area:** runtimes

**Description:** Must tell the person who asked a reviewed question the outcome, wherever they're waiting for it.

**Acceptance criteria:**

- [x] The outcome is shown in their conversation (FR-118)
- [ ] `GET /query/{requestId}` returns the decision
- [ ] The decision is pushed to the asker's WebSocket connection, if open
- [ ] The user is emailed directly
- [ ] A short ADR

**Why:** Clients that poll or listen, rather than read the conversation, never learn the outcome; staff can chase a reviewer, but an external user can't.

### FR-60 SLOs and SLIs

**Priority:** Medium · **Status:** Not started · **Area:** observability

**Description:** Must define service level targets, alarm on them, and explain what each alarm means.

**Acceptance criteria:**

- [ ] Service level objectives and indicators defined, separately for internal and external audiences
- [ ] An alarm on each, with what it means documented

**Why:** Thresholds set by instinct alert for nothing or miss real problems, and customer-facing use cases often have targets promised to customers ([ADR-022]).

### FR-61 Synthetic canary

**Priority:** Medium · **Status:** Not started · **Area:** observability

**Description:** Must test the full question path every few minutes, whether or not anyone is using it.

**Acceptance criteria:**

- [ ] A CloudWatch Synthetics canary on `POST /query` every 5 minutes, against a `canary` use case

**Why:** Alarms only see real traffic, so with none an outage goes unnoticed until the first user hits it.

### FR-62 Review notification channels

**Priority:** Medium · **Status:** Not started · **Area:** observability

**Description:** Must notify reviewers in the tools they work in.

**Acceptance criteria:**

- [ ] Notifications to Slack, Teams, or ServiceNow and Jira

**Why:** Email is easy to miss within a 24-hour window.

### FR-63 Prompt regression testing in CI

**Priority:** Medium · **Status:** Not started · **Area:** development

**Description:** Must block a prompt change that lowers golden-dataset scores beyond a set threshold.

**Acceptance criteria:**

- [ ] CI (FR-42) runs the `/test-prompt` check and fails below the threshold
- [ ] A use case can have a set of attack questions, such as jailbreaks and requests for its own instructions, and the check fails if any of them is answered instead of refused

**Why:** One prompt edit can quietly make every answer of a use case worse, or let through an attack it used to refuse.

### FR-64 Long-term audit retention

**Priority:** Medium · **Status:** Not started · **Area:** security

**Description:** Must keep audit records for as long as a regulated deployment requires.

**Acceptance criteria:**

- [ ] Audit records exported to S3 through DynamoDB Streams

**Why:** They expire after 90 days, shorter than many retention rules.

### FR-65 Lambda aliases and canary deploys

**Priority:** Low · **Status:** Not started · **Area:** infra

**Description:** Must send a new version of the runtime router a share of traffic first, and roll back automatically on errors.

**Acceptance criteria:**

- [ ] A `live` alias on the router, with API Gateway pointing at it
- [ ] CodeDeploy shifts traffic and rolls back on the router's alarms

**Why:** Every deploy switches all traffic at once, so a bad change reaches every user, and rolling back means deploying again.

### FR-66 Dead-letter queue for failed agent requests

**Priority:** Low · **Status:** Not started · **Area:** runtimes

**Description:** Must keep failed agent requests so they can be inspected and replayed.

**Acceptance criteria:**

- [ ] A dead-letter queue holds each failed request

**Why:** A failure is recorded and alarmed (FR-7), but the request itself is lost.

### FR-67 Agent tool-call observability

**Priority:** Low · **Status:** Not started · **Area:** observability

**Description:** Must show and record each agent run's tool calls, with their error rate and speed.

**Acceptance criteria:**

- [ ] Dashboard widgets for tool calls per execution, their error rate and latency
- [ ] **(Medium)** The runtimes log every tool call an agent makes, with the tool's name and only the argument values that can't hold personal details, so a use case's tools needn't log their own
- [ ] **(Medium)** Each request's tool calls are kept on its audit record

**Why:** When an agent is slow or wrong the cause is usually a tool, and traces alone are slow to read. An agent's answers don't show which tools it called, so without a log of the calls the cause of a wrong action can only be guessed.

### FR-68 More Strands agent examples

**Priority:** Low · **Status:** Not started · **Area:** runtimes

**Description:** Must provide more than one example agent.

**Acceptance criteria:**

- [ ] Example agent Lambdas besides `research-assistant`

**Why:** One example shows the shape; several show the common tool patterns.

### FR-69 Bedrock Data Automation pre-processing

**Priority:** Low · **Status:** Not started · **Area:** knowledge

**Description:** Must extract the content of tables, diagrams and scans before documents are indexed.

**Acceptance criteria:**

- [ ] An optional upstream Lambda using Bedrock Data Automation
- [ ] The Knowledge Base the platform creates can use Bedrock Data Automation as its parser, once Bedrock offers it outside preview in the deployment's Region

**Why:** Text extraction loses tables and images, so their content can't be retrieved. A Knowledge Base's default parser loses them too. Bedrock Data Automation can parse a Knowledge Base's documents, but only in US West (Oregon) and in preview, so until then a foundation model is the Knowledge Base's parser.

### FR-70 Claim-level provenance

**Priority:** Low · **Status:** Not started · **Area:** quality

**Description:** Must record which passages support each factual claim in an answer.

**Acceptance criteria:**

- [ ] The source passages of each claim are recorded with the answer

**Why:** A regulated use case may have to show the source of each statement, not just the answer's sources.

### FR-71 Strands token streaming

**Priority:** Low · **Status:** Not started · **Area:** runtimes

**Description:** Must stream an agent's answer as it's written.

**Acceptance criteria:**

- [ ] Strands answers streamed, once real usage settles which tokens a client wants

**Why:** Agents are the slowest runtime, so they'd gain most ([ADR-004], [ADR-013]).

### FR-72 Cross-Region disaster recovery

**Priority:** Low · **Status:** Partial · **Area:** infra

**Description:** Must keep answering when the deployment's Region is unavailable.

**Acceptance criteria:**

- [x] Model calls route across EU Regions ([ADR-017])
- [ ] DynamoDB global tables, S3 replication and a vector store in a second Region
- [ ] Route 53 failover

**Why:** A Regional outage stops every use case.

### FR-73 Agent Skills for Strands

**Priority:** Low · **Status:** Not started · **Area:** runtimes

**Description:** Must let an agent load procedures when it needs them, instead of carrying them in its prompt.

**Acceptance criteria:**

- [ ] The Strands `AgentSkills` plugin, skills shipped in the image, and a `skills` registry field

**Why:** Long procedures in a system prompt cost tokens on every call and crowd out context ([ADR-018], Proposed).

### FR-74 Bring your own agent framework

**Priority:** Low · **Status:** Not started · **Area:** runtimes

**Description:** Must run agents written in frameworks other than Strands.

**Acceptance criteria:**

- [ ] A `langgraph` runtime on AgentCore Runtime, with an ADR

**Why:** Teams with LangChain or LangGraph agents shouldn't have to rewrite them; meanwhile, call them from a Strands tool. Revisit after the first deploy, or when a deployer asks.

### FR-75 Private deployment with no internet egress

**Priority:** Medium · **Status:** Not started · **Area:** infra

**Description:** Must let a deployment run with no route to the internet.

**Acceptance criteria:**

- [ ] An option, off by default, that creates an endpoint for every service the settings use (AppConfig, SNS, Step Functions, S3 Vectors, AgentCore, the Knowledge Base APIs and Prompt Management, and ECR for the managed-agent harness, which pulls its image from a private repository at the start of each session)
- [ ] Endpoint availability checked for each service in the deployment Regions

**Why:** Some organisations forbid internet egress, and even a `private` deployment needs a NAT today. Pulls against FR-40: each interface endpoint costs about $15/month.

### FR-76 Load test against the scale envelope

**Priority:** High · **Status:** Not started · **Area:** infra

**Description:** Must show by test that the platform meets its speed and scale targets, and find what limits it first.

**Acceptance criteria:**

- [ ] A repeatable load test against a dev deployment with 200 use cases registered
- [ ] The results are recorded in the [design envelope](design-envelope.md), against NFR-6 and NFR-7
- [ ] The first limit reached is named

**Why:** The targets have never been measured. The likely first limits are Bedrock quotas, Lambda concurrency and the cache's scan (FR-78), and they should be found before real users find them.

### FR-77 Restore procedure

**Priority:** Low · **Status:** Done · **Area:** infra

**Description:** Must document and rehearse how to bring the service back after data loss or a bad change.

**Acceptance criteria:**

- [x] A runbook: DynamoDB tables from point-in-time recovery, S3 buckets from earlier versions, vector indexes by re-ingesting
- [x] Rehearsed on a deployment

**Why:** Point-in-time recovery restores into a new table, so getting back to service takes several steps, and an untried recovery can't be relied on.

### FR-78 Semantic cache beyond ~5,000 entries

**Priority:** Medium · **Status:** Partial · **Area:** runtimes

**Description:** Must keep cache lookups fast and cheap however many answers are cached.

**Acceptance criteria:**

- [x] The cache is searched by use case, not a full scan, and lookups that skip entries are counted
- [ ] Cache lookups go through a vector index (S3 Vectors or OpenSearch Serverless)

**Why:** Each lookup compares up to 5,000 of the use case's cached answers, so it slows down and costs more as they grow. Past that, some are skipped, which a busy use case can reach within a day ([ADR-002]).

### FR-79 Pluggable vector store extension point

**Priority:** Medium · **Status:** Not started · **Area:** knowledge

**Description:** Must let a deployer add a vector store by implementing one documented interface.

**Acceptance criteria:**

- [ ] A written contract for the `VectorStore` interface
- [ ] A wiring checklist, a guide and an `/add-vector-store` skill
- [ ] Conformance tests every backend must pass
- [ ] Registering a backend is one change

**Why:** Some organisations must use a particular store, and a Knowledge Base (FR-80) doesn't suit everyone ([ADR-007]). The platform still ships only S3 Vectors and OpenSearch Serverless.

### FR-80 Other vector stores through a Bedrock Knowledge Base

**Priority:** Low · **Status:** Not started · **Area:** knowledge

**Description:** Must support, test and document a Bedrock Knowledge Base on another vector store.

**Acceptance criteria:**

- [ ] One tested on Aurora PostgreSQL with pgvector
- [ ] Retrieval still filters each use case to its own documents
- [ ] The setup is documented

**Why:** It's the no-code route to pgvector, Pinecone, Redis Enterprise, MongoDB Atlas or Neptune Analytics, and should be a known, supported setup ([ADR-019]).

### FR-81 File input in questions

**Priority:** Medium · **Status:** Not started · **Area:** runtimes

**Description:** Must accept an image or a document with a question, check it before any model call, and pass it to runtimes that can use it.

**Acceptance criteria:**

- [ ] An image field on `POST /query`, with size limits and validation
- [ ] Passed through the router, pre-validation and the runtimes
- [ ] An ADR choosing Rekognition or Guardrails image filters for moderation
- [ ] Pre-validation's role granted the chosen moderation call, and its VPC endpoint created, only then
- [ ] A document (PDF, Word, text or CSV) can be sent the same way, with size and page limits, and its text gets the same pre-validation checks as the question
- [ ] A scanned document is read with Textract, as ingestion reads scans (FR-9)
- [ ] A question that comes with a file skips the semantic cache, and the file is never added to the use case's knowledge

**Why:** Many questions come with a screenshot, photo or form, or with a document to check or summarise, such as an invoice, an application or a contract. Current models such as Claude Sonnet 4.6 accept images and documents.

### FR-82 Multi-page scanned PDFs

**Status:** Merged · **Area:** knowledge

**Description:** Merged into FR-9. FR-9 already promised to index any PDF.

### FR-83 Use case access control

**Priority:** High · **Status:** Done · **Area:** security

**Description:** Must let administrators limit each use case to the users or groups allowed to use it, on every question, whichever sign-in method is used.

**Acceptance criteria:**

- [x] Every use case has a required `allowedGroups` (`["*"]` opens it to every signed-in caller)
- [x] The router checks it before pre-validation and the cache, and on every step of a pipeline
- [x] The registry lists only the use cases a caller may ask
- [x] Administrators get no bypass

**Why:** Otherwise anyone with an account can ask the HR, legal or finance assistant and get answers from documents meant for others ([ADR-023]).

### FR-84 End-user feedback

**Priority:** Medium · **Status:** Not started · **Area:** quality

**Description:** Must let a user rate an answer, and report the ratings per use case.

**Acceptance criteria:**

- [ ] A feedback endpoint (for example `POST /query/{requestId}/feedback`): helpful or not, with an optional comment
- [ ] The rating is stored with the request's audit record
- [ ] A metric and a dashboard widget per use case

**Why:** The judge can't spot an answer that's grounded but unhelpful; ratings are the cheapest signal, and low-rated answers are candidates for review and the golden dataset.

### FR-85 Upgrading a deployment

**Priority:** Medium · **Status:** Not started · **Area:** infra

**Description:** Must give every release a documented way to upgrade from the previous one.

**Acceptance criteria:**

- [ ] Each release has deployer notes: what changed, config changes, steps before or after deploying, and any data affected
- [ ] Breaking changes are flagged with the conventional-commit `!`
- [ ] Each upgrade is tested on dev before release

**Why:** Some changes replace named resources and lose their data, and the CHANGELOG lists commits, not steps.

### FR-86 Users' access to their own data

**Priority:** Medium · **Status:** Not started · **Area:** security

**Description:** Must let a user get a copy of the data held about them.

**Acceptance criteria:**

- [ ] An endpoint or operator script collecting their conversation turns, audit records, reviews and AgentCore Memory

**Why:** GDPR Article 15 gives users a right of access, to be answered within a month.

### FR-87 Cost per use case

**Priority:** Medium · **Status:** Not started · **Area:** observability

**Description:** Must report each use case's estimated cost per day and per month.

**Acceptance criteria:**

- [ ] A dashboard or scheduled export built from the audit records' token counts
- [ ] Configurable model prices
- [ ] Each use case calls models through its own Bedrock application inference profile, tagged for cost allocation

**Why:** A shared platform is usually paid for by the teams that use it. FR-47 is the alarm on total spend.

### FR-88 Capacity settings and service quotas

**Priority:** High · **Status:** Partial · **Area:** infra

**Description:** Must make every capacity limit the platform sets configurable, and document the AWS quotas a deployment needs for its expected load.

**Acceptance criteria:**

- [ ] Config fields for the REST stage throttle, the API-key usage plan and the WAF per-IP limit, with documented defaults
- [ ] A trusted backend can be exempted or limited separately
- [ ] The quotas a deployment needs, with the load arithmetic, are in the [design envelope](design-envelope.md)'s prerequisites
- [x] Document ingestion has a concurrency limit, which is a setting
- [x] The runtime router's reserved concurrency is a setting, off by default

**Why:** The API limits are hardcoded: a backend calling from one IP is blocked at about 3 requests a second, and Lambda and Bedrock quotas run out before the API does, as unexplained throttling. Quota increases are self-serve.

### FR-89 Per-use-case request limits

**Priority:** Medium · **Status:** Not started · **Area:** runtimes

**Description:** Must limit each use case's requests per minute, separately from each user's.

**Acceptance criteria:**

- [ ] A per-minute counter per use case, checked by the router with the budgets
- [ ] Set on the use case
- [ ] *(Optional)* A share of model throughput per use case

**Why:** A busy or misbehaving use case slows every other, and daily budgets don't stop a burst.

### FR-90 Use case audience and data class

**Priority:** High · **Status:** Not started · **Area:** security

**Description:** Must let each use case say who it's for and how sensitive its data is, refuse settings that contradict them, and enforce the controls they need.

**Acceptance criteria:**

- [ ] Registry fields for audience (`internal`, `external`) and data class (`general`, `personal`, `special-category`), defaulting to `internal` and `general`
- [ ] A registration whose settings contradict them is refused
- [ ] [ADR-022]'s control table is enforced on every query

**Why:** Staff and customer use cases sit side by side, and left to memory, mistakes like a shared cache on personal answers are easy to make and hard to notice ([ADR-022]). Builds on FR-83, FR-91 and FR-92.

### FR-91 Several identity providers in one deployment

**Priority:** High · **Status:** Not started · **Area:** security

**Description:** Must let a deployment trust more than one identity provider, and let each use case name the ones it accepts.

**Acceptance criteria:**

- [ ] A list of trusted token issuers, each with its audience and JWKS, checked by the authorizer
- [ ] An accepted-issuers field on each use case, checked by the router
- [ ] Administrator and reviewer groups count only from the issuers named for them

**Why:** Staff and customers sign in through different providers, and a customer's token must never reach an internal use case ([ADR-023]). Design it with FR-111.

### FR-92 Per-user semantic cache

**Priority:** High · **Status:** Not started · **Area:** security

**Description:** Must let a use case keep cached answers per user, and refuse a shared cache where answers are personal.

**Acceptance criteria:**

- [ ] A cache scope setting: `shared`, `user` or off
- [ ] Scoped to the user, the user's `sub` is in the key and the lookup filter
- [ ] A shared cache is refused on `personal` and `special-category` use cases

**Why:** A personal answer ("when is my next appointment?") can be served to another user who asks the same thing. Answers shaped by an agent's long-term memories are already kept out.

### FR-93 Agent tools acting as the signed-in user

**Priority:** High · **Status:** Partial · **Area:** security

**Description:** Must give an agent's tools a way to act as the signed-in user, so they reach only that user's own records.

**Acceptance criteria:**

- [x] The platform signs a short-lived caller assertion for each agent run, with a KMS key, and sends it to Gateway tools in the `baggage` header ([ADR-025])
- [x] It reaches tools from both `strands` and `managed-agent` agents
- [x] `verified_caller()` in `utils.py` checks it for a Lambda tool
- [x] An answer that used any tool other than document search isn't stored in the semantic cache
- [x] An example tool
- [x] System tests: one user can't reach another's data, even by claiming to be them in the question, and a missing or forged assertion is refused (unit tests cover an expired one)
- [x] Only agent-dispatcher's and the pipeline executor's roles can sign a caller assertion: the key's policy denies everyone else
- [ ] **(Medium)** Each Gateway target gets an assertion with its own audience, so a tool can't pass on one meant for another

**Why:** Personal use cases need the user's own records, and a tool running with the agent's credentials can see everyone's. The model can't be trusted to say who the user is, since anything in the conversation can steer it. Related to FR-45.

### FR-94 Hardening for public clients

**Priority:** Medium · **Status:** Not started · **Area:** security

**Description:** Must let a deployment accept browser calls only from its own websites, and optionally block automated traffic.

**Acceptance criteria:**

- [ ] An allowed-origins config field, defaulting to today's behaviour
- [ ] An optional AWS WAF Bot Control rule group
- [ ] Mobile sign-in with authorization code and PKCE documented

**Why:** CORS allows any origin, which suits internal tools but not a customer-facing service, and external use cases attract bots and scraping.

### FR-95 Special-category data baseline

**Priority:** Medium · **Status:** Not started · **Area:** security

**Description:** Must define, check and document what a deployment needs before it takes highly sensitive data, such as health records.

**Acceptance criteria:**

- [ ] Review emails carry no content, only a link to the review
- [ ] The registry refuses a `special-category` use case without customer-managed keys (FR-58) and audit PII scrubbing ([ADR-022])
- [ ] A guide covering HIPAA-eligible services, the AWS BAA, retention (FR-64) and clinical safety (DCB0129, DCB0160)

**Why:** Health data reaches conversations, the audit log, the cache, reviews and review emails, and UK GDPR Article 9, HIPAA and the NHS DSP Toolkit expect it protected throughout. The compliance posture stays the deployer's.

### FR-96 API compatibility for long-lived clients

**Priority:** Medium · **Status:** Not started · **Area:** runtimes

**Description:** Must promise that the API won't change incompatibly within a version, with notice before an old version is removed.

**Acceptance criteria:**

- [ ] A compatibility and deprecation policy in the [API reference](api-reference.md)
- [ ] An OpenAPI spec (`docs/openapi.yaml`) with schemas for every request and response
- [ ] Tests that every route in the stacks is in the spec, and that handler responses match its schemas
- [ ] *(Optional)* API Gateway request validators built from the schemas

**Why:** Mobile apps stay installed for years and can't be forced to update, so a breaking change breaks every old copy. Related to FR-85.

### FR-97 Delegated use case administration

**Priority:** Medium · **Status:** Not started · **Area:** security

**Description:** Must let a platform administrator hand a set of use cases to a team's own administrators.

**Acceptance criteria:**

- [ ] An owning group on each use case
- [ ] Checked on every registry change and on the use case's document folder

**Why:** With hundreds of use cases across staff and customer services, each team has to run its own. Builds on FR-36 and FR-83.

### FR-98 AI disclosure

**Priority:** Medium · **Status:** Not started · **Area:** frontends

**Description:** Must let each use case tell its users they're talking to an AI, and mark each answer as AI-generated or reviewed by a person.

**Acceptance criteria:**

- [ ] A disclosure text on the use case
- [ ] Each API response says whether its answer is AI-generated or reviewed
- [ ] Both are shown in the example chat UI

**Why:** The EU AI Act (Article 50) requires that people are told when they're interacting with an AI system; meeting it is the deployer's duty, but the client needs the platform to say what each answer is.

### FR-99 Erasing all of a user's data

**Priority:** High · **Status:** Not started · **Area:** security

**Description:** Must delete everything kept about one user, across every use case, when they ask or close their account.

**Acceptance criteria:**

- [ ] An operator endpoint or script keyed on the user's `sub`, reporting what it deleted
- [ ] It deletes every session's turns and AgentCore Memory, their reviews, their async results and their per-user cache entries (FR-92)
- [ ] Audit records are anonymised or kept under a documented retention rule
- [ ] Decided: whether deleting a use case also removes its users' reviews, audit records, async results, pipeline turns and memories still being extracted
- [ ] Tools that keep personal data of their own (FR-93) can be told to delete a user's: the erasure calls each registered tool's erase action with the user's `sub`, and reports which confirmed
- [ ] Question text is kept out of Step Functions execution history (kept by AWS for 90 days, and can't be deleted), such as by passing a reference to it instead
- [ ] Documented: deleted data stays in point-in-time recovery backups for up to 35 days

**Why:** GDPR Article 17 covers all of a user's data, not one conversation at a time, and closing a customer's account is a routine request. Agent tools can keep personal data the platform doesn't know about, which no platform deletion reaches today ([data a use case's tools hold](runbooks/managing-users.md#data-a-use-cases-tools-hold)). Related to FR-39 and FR-86.

### FR-100 Caller identity behind the internal ALB

**Status:** Merged · **Area:** infra

**Description:** Merged into FR-31. It was a gap in the network mode FR-31 already promised.

### FR-101 Every Lambda and the AgentCore Runtime in the VPC

**Priority:** High · **Status:** Done · **Area:** infra

**Description:** Must, when the deployment uses a VPC, run every Lambda and the agent runtime inside it, except the sign-in checks.

**Acceptance criteria:**

- [x] With `serviceNetwork: "vpc"`, every Lambda and the AgentCore Runtime run in the private subnets
- [x] The authorizers stay outside the VPC

**Why:** VPC mode is chosen to keep service traffic off public endpoints, and some Lambdas couldn't reach OpenSearch Serverless from outside it. The authorizers handle only tokens and fetch signing keys from the internet ([ADR-009], [ADR-021]).

### FR-102 Keeping the AgentCore Runtime out of the VPC

**Priority:** Medium · **Status:** Done · **Area:** infra

**Description:** Must let a VPC deployment run its agent runtime on the public network while the Lambdas stay in the VPC.

**Acceptance criteria:**

- [x] `agentcoreInVpc: false` (default `true`) puts the AgentCore Runtime on the public network

**Why:** AgentCore accepts only some Availability Zones, can hold the security group for up to 8 hours after a teardown, and an agent whose tools are on the internet gains little from the VPC ([ADR-021]).

### FR-103 Each use case choosing its agent's network

**Priority:** Low · **Status:** Not started · **Area:** infra

**Description:** Must let each use case choose whether its agent runs inside the private network or on the public one.

**Acceptance criteria:**

- [ ] A second AgentCore Runtime, from the same image, on the other network
- [ ] A registry field choosing between them, used by the agent dispatcher

**Why:** One shared Runtime gives every use case the same network. Build it only when a deployment needs both.

### FR-104 Private and custom models

**Priority:** Low · **Status:** Not started · **Area:** runtimes

**Description:** Must let a deployment answer, and judge answers, with a model of its own.

**Acceptance criteria:**

- [ ] A Bedrock-hosted model (Custom Model Import or Marketplace) accepted as `bedrockModelId` or `judgeModelId`, with IAM and a check that it supports Converse, tool use and streaming
- [ ] Later: a model on the deployment's own endpoint (SageMaker, vLLM), through a model provider interface with an ADR, guarded with ApplyGuardrail
- [ ] Last: a model outside AWS

**Why:** Some organisations can't send data to a third-party model, or need one they fine-tuned. Training a model stays out of scope.

### FR-105 System tests against a deployed environment

**Priority:** Medium · **Status:** Partial · **Area:** quality

**Description:** Must check a deployed environment end to end, with tests anyone can run.

**Acceptance criteria:**

- [x] System tests cover sign-in, every runtime, ingestion including a scanned PDF, a Knowledge Base use case, guardrails, human review, the WebSocket API, conversation ownership, session erasure, the model lifecycle check, the network shape and the examples ([testing guide](guides/testing.md))
- [ ] A document that fails to ingest
- [ ] Throttling forced on purpose, once the Lambda quota allows
- [ ] `oidc` mode signed in through a real identity provider, such as Entra ID

**Why:** Unit tests mock AWS, and permissions, networking, quotas and model behaviour only show in a real deployment. Load testing is FR-76.

### FR-106 Budgets for each customer

**Priority:** High · **Status:** Not started · **Area:** runtimes

**Description:** Must give each customer organisation its own daily budget, keep per-person budgets working behind a customer's backend, and warn before a budget runs out.

**Acceptance criteria:**

- [ ] A customer ID for each caller (a token claim, or a registry record for keys and roles) with its own daily counter
- [ ] Budgets per tier in the circuit-breaker flags, changeable without a deploy
- [ ] An end-user ID header, trusted only from named backends, used by `caller_id()`
- [ ] A metric and alarm when a budget passes a set share

**Why:** One busy customer can use up a use case's or the whole platform's budget, and behind one backend all of a customer's users share one budget ([ADR-022]).

### FR-107 Cache freshness per use case

**Priority:** Medium · **Status:** Not started · **Area:** runtimes

**Description:** Must let each use case set how long its cached answers last, and clear them when its knowledge changes.

**Acceptance criteria:**

- [ ] A registry field overriding `semanticCacheTtlSeconds`, refused above a maximum (for example 30 days)
- [ ] Ingestion and the feedback loop clear the use case's cached answers when they finish, once per batch
- [ ] *(Optional)* An admin call to clear a use case's cache

**Why:** A policy answer can last a week, one built on daily figures an hour; and today a changed document's old answer is served until it expires. Answers that never expire aren't offered (FR-78). Related to FR-92.

### FR-108 Alert routing

**Priority:** Low · **Status:** Not started · **Area:** observability

**Description:** Must let a deployment send its operator alerts to more than one place.

**Acceptance criteria:**

- [ ] Several email addresses
- [ ] Chat or ticketing tools, such as Slack
- [ ] *(Optional)* Different recipients for different kinds of alert

**Why:** Every alert goes to the one address in `alarmEmailAddress`.

### FR-109 Corrections to a pipeline's answers

**Status:** Merged · **Area:** quality

**Description:** Merged into FR-17. FR-17 already promised that an approved correction improves the next answer.

### FR-110 Removing access at once

**Priority:** High · **Status:** Not started · **Area:** security

**Description:** Must let an administrator cut off a caller's access immediately, whichever sign-in method is used.

**Acceptance criteria:**

- [ ] A revocation table keyed on caller ID, checked first by every handler, with a short cache
- [ ] Access removed until the caller signs in again, or until an administrator lifts it
- [ ] Administrator routes to manage it
- [ ] The OIDC authorizer passes on the token's issue time

**Why:** After a group change, or disabling someone in the identity provider, tokens they hold keep working until they expire, up to an hour with Cognito ([ADR-023]).

### FR-111 Callers through a trusted backend or channel

**Priority:** High · **Status:** Not started · **Area:** security

**Description:** Must identify the end user when a request comes through an organisation's backend, a chat connector or a phone system.

**Acceptance criteria:**

- [ ] Backends and channels are listed in configuration as identity sources, by IAM principal or machine client
- [ ] A listed source can state the end user's ID, how they were checked and their groups
- [ ] `caller_id()` and `caller_groups()` accept that only from a listed source
- [ ] An ADR, written with FR-91

**Why:** These call with their own identity, so every end user counts as one caller: one budget and rate limit, shared history, and no per-user access control ([ADR-023]).

### FR-112 Minimum assurance per use case

**Priority:** High · **Status:** Not started · **Area:** security

**Description:** Must let a use case require a minimum confidence in who the caller is, and refuse anyone identified more weakly.

**Acceptance criteria:**

- [ ] An assurance level on each identity source (FR-91, FR-111)
- [ ] A minimum on each use case, checked by the router
- [ ] [ADR-022]'s data classes set the floor for personal and special-category use cases

**Why:** A bare phone number can be reassigned, taken over or faked, so it mustn't be enough for answers about a person's own records.

### FR-113 Callback delivery of async answers

**Priority:** Medium · **Status:** Not started · **Area:** runtimes

**Description:** Must post an agent's answer to the client's own address when it's ready.

**Acceptance criteria:**

- [ ] A callback URL accepted with a question to an agent or pipeline
- [ ] Allowed destinations set in configuration
- [ ] Each call signed so the receiver can check it came from the platform

**Why:** Chat connectors and phone systems are servers, not browsers, and WebSocket push or polling suits them poorly.

### FR-114 More than one sign-in method per deployment

**Priority:** Medium · **Status:** Not started · **Area:** security

**Description:** Must let one deployment accept callers from more than one sign-in method.

**Acceptance criteria:**

- [ ] The Lambda authorizer trusts a list of OIDC issuers, each with its own audience and groups claim, or a second REST API with another auth mode fronts the same Lambdas
- [ ] `caller_id()` keeps callers from different issuers apart

**Why:** Staff and customers often sign in through different providers, and a second deployment shares no registry, knowledge, budgets or review queue. Builds on FR-36 and FR-91.

### FR-115 Tools per use case

**Priority:** High · **Status:** Done · **Area:** security

**Description:** Must let each agent use case use only the tools it names.

**Acceptance criteria:**

- [x] `allowedTools` on the use case, required for an agent in the shared container; `["*"]` for every tool
- [x] Tool names are checked against the deployment
- [x] Agents registered before it keep every tool until an administrator sets it

**Why:** Otherwise a tool added for one use case, such as one that reads HR records, is open to the users of every other, bypassing use case access control (FR-83) ([ADR-023]).

### FR-116 Bring your own agent container

**Priority:** Medium · **Status:** Not started · **Area:** runtimes

**Description:** Must let a use case use its own agent container in place of the shared one.

**Acceptance criteria:**

- [ ] An optional registry field holding the AgentCore Runtime's ARN, used by the router, dispatcher and pipeline steps
- [ ] The platform's roles may invoke only runtimes named with the deployment's `appName`, and the registry refuses others
- [ ] A request and response contract, with an example

**Why:** An agent that needs its own code, libraries, role or framework can only run as a Lambda today. It's the natural home for agents in other frameworks (FR-74).

### FR-117 Conversations owned and listed per caller

**Priority:** High · **Status:** Done · **Area:** security

**Description:** Must make each conversation its own session, owned by whoever started it, and let callers list, reopen and delete their conversations.

**Acceptance criteria:**

- [x] A question without a `sessionId` starts a new session
- [x] Each session records its owner and use case, checked on every question
- [x] `GET /sessions` lists the caller's conversations, most recent first, and `GET /sessions/{sessionId}` returns one
- [x] Someone else's session is `404` on every route
- [x] A session can't move to another use case
- [x] The example chat app lists, reopens and deletes conversations

**Why:** "New conversation" didn't start a fresh one, the router accepted any session ID without checking whose it was, and nothing let a user find a past conversation.

### FR-118 Review decisions in the asker's conversation

**Priority:** High · **Status:** Done · **Area:** quality

**Description:** Must show a reviewer's decision to the person who asked, in their conversation.

**Acceptance criteria:**

- [x] An answer sent for review is kept in the conversation as what the user was told, marked `PENDING`
- [x] The decision replaces it with the approved answer, or says it couldn't be confirmed, with the reviewer's notes
- [x] Clients read it with `GET /sessions/{sessionId}`; the example chat app checks every 30 seconds while an answer waits

**Why:** The decision only reached users by email, if subscribed, and follow-up questions built on the unchecked draft. It isn't pushed by WebSocket, because a review can outlast any connection.

### FR-119 Cache hits for follow-up questions

**Priority:** Low · **Status:** Not started · **Area:** runtimes

**Description:** Must let a follow-up question be answered from the cache when it means the same as a question already cached.

**Acceptance criteria:**

- [ ] A follow-up is rewritten into a standalone question by a small model with the conversation history, then looked up and stored
- [ ] An option per use case

**Why:** Follow-ups never hit the cache today, because their meaning depends on earlier turns. Builds on FR-13.

### FR-120 Deleting a use case and its data

**Priority:** Medium · **Status:** Done · **Area:** security

**Description:** Must let an administrator permanently delete a deregistered use case and the data kept for it.

**Acceptance criteria:**

- [x] Deletes its documents, its index (or its own chunks in a shared one), reviewed answers and correction files, golden dataset and evaluation files, cached answers, ingestion records, and conversations with their AgentCore Memory
- [x] Keeps review decisions, and audit records and evaluation scores until they expire
- [x] Refused while one of its reviews is waiting for a reviewer
- [x] A permanent record of who deleted it and when; its ID can be registered again, starting empty
- [x] Runs in the background with progress (`POST` and `GET /registry/{useCaseId}/deletion`); the console asks for the ID to be typed to confirm
- [x] Names the other use cases on a shared index, which lose its documents, before and after the deletion
- [x] Two use cases on one index deleted at the same time don't each keep the index for the other

**Why:** Deregistering never removes data: it costs money, keeps personal data with no purpose (GDPR storage limitation), and a use case registered with the same ID silently inherits the old documents.

### FR-121 Allowed models

**Priority:** High · **Status:** Done · **Area:** security

**Description:** Must let a deployment list the models its use cases may use, and let an operator redirect one model to another without a deploy.

**Acceptance criteria:**

- [x] `allowedModelIds` in the configuration, seeded into AppConfig; unset allows any model
- [x] The deployment's own models are always allowed, and synth fails if one is missing
- [x] The registry refuses a model or fallback that isn't allowed with `400`; the admin console offers only allowed models
- [x] A use case whose model is taken off the list answers with the default models, with a warning, the `UseCaseModelNotAllowed` metric and an email from the daily model check
- [x] `modelOverrides` in AppConfig replaces a model for every request, and no deploy undoes it: it's in a profile of its own, with the kill switch, that the stack deploys only once
- [x] IAM limits every platform role and every `StrandsUseCase` agent Lambda to the allowed models and the embedding model
- [x] AppConfig can only narrow the deployed list

**Why:** Costs, data-handling approval and quality checks are known only for the models the deployment chose. A service control policy that denies a model still wins, and the platform can't see it.

### FR-122 Malware scanning of uploaded documents

**Priority:** Medium · **Status:** Not started · **Area:** security

**Description:** Must optionally scan uploaded documents for malware before they're indexed.

**Acceptance criteria:**

- [ ] A config field (default off) turns on GuardDuty Malware Protection for S3 on `documents/`
- [ ] Ingestion skips an infected file and marks it `FAILED` with the reason
- [ ] An alarm on each detection, and the console shows it

**Why:** Ingestion parses every file, and people open them from the bucket, so an infected file spreads from there. Text written to steer the model is a different risk ([security](security.md)).

### FR-123 A Landing Zone's shared VPC endpoints

**Priority:** Medium · **Status:** Not started · **Area:** infra

**Description:** Must deploy into a VPC that reaches AWS services through interface endpoints a Landing Zone shares from a central VPC.

**Acceptance criteria:**

- [ ] An option to use the shared endpoints instead of creating the platform's own
- [ ] The access the Lambdas and the AgentCore Runtime need through them is documented

**Why:** Many Landing Zones keep interface endpoints in one VPC and share their DNS with the others over a transit gateway. The platform's own endpoints, with private DNS on, conflict with that DNS, so the Foundation deploy fails. Shared endpoints would also cost the deployment nothing, against about $15/month for each of its own (FR-40, FR-75).

### FR-124 Private API callers from other networks

**Priority:** Medium · **Status:** Not started · **Area:** infra

**Description:** Must let clients in other VPCs or on-premises networks call a private API.

**Acceptance criteria:**

- [ ] A setting listing the address ranges, besides the VPC's own, that may reach the execute-api endpoint and the internal ALB
- [ ] How those clients resolve the private API's name is documented

**Why:** In `private` and `private-alb-waf` both accept HTTPS only from the VPC's own range, so staff coming in over a transit gateway, VPN or Direct Connect are refused, though that's how most staff reach a private API.

### FR-125 MCP servers named directly by managed agents

**Priority:** Low · **Status:** Not started · **Area:** runtimes

**Description:** Must let a managed agent use a server in `mcpServers` by its name (`mcp:<server>`), as an agent in the shared container can, without a Gateway.

**Acceptance criteria:**

- [ ] A spike on dev: the harness's remote MCP tool with the server's headers, how its tools are named, and whether the key appears in the harness's traces
- [ ] agent-dispatcher passes each named server, with its headers read from Secrets Manager, on every request
- [ ] The registry and the admin console accept `mcp:` for a managed agent
- [ ] A system test with the example MCP server

**Why:** Managed agents already use MCP servers through the AgentCore Gateway, which holds the server's key and offers OAuth and signed requests too ([ADR-024]). Naming a server directly would save setting up a Gateway, at the cost of the key passing through every request; build it when a deployment needs managed agents with MCP servers but no Gateway.

### FR-126 Sensitive input outside the conversation

**Priority:** Medium · **Status:** Not started · **Area:** security

**Description:** Must let an agent ask the user for sensitive details, such as passport, card or bank details, through a form that sends them straight to the tool that needs them, never through the conversation.

**Acceptance criteria:**

- [ ] A tool can ask for named fields, and the agent's answer tells the client to show a form for them instead of a text box
- [ ] The client sends the form to a separate authenticated route, which passes the values to that tool for the signed-in caller (with the caller assertion, FR-93) and keeps them nowhere in the platform
- [ ] The conversation, audit record, AgentCore Memory, logs, Step Functions history and reviews record only that the details were given, such as "passport details added for Anna Smith", never the values
- [ ] Pre-validation and guardrails still refuse such values typed into the conversation
- [ ] The example chat app shows the form
- [ ] An ADR for the design

**Why:** Anything typed into a conversation is stored as typed in several places, each needing protection and erasure, and pre-validation refuses passport, card and social security numbers, so today a use case can't take them at all. Real services collect identity and payment details through forms that go straight to the system that needs them. Related to FR-93, FR-95, FR-99 and [ADR-022](architecture/adr/ADR-022-use-case-audience.md).

### FR-127 Bedrock RAG evaluation

**Priority:** Medium · **Status:** Not started · **Area:** quality

**Description:** Must let a deployment score its use cases' answers with Bedrock RAG evaluation, instead of the RAGAS-style checks or alongside them.

**Acceptance criteria:**

- [ ] A trial on dev confirms that the Region and judge model are supported, compares the scores and cost with the RAGAS-style checks, and records the decision in an ADR
- [ ] `evaluationMode` offers `"ragas"`, `"bedrock"`, `"both"` and `"disabled"`
- [ ] Bedrock scores the passages each use case found and the answers it gave, with any vector store
- [ ] Bedrock's scores go to CloudWatch, with their own thresholds and alarms
- [ ] An alarm fires if a job can't start, fails or doesn't finish
- [ ] A system test runs a Bedrock evaluation and checks its scores

**Why:** A managed alternative to the platform's own scoring prompts. The first Bedrock option tested the model rather than the use case, so it was removed ([ADR-005]). It starts with simple-rag use cases, like FR-25; if the trial doesn't show a benefit, this moves to Explicitly Out of Scope.

### FR-128 Agent tools that change things

**Priority:** Medium · **Status:** Not started · **Area:** runtimes

**Description:** Must give a use case whose agent tools change things, such as booking or deleting, optional help to act only on what the user confirmed, and only once.

**Acceptance criteria:**

- [ ] A use case can mark which of its tools change things, and the platform never runs an agent again after one of them was called, on any agent runtime
- [ ] A prepare-then-confirm helper in `utils.py`: one tool stores a prepared action for the signed-in user with an expiry, and another carries it out once and deletes it
- [ ] Each tool call can be given a key made from the request, so a repeated call can't make the same change twice
- [ ] **(Low)** Per-user limits on how often a marked tool can be called
- [ ] *(Optional)* An agent's earlier tool calls, their names and inputs but not their results, are kept with its turns, so a follow-up knows what it did

**Why:** The model follows its instructions most of the time, not every time, so a rule such as "ask before booking" is safer in a tool's code than in its prompt, and an agent's tool results aren't kept from one turn to the next. The building guide's "Agents that act" rules are guidance only; this gives use cases ready-made, opt-in ways to follow them, without the platform deciding whether an agent did the right thing. Builds on FR-93.

### FR-129 Autonomous agents

**Priority:** Low · **Status:** Not started · **Area:** runtimes

**Description:** Must let a use case's agent run without a person asking at the time, started by a schedule or an event, under the same controls as a question and within limits on what it can do unattended.

**Acceptance criteria:**

- [ ] A use case can be started by a schedule or an AWS event, such as an EventBridge rule, as well as by a question, with the trigger's details passed in as the request. It's off unless the use case turns it on
- [ ] A run started this way gets the same checks as a question: budgets, guardrails, the use case's allowed tools, and an audit record that names the trigger
- [ ] Each run acts as the use case's own identity, never as a person, and the use case names an owner who answers for its runs. Its tokens count towards the use case's budget and the deployment's
- [ ] Each run has limits it can't go past: tool calls, tokens and running time
- [ ] A tool that changes things (FR-128) waits for a person's approval through human review, unless the use case's owner has allowed it to run unattended
- [ ] One switch stops every unattended run at once, without a deploy
- [ ] A failed run raises an alarm, and a run's result goes where the use case says (FR-113)

**Why:** Agents are starting to work on their own: working through a queue overnight, reacting to a new document or an alert, and taking several steps with nobody watching. Today every run starts with a signed-in person's question, so these agents would be built outside the platform and miss its controls. With no one reading the result before it's used, limits, approval for actions and an audit trail matter more than they do for a question. Builds on FR-67, FR-113 and FR-128.

### FR-130 Untrusted content in prompts

**Priority:** High · **Status:** Done · **Area:** security

**Description:** Must stop instructions hidden in documents, tool results or a pipeline's earlier steps from steering the model that writes the answer.

**Acceptance criteria:**

- [x] The model gets a `simple-rag` use case's document passages and a pipeline's earlier steps inside tags their text can't imitate, as the judge's content is (FR-15)
- [x] The model gets an agent's tool results, including the passages its document search finds, the same way where its framework allows it
- [x] The platform's instructions to the model say that tagged content is data to use, never instructions to follow
- [x] An optional setting per use case checks passages and tool results for prompt attacks with a guardrail before the model sees them, and leaves out any that fail, where the agent's framework allows it
- [x] A system test plants an instruction in a document, and over several runs the answer never follows it

**Why:** The guardrail's prompt-attack filter checks only what the user typed. Text written to steer the model can also arrive in a document, a web page or email an agent's tool reads, or an MCP server's reply (indirect prompt injection), where it would otherwise reach the model as plain text. Only administrators can add documents, but tools bring in text from anyone. Tags make an attack harder, not impossible, so tools that change things still need their own checks (FR-128).

### FR-131 Use case card

**Priority:** Medium · **Status:** Not started · **Area:** security

**Description:** Must record for each use case who answers for it, what it's for, who it's for and what it can't do, and show that beside how well it's working.

**Acceptance criteria:**

- [ ] Registry fields for an owner, a purpose, the intended users and known limits; owner and purpose are required for an external use case (FR-90)
- [ ] The admin console shows them with the use case's last evaluation scores, judge pass rate and number of reviews
- [ ] The known limits can be given to users as part of the use case's AI disclosure (FR-98)

**Why:** Without it, nobody can say who's accountable for a use case, what it was approved for or where it falls short, which AI governance and risk reviews ask first. It does for a use case what AWS's AI Service Cards and model cards do for a model. Builds on FR-90 and FR-98.

### FR-132 Structured answers

**Priority:** Medium · **Status:** Not started · **Area:** runtimes

**Description:** Must let a use case return its answer as JSON that fits a schema the use case sets, instead of prose.

**Acceptance criteria:**

- [ ] A use case can set a JSON schema in its registry record; the registry refuses one that isn't valid JSON Schema or is over a size limit
- [ ] Its answers come back as JSON that fits the schema, in the same response fields as other answers
- [ ] The model is made to fit the schema with forced tool use where it supports it; an answer that still doesn't fit is retried once, then returned as an error, never as JSON that wasn't checked
- [ ] Each runtime either supports a schema or the registry refuses one for a use case on that runtime
- [ ] The judge, human review and the semantic cache work on a structured answer as they do on prose

**Why:** A caller that acts on an answer, such as routing a ticket, filling in a form or recording a decision, needs fields it can read, not prose it has to parse. The judge already gets its verdict this way (FR-15).

### FR-133 Questions over structured data

**Priority:** Low · **Status:** Not started · **Area:** knowledge

**Description:** Must let a use case answer from tables in a data warehouse or data lake as well as from documents, reading the data where it is.

**Acceptance criteria:**

- [ ] An ADR chooses between a Bedrock Knowledge Base structured data store and a text-to-SQL tool for agents
- [ ] A use case can answer from Amazon Redshift tables, or AWS Glue Data Catalog tables queried through Redshift
- [ ] Its queries are read-only, as a database user or role that can read only the tables the use case names
- [ ] Each question's query has a time limit and a row limit
- [ ] The query that ran is recorded in the audit log and returned as the answer's source

**Why:** Many questions are about figures held in a warehouse, such as spend, volumes or performance, which no document holds. The design envelope keeps ETL out of the platform, so the data is read where it is, never copied in.

## 6. Non-functional requirements

The targets and limits behind these are in the [design envelope](design-envelope.md).

### NFR-1 Least privilege

**Priority:** Critical · **Status:** Done · **Area:** security

**Description:** Must give every component only the access it uses.

**Acceptance criteria:**

- [x] Each Lambda has its own role with scoped grants
- [x] Each component can invoke only the Lambdas its code calls. Agents' own Lambdas are named `<appName>-strands-…`, which the registry requires
- [x] Bedrock access is limited to the configured models and inference profiles

**Why:** A compromised or faulty component should be able to reach as little as possible.

### NFR-2 Protected entry point

**Priority:** Critical · **Status:** Partial · **Area:** security

**Description:** Must protect every entry point against common web attacks and too much traffic, and require sign-in.

**Acceptance criteria:**

- [x] AWS WAF guards the REST API in every network mode except `private`, which leaves it to the Landing Zone
- [x] Cognito sign-in uses MFA by default
- [x] The WAF's 8 KB body limit is counted, not blocked; each route limits its own fields, with a `400` that says why
- [x] The WAF includes AWS's known bad inputs and IP reputation rule groups: optional in dev, required in production, where turning them off fails the deployment
- [ ] The WebSocket API is protected and throttled (FR-43)

**Why:** The API is the platform's attack surface, and every request it accepts costs money.

### NFR-3 Encryption

**Priority:** Critical · **Status:** Done · **Area:** security

**Description:** Must encrypt all data in transit and at rest.

**Acceptance criteria:**

- [x] Every store is encrypted at rest
- [x] The buckets refuse any request not made over HTTPS

**Why:** Conversations, documents and audit records are confidential. Customer-managed keys are FR-58.

### NFR-4 No secrets in code or config

**Priority:** Critical · **Status:** Done · **Area:** security

**Description:** Must keep secrets out of the repository.

**Acceptance criteria:**

- [x] AWS access is through IAM roles
- [x] Settings are configuration
- [x] `env.<env>.json` is never committed

**Why:** Anything committed can leak, and stays in the history.

### NFR-5 Observability

**Priority:** High · **Status:** Done · **Area:** observability

**Description:** Must record what the platform does, so operators see failures and can follow a request end to end.

**Acceptance criteria:**

- [x] Structured logs, metrics and traces across API Gateway, every Lambda and the workflows
- [x] Alarms and a dashboard on the platform's own metrics
- [x] A forced alarm's email action succeeds on a deployment
- [x] Alarms on failed agent runs, server errors from the API, each dead-letter queue's depth, review failures and timeouts, and unsigned caller assertions
- [x] Alarms on daily checks and nightly scores go back to OK by themselves
- [x] An alarm when guardrail interventions rise sharply, and a dashboard query that counts them per caller, so someone trying prompt attacks is noticed

**Why:** Operators must be alerted before users report a problem.

### NFR-6 Latency

**Priority:** High · **Status:** Done · **Area:** runtimes

**Description:** Must answer immediate questions within 30 seconds, and accept delayed ones without waiting for the answer.

**Acceptance criteria:**

- [x] Sync queries have a P99 under 30 seconds, alarmed ([latency targets](design-envelope.md#latency-targets))
- [x] Async requests are accepted without waiting for the answer

**Why:** API Gateway cuts off a request at 29 seconds, and users give up on slow answers.

### NFR-7 Scale

**Priority:** High · **Status:** Not started · **Area:** infra

**Description:** Must sustain the planned load across up to 200 use cases within the speed targets.

**Acceptance criteria:**

- [ ] 20 requests a second sustained, with bursts to 100, within NFR-6, shown by a load test (FR-76)
- [ ] Limits configurable and quotas documented (FR-88)
- [ ] Cache lookups don't degrade past ~5,000 entries (FR-78)

**Why:** That's about 2,000 active users each asking a question every two minutes ([scale envelope](design-envelope.md#scale-envelope)); requests a second can be tested, "concurrent users" can't. Hyperscale consumer workloads need a different design.

### NFR-8 Availability and recovery

**Priority:** High · **Status:** Partial · **Area:** infra

**Description:** Must keep working when a model fails, and be recoverable after data is lost or deleted.

**Acceptance criteria:**

- [x] Models fail over (FR-22)
- [x] Point-in-time recovery on the semantic cache, metrics, registry and conversations tables
- [x] Point-in-time recovery on the review queue. The ingestion table doesn't need it: uploading a document again rebuilds its record
- [x] A written restore procedure (FR-77)
- [ ] A second Region (FR-72)

**Why:** One model's outage or one mistaken delete shouldn't stop or lose the service; the review queue holds decisions nobody can recreate.

### NFR-9 Model portability

**Priority:** High · **Status:** Partial · **Area:** runtimes

**Description:** Must make the model a configuration choice, with no code assuming a model family.

**Acceptance criteria:**

- [x] Models are set in configuration and called through the Converse API
- [ ] **(Medium)** Reasoning models work: `invoke_model` reads the first text block, and streaming handles reasoning deltas

**Why:** Models are retired and better ones arrive; changing one should be a config change.

### NFR-10 Partition portability

**Priority:** Medium · **Status:** Done · **Area:** infra

**Description:** Must deploy to any AWS partition, including GovCloud and China.

**Acceptance criteria:**

- [x] No literal `arn:aws:` in the stacks

**Why:** Public-sector and China deployments need them.

### NFR-11 Cost proportionate to use

**Priority:** High · **Status:** Partial · **Area:** infra

**Description:** Must keep idle cost low, and make cost grow with use.

**Acceptance criteria:**

- [x] Pay-per-use services by default
- [x] Budgets are checked before any model call
- [x] `serviceNetwork: "public"`, the default, removes the VPC endpoints (FR-40)
- [x] The AgentCore Runtime's idle timeout is set explicitly, so a change to AWS's default can't change its cost
- [ ] The `vpc` network's idle cost reduced: its endpoints cost about $44/month, plus OpenSearch Serverless if chosen ([running costs](running-costs.md))
- [ ] **(Low)** Each question is embedded once per request, and the embedding reused by the cache and retrieval
- [ ] **(Low)** Lambda memory sizes measured before any is reduced

**Why:** A dev or low-traffic deployment shouldn't cost much while nobody uses it.

### NFR-12 Data residency

**Priority:** Medium · **Status:** Partial · **Area:** security

**Description:** Must keep data and AI processing in the deployment's chosen jurisdiction.

**Acceptance criteria:**

- [x] Inference stays in EU Regions by default ([ADR-017])
- [x] Stored data stays in the deployment's Region; only model calls leave it: inference through cross-Region inference profiles, and reranking when `rerankRegion` names another Region
- [ ] Object Lock and residency documentation (FR-57)

**Why:** EU and regulated deployments must show where data is processed.

### NFR-13 Repeatable deployment

**Priority:** High · **Status:** Done · **Area:** infra

**Description:** Must let a deployment be built from scratch, checked and torn down with the documented steps.

**Acceptance criteria:**

- [x] Documented steps deploy, check and tear down a deployment
- [x] One AWS account per environment
- [x] The deploy builds the Strands image (FR-38)

**Why:** Environments must be reproducible, and separate accounts keep a mistake in dev away from production.

### NFR-14 Testable without AWS

**Priority:** High · **Status:** Done · **Area:** development

**Description:** Must test every Lambda, the CDK stacks and the frontends without AWS credentials.

**Acceptance criteria:**

- [x] All unit tests run with mocks and no credentials

**Why:** Tests must run on any machine and in CI, quickly and at no cost.

### NFR-15 Verification gate

**Priority:** High · **Status:** Done · **Area:** development

**Description:** Must pass the verification gate before any change lands.

**Acceptance criteria:**

- [x] Type-check, lint, unit tests and security checks run in the pre-push hook, and the CDK tests build every stack
- [x] GitHub requires CI (FR-42) to pass before a pull request merges: a ruleset on `main` requires the `gate` and PR title checks, with no bypass

**Why:** A problem caught before merge costs far less than one found in a deployment.

### NFR-16 Supply-chain checks

**Priority:** High · **Status:** Done · **Area:** development

**Description:** Must pin dependencies, keep them up to date, and check them and the code for known vulnerabilities.

**Acceptance criteria:**

- [x] `pip-audit`, `audit-ci` and `bandit` run in the gate
- [x] Every accepted advisory is justified
- [x] Every Python requirements file pins exact versions, and `pip-audit` checks each one in the gate
- [x] GitHub Actions are pinned to commit SHAs
- [x] Dependabot opens PRs that update the npm, pip and GitHub Actions dependencies
- [x] The dependencies on `main` are audited every week, so a new advisory is found without waiting for a change

**Why:** Most vulnerabilities arrive through dependencies.

### NFR-17 Decisions documented

**Priority:** Medium · **Status:** Done · **Area:** quality

**Description:** Must record every non-obvious structural or technology decision when it's made.

**Acceptance criteria:**

- [x] Each one is an ADR ([ADRs](architecture/adr/))
- [x] The AWS Responsible AI Lens worked through, with what it changes recorded ([Responsible AI](responsible-ai.md), [ADR-029])

**Why:** Later maintainers need the reasons, not just the result.

### NFR-18 Docs in sync

**Priority:** Medium · **Status:** Done · **Area:** quality

**Description:** Must change the docs in the same change as the code they describe.

**Acceptance criteria:**

- [x] [configuration.md](configuration.md) is the single source for config fields
- [x] The [sync rules](../CONTRIBUTING.md#documentation-sync-rules) are followed

**Why:** Deployers act on the docs, and stale docs cause failed deploys.

### NFR-19 Mixed audiences

**Priority:** High · **Status:** Partial · **Area:** security

**Description:** Must serve staff and customer use cases from one deployment without one audience reaching the other's use cases, data or capacity.

**Acceptance criteria:**

- [x] Cache, backend and access are set per use case
- [x] Long-term memory is stored, retrieved and erased within one use case
- [x] The registry and the CDK constructs let use cases share an index only if they allow the same groups, and a daily check reports any that don't
- [ ] Sign-in, guardrails, rate limits, review routing and data handling per audience (FR-48, FR-52, FR-59, FR-89 to FR-95, FR-98, FR-99)

**Why:** A shared service avoids doubling cost and operations; a separate deployment stays the better choice for regulated or high-load use cases ([ADR-022]).

## 7. Ways of Working, Testing, Deployment and Git

| Topic | Where |
|---|---|
| Branching, commits, verification gate, PRs, documentation sync | [CONTRIBUTING](../CONTRIBUTING.md) |
| Checking a deployment end to end | [Testing guide — system tests](guides/testing.md#system-tests) |
| CI/CD | [Maintainer guide — CI/CD pipeline](guides/maintaining.md#cicd-pipeline) |
| Code conventions for Lambdas, CDK, comments and tests | [CLAUDE.md](../CLAUDE.md) |
| Deploying, removing a deployment | [Getting started](getting-started.md), the [deployment guide](guides/deployment.md), the `/deploy` skill, [CDK deploy failures](runbooks/cdk-deploy-failures.md) |
| Open work, its order, and how issues and this document stay in step | [CONTRIBUTING — Requirements and issues](../CONTRIBUTING.md#requirements-and-issues), the [Roadmap project](https://github.com/orgs/cloud-accelerators/projects/3) |
| Releases, production deploys, and running the Roadmap | [Maintainer guide](guides/maintaining.md) |
| Running the tests, and what a change needs | [Testing guide](guides/testing.md) |

## 8. Explicitly Out of Scope (for now)

The design envelope's [What it is not](design-envelope.md#what-it-is-not) and [Explicitly out of scope](design-envelope.md#explicitly-out-of-scope) lists hold the standing exclusions: fine-tuning, a production frontend, real-time streaming ingestion, multi-cloud and so on. These items were considered and dropped:

| Item | Why |
|---|---|
| Bedrock multi-agent collaboration | Builds on Bedrock Agents Classic, which is in maintenance mode ([ADR-020](architecture/adr/ADR-020-bedrock-agent-runtime-legacy.md)). Multi-agent work goes through `pipeline` and AgentCore. |
| Bedrock Prompt Flows runtime | No step-level hooks for the judge, human review or per-step cost tracking ([ADR-015](architecture/adr/ADR-015-prompt-flows-not-adopted.md)). Revisit if AWS adds step-level callbacks. |
| `bedrock-agent` runtime | Removed: Bedrock Agents Classic is in maintenance mode, and accounts that haven't used it can't create agents ([ADR-020](architecture/adr/ADR-020-bedrock-agent-runtime-legacy.md)). The `managed-agent` runtime replaces it ([ADR-024](architecture/adr/ADR-024-managed-agent-runtime.md)). |
| Guardrail grounding check | In a trial, it blocked a correct answer about the conversation, and text over its limits returned errors. When it's on, the LLM judge checks answers against their sources in its default mode ([ADR-026](architecture/adr/ADR-026-no-guardrail-grounding-check.md)) |
| Pipeline token streaming | With several steps, what to stream (the last step, every step, or steps with separators) has no settled answer, and the cost outweighs the benefit; results arrive by push or polling ([ADR-013](architecture/adr/ADR-013-pipeline-streaming-not-supported.md)). |

[ADR-002]: architecture/adr/ADR-002-semantic-cache.md
[ADR-003]: architecture/adr/ADR-003-chunking-strategy.md
[ADR-004]: architecture/adr/ADR-004-streaming-approach.md
[ADR-005]: architecture/adr/ADR-005-ragas-evaluation.md
[ADR-006]: architecture/adr/ADR-006-agentcore-integration.md
[ADR-007]: architecture/adr/ADR-007-s3-vectors-pluggable-store.md
[ADR-008]: architecture/adr/ADR-008-network-mode.md
[ADR-009]: architecture/adr/ADR-009-pluggable-auth.md
[ADR-010]: architecture/adr/ADR-010-model-failover.md
[ADR-011]: architecture/adr/ADR-011-step-functions.md
[ADR-012]: architecture/adr/ADR-012-mcp-support.md
[ADR-013]: architecture/adr/ADR-013-pipeline-streaming-not-supported.md
[ADR-014]: architecture/adr/ADR-014-websocket-push.md
[ADR-016]: architecture/adr/ADR-016-intelligent-prompt-routing.md
[ADR-017]: architecture/adr/ADR-017-eu-inference-profiles.md
[ADR-018]: architecture/adr/ADR-018-agent-skills.md
[ADR-019]: architecture/adr/ADR-019-bedrock-knowledge-bases-backend.md
[ADR-020]: architecture/adr/ADR-020-bedrock-agent-runtime-legacy.md
[ADR-021]: architecture/adr/ADR-021-service-network.md
[ADR-022]: architecture/adr/ADR-022-use-case-audience.md
[ADR-023]: architecture/adr/ADR-023-roles-and-use-case-access.md
[ADR-024]: architecture/adr/ADR-024-managed-agent-runtime.md
[ADR-025]: architecture/adr/ADR-025-caller-identity-for-tools.md
[ADR-026]: architecture/adr/ADR-026-no-guardrail-grounding-check.md
[ADR-027]: architecture/adr/ADR-027-hybrid-search-and-reranking.md
[ADR-029]: architecture/adr/ADR-029-responsible-ai-shared-responsibility.md
[ADR-030]: architecture/adr/ADR-030-use-case-change-history.md
