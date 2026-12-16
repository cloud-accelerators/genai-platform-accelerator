# ADR-006: Amazon Bedrock AgentCore Integration

**Date:** 15 Sep 2026  
**Status:** Accepted  
**Deciders:** Platform Engineering  
**Requirements:** FR-4 and FR-14 in the [requirements](../../requirements.md)

---

## Context

Amazon Bedrock AgentCore reached GA in April 2026. It provides three managed
platform capabilities that overlap with parts of the Accelerator:

| AgentCore capability | Accelerator equivalent (before this ADR) |
|---|---|
| Identity — OAuth for agent-to-service auth | None — credentials in env vars |
| Managed Harness | runtime-router + strategy pattern |
| Memory — managed long-term extraction | `ConversationStore` (DynamoDB, raw turns) |
| Runtime — serverless container for agents | Lambda functions per runtime |

Two AgentCore capabilities are in **Preview** and excluded from this ADR:
- Managed Harness (Preview)
- Filesystem Persistence (Preview)

---

## Decision

Integrate the three GA capabilities where they improve over the Accelerator's
hand-built equivalents, and leave everything else unchanged.

### 1. AgentCore Runtime → Strands agent

**Before:** the `strands` runtime adapter delegated to a second Lambda
(`strandsAgentFunctionName` from the registry). Each Strands agent Lambda ran
inside a 15-minute Lambda timeout with no built-in session management.

**After:** Strands agents run in a containerized AgentCore Runtime
(`accelerator-strands-agent` in `orchestration.ts`). The runtime router prefers
`RUNTIME_STRANDS_RUNTIME_ID` when the env var is set; it falls back to the
Lambda adapter when the ECR image has not been pushed yet.

**Amended 04 Nov 2026:** the first test in AWS showed the container was never
reached. The AgentCore call used the wrong parameter names, and the env var was
always set, so a use case's own `strandsAgentFunctionName` was ignored. The
choice is now per use case: with `strandsAgentFunctionName` it runs in that
Lambda, without it in the container (`RUNTIME_STRANDS_RUNTIME_ARN`).

`services/runtimes/strands/src/agentcore_handler.py` is the HTTP entry point
for the container. `services/runtimes/strands/Dockerfile` builds it.

**Why AgentCore Runtime for Strands specifically, not for simple-rag or bedrock-agent?**

- simple-rag is a single retrieval + generation pass — Lambda is optimal.
- bedrock-agent delegates directly to a managed Bedrock Agent — no custom compute needed.
- Strands is iterative, tool-heavy, and can run many LLM hops — it benefits most from a managed long-running container with built-in session management and step-level tracing.

### 2. AgentCore Memory → Long-term memory (new capability)

**Before:** `ConversationStore` stored raw ordered turns in DynamoDB scoped to
a session. This was adequate for injecting history into Bedrock Converse API
but produced no cross-session learning.

**After:** Two memory stores coexist — this is not a replacement:

| Store | What it holds | Used for |
|---|---|---|
| `AgentCoreMemoryStore` (AgentCore) | Extracted user preferences, summaries, facts | System prompt personalisation across sessions |
| `ConversationStore` (DynamoDB) | Raw ordered turns, 7-day TTL | Bedrock Converse API context injection (unchanged) |

The router:
- At session start, calls `retrieve_memories()` → injects extracted memories
  into `longTermMemories` field of the runtime request.
- After each answered turn, calls `store_event()` fire-and-forget to feed
  AgentCore's background extraction pipeline.

`accelerator-conversations` DynamoDB table and `ConversationStore` are retained
unchanged. AgentCore Memory is additive.

### 3. AgentCore Identity → WorkloadIdentity (foundational wiring)

A `WorkloadIdentity` construct (`accelerator-agent-identity`) is deployed in the
Security stack. This does not change runtime behaviour today but enables Strands
agents to request OAuth tokens for external services (Slack, Salesforce, custom
APIs) via `get_resource_oauth2_token()` without embedding credentials in Lambda
environment variables.

Cognito remains the user authentication layer — AgentCore Identity is for
agent-to-service authentication, a different concern.

---

## Consequences

**Positive:**
- Strands agents can run longer, with session management and step tracing
  provided by AgentCore rather than hand-rolled.
- Long-term user context (preferences, past interaction summaries) enriches
  responses without manually maintaining a separate extraction pipeline.
- Agent OAuth is ready to wire up when Strands tools need external service
  access — no credential management burden.

**Negative / risks:**
- The Strands AgentCore Runtime requires a container image to be built and
  pushed to ECR before first use. The Lambda fallback (`RUNTIME_STRANDS_FN`)
  handles the cold-start period.
- AgentCore Memory extraction is asynchronous — memories are not available
  immediately after the first session. New users see no long-term memories
  until after their first session is processed.
- The alpha CDK package (`@aws-cdk/aws-bedrock-agentcore-alpha`) may have
  breaking changes. Pin to a specific version in production.
  *Update 30 Sep 2026:* resolved — migrated to the stable
  `aws-cdk-lib/aws-bedrockagentcore` module and removed the alpha dependency.
  The only API change was `ManagedMemoryStrategy` `name` → `strategyName`.

---

## Updates

- **Update (11 Nov 2026):** extracted memories are now filed per user, then per session: `/accelerator/users/{actorId}/{sessionId}/<type>`, defined in `src/infra/lib/agentcore-memory.ts`. They were filed per session only, under `/accelerator/<type>/{sessionId}`, while `retrieve_memories()` searched `/users/{userId}/`, where nothing was ever filed, so no long-term memory reached an answer. The router now retrieves a user's memories from all their sessions, and `DELETE /sessions/{sessionId}` erases the caller's events in the session and the memories extracted from them. Memories filed under the old layout aren't erased by it.
- **Update (01 Dec 2026):** extracted memories are now kept within one use case: `/accelerator/users/{actorId}/use-cases/{usecase}/{sessionId}/<type>`. `usecase` is a custom namespace variable (`namespaceKeys`), sent with each event. Before, what one use case learned about a user was given to all the others. Combining the user and use case in the actor ID was rejected: AWS advises against it, and it makes it harder to find and erase everything about one user.
  - Retrieving and erasing check each memory's whole path, because in `iam` mode one user's ID can be the start of another's. Memories filed without a use case are never used, but `DELETE /sessions/{sessionId}` still erases them.
  - The memory's 90-day event expiry never covered extracted memories, which AgentCore keeps for good unless their strategy has its own expiry. It's now 90 days. It doesn't cover memories that had already been extracted. Whether AgentCore starts the 90 days again when it updates a memory isn't documented or tested.
  - The runtime router and async post-processor bundle boto3, because the Lambda runtime's doesn't support the new field.
- **Update (11 Nov 2026):** only user preferences are extracted now; the summarisation and semantic strategies are removed. Once retrieval worked, the Strands agent answered from summaries and facts of earlier answers instead of searching the knowledge base, so the judge, finding no sources, escalated the answer; those memories would also go stale when a document changed, and kept personal data nothing needed. The router passes a runtime only memories filed as preferences, and the agent treats them as context about the user, not as facts.

---

## What was NOT changed

The following Accelerator components have no AgentCore equivalent and are
intentionally left unchanged:

- OpenSearch Serverless vector store + RAG pipeline
- Semantic cache (DynamoDB embedding similarity)
- LLM-as-Judge validation
- HITL escalation queue and notifier
- Cost enforcement (DynamoDB token budgets)
- Pre-validation (Rekognition + Comprehend)
- Bedrock Guardrails
- simple-rag runtime (Lambda)
- bedrock-agent runtime (Lambda)
- Cognito + WAF user authentication
