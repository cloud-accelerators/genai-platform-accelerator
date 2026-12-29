# Platform rules and state changes

The rules every request follows, the platform's boundaries, and what each action changes. The steps behind them are drawn in [Request flows](request-flows.md) (questions, agents and human review) and [Data flows](data-flows.md) (ingestion, retrieval and evaluation). What the platform must do, and how far each part is built, is in the [requirements](../requirements.md).

## Boundaries

Each part of the platform's contract is defined in one place:

| Contract | Defined in |
|---|---|
| API: endpoints, request and response shapes, async and WebSocket behaviour, idempotency | [API reference](../api-reference.md) |
| Deployment configuration: every `AcceleratorConfig` field, its default and the mode comparisons | [Configuration](../configuration.md) |
| Stores and their keys | [Architecture overview](README.md) (DynamoDB tables) |
| Use case registry fields and the runtime contract | [Use case fields](../use-case-fields.md), [Building use cases — agents](../guides/building-agents.md#building-a-strands-use-case), [Runtimes](../guides/choosing-a-runtime.md) |

Boundary rules:

- A use case is data, never code: adding or changing one never needs a deploy. Code is needed only for a new runtime or a use case's own agent Lambda.
- Every call is authenticated by the deployment's auth mode; there is no anonymous access.
- A use case's audience and data class decide the controls applied to it; a use case can't be registered with settings its class forbids ([ADR-022](adr/ADR-022-use-case-audience.md)).
- Every resource name comes from `appName`, and every Lambda reads the names it needs from its environment, with no fallback.
- Model IDs are configuration; nothing in the code assumes a model family.

## Rules

### Request pipeline
- The router runs, in order: the circuit breaker flags, the global and per-user token budgets, the registry lookup and access check, pre-validation, the use case's token budget, the semantic cache, then the runtime. A request that fails a check gets an error, and no model is called. A caller outside the use case's groups gets nothing from it, not even a cached answer.
- An inactive or unknown use case is refused.

### Answer quality
- Every answer is judged unless judging is off for the use case. A score below the use case's `judgeConfidenceThreshold` (default 3) escalates it to human review.
- An answer the guardrail blocked is returned as the guardrail's message, with `guardrailIntervened: true` and no score. It isn't judged, escalated, cached or kept in the conversation, but it is audited.
- Reviewers have `hitlTimeoutHours` to decide, 24 hours by default (the Step Functions task-token timeout).

### Cache and sessions
- Cached answers are scoped to one use case and matched at `similarityThreshold` (default 0.92); they last `semanticCacheTtlSeconds` (default 24 hours).
- The cache is skipped when a conversation has earlier turns, since context changes the right answer.
- A `strands` answer given the user's long-term memories isn't cached: the cache is shared by everyone who asks the use case, so it would pass one person's circumstances to another.
- An agent's answer isn't cached if any tool other than document search ran while it was being produced, in any agent step of a pipeline too: the tool may have acted for that user or read live data. An agent Lambda that doesn't report its tool calls (`steps`) counts as having used one.
- A session is one conversation of one user with one use case: a question without a `sessionId` starts a new one. Only the user who started it can list, read, continue or erase it; to anyone else it's `404`. Turns are kept for 7 days after it was last used, up to `maxConversationTurns` (default 20).

### Cost and availability
- Budgets are checked before any model call, globally, per user and per use case; an exhausted budget returns `429`, and one that can't be checked `503`. They aren't a hard cap: questions already running when a budget runs out can go over it.
- Once a model has failed `modelFailoverThreshold` times in the last 15 minutes, its fallback is called first, for every request that would use it, until the failures stop; the standard and judge models in the AppConfig flags can also be changed by hand ([runbook](../runbooks/circuit-breaker-failover.md)).

### Data retention
- Audit records expire after 90 days; async results and WebSocket connections after 24 hours.
- Every change to a use case's settings is kept for good, after the use case is deleted too, with who made it (when it was made through the API), when, and the settings before and after.
- With `enablePiiScrubbing`, the question and answer are scrubbed of PII before the audit write.

## What each action changes

| Action | State change | Side effects |
|---|---|---|
| Answer escalated | Review record `PENDING`; human review workflow waiting | Expert notification email |
| Ask a question (async) | Async result `RUNNING` → `COMPLETED`, `ESCALATED` or `FAILED` | The same as sync, run by the agent-execution workflow; the result is pushed to the caller's WebSocket connection if given |
| Ask a question (sync) | Audit record written; without a `sessionId`, a new session record owned by the caller; conversation turn added; answer cached if it qualifies | Token usage counted against the budgets; metrics and traces emitted |
| Change a use case | Registry record updated; the change added to the use case's history a few seconds later, as it is for registering, deregistering and deleting | A new index or backend moves its documents and reviewed answers there in the background |
| Delete a session | The session's record and conversation turns, and the caller's AgentCore Memory events and extracted memories for it, deleted | Audit records and reviews of its answers stay ([what an erasure request deletes](../runbooks/managing-users.md#what-an-erasure-request-deletes)) |
| Delete a use case for good | A deletion record created and its progress recorded; finally the use case's registry record deleted | Its index (or its own chunks in a shared one), documents, reviewed answers' files, golden dataset and evaluation files, cached answers, conversations with their AgentCore Memory and ingestion records deleted; reviews, audit records and the history of its changes kept, and evaluation scores until CloudWatch expires them |
| Deregister a use case | Record marked inactive | Nothing is deleted; re-registering it (`PUT` with `active: true`) restores it as it was |
| Register a use case | Registry record created; with a deregistered one's ID, its record replaced with the new settings | None; usable at once. A reused ID brings back the old one's documents, reviewed answers, conversations and cached answers |
| Review approved | Review `APPROVED`; workflow `SUCCEEDED`; the asker's conversation shows the approved answer | Outcome notification to subscribed users. If the reviewer chose to add the answer, it's saved and indexed into the use case's knowledge with its general question, and the review becomes `RESOLVED` |
| Review rejected | Review `RESOLVED`; workflow `SUCCEEDED`; the asker's conversation says the answer couldn't be confirmed, with the reviewer's notes | Outcome notification; no correction |
| Upload a document | Ingestion record `PROCESSING` → `COMPLETE` or `FAILED` | Earlier chunks of the same document are replaced; a Knowledge Base document waits for a sync |
