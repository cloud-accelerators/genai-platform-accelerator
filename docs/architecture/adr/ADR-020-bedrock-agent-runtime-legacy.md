# ADR-020: Remove the bedrock-agent Runtime

**Date:** 04-11-2026  
**Status:** Accepted, amended 04-11-2026 (runtime removed)  
**Deciders:** Platform Engineering  
**Requirement:** FR-41 in the [requirements](../../requirements.md)

---

## Amendment (04-11-2026)

This ADR first kept `bedrock-agent` as a legacy runtime, behind an opt-in IT Service Desk example. Later the same day, after the UseCases stack test passed with the three other runtimes, the decision changed to removing it (alternative A, originally rejected). Keeping it had a cost the first version underrated: code, IAM, tests and docs for a runtime that can't be deployed or tested in the accounts the Accelerator targets. The reason for keeping it didn't hold either: the Accelerator hasn't been released, so no deployment has `bedrock-agent` use cases to break.

---

## Context

The `bedrock-agent` runtime handed a request to an Amazon Bedrock Agent, and the `BedrockAgentUseCase` construct created that agent with its own knowledge base. The optional UseCases stack deployed one as the IT Service Desk example.

Amazon Bedrock Agents is now Amazon Bedrock Agents Classic, and since 30 July 2026 it has been in [maintenance mode](https://docs.aws.amazon.com/bedrock/latest/userguide/agents-classic-maintenance-mode.html):

- `CreateAgent` and `InvokeInlineAgent` are refused for any AWS account without Bedrock Agents activity in the past 12 months. The check is per account, and there's no exception process.
- Existing agents keep working, and every other API (invoke, update, prepare, aliases, action groups, knowledge bases) stays available.
- No new features are coming, and models released after 30 July 2026 are only available through Amazon Bedrock AgentCore.
- There's no end-of-life date.
- Bedrock Knowledge Bases aren't affected.

Deploying the UseCases stack to the dev sandbox on 04-11-2026 failed for this reason. The account had never used Bedrock Agents, so `CreateAgent` returned `AccessDenied` with "Bedrock Agents is in Maintenance Mode. New agent creation is not available for accounts without prior service usage", and the whole stack rolled back. Most deployments of the Accelerator will be in new accounts like this one.

---

## Decision

**Remove the `bedrock-agent` runtime. The Accelerator has three runtimes: `simple-rag`, `strands` and `pipeline`.**

1. **The runtime goes.** Removed: the runtime Lambda (`accelerator-runtime-bedrock-agent`) and its `bedrock:InvokeAgent` permission, the router and `agent-dispatcher` branches, the `pipeline` step mapping, the shared `get_bedrock_agent_client()`, and the registry's `bedrockAgentId` and `bedrockAgentAliasId` fields. The registry rejects `runtime: "bedrock-agent"`.
2. **The construct and example go.** `BedrockAgentUseCase`, the IT Service Desk example and the `deployBedrockAgentExample` config field are removed.
3. **`strands` is the agent runtime.** Use cases that need tools or multi-step reasoning use `strands` on AgentCore Runtime, and document Q&A uses `simple-rag`.
4. **A config-driven agent runtime on the AgentCore managed harness is the planned addition** (FR-41 in the [requirements](../../requirements.md)). The harness declares an agent's model, tools and instructions as configuration, which AWS describes as the closest match to Bedrock Agents, so it's also the route for anyone with an existing Bedrock Agent. Its design is [ADR-024](ADR-024-managed-agent-runtime.md).

Bedrock Knowledge Bases stay. They use the same `bedrock-agent` and `bedrock-agent-runtime` API clients, for syncing a data source and for `Retrieve`, but maintenance mode doesn't affect them ([ADR-019](ADR-019-bedrock-knowledge-bases-backend.md)).

---

## Alternatives Considered

### A: Remove the runtime

Chosen in the amendment. When this ADR was first written it was rejected, because removing the runtime would break deployments in accounts that use Bedrock Agents. There are none: the Accelerator is unreleased.

### B: Keep it as a main runtime

Rejected. Most new deployments can't create an agent, so the default UseCases stack would fail in the accounts most likely to try it. The runtime is also limited to models released before 30 July 2026, so it falls further behind the other runtimes over time.

### C: Keep it as a legacy runtime, with the example opt-in

The original decision, replaced by the amendment. It kept a runtime this project can't deploy or test, and every change to the router, dispatcher, registry or docs had to carry it along.

### D: Replace it with the AgentCore managed harness now

Deferred. It needs a new runtime adapter, construct, IAM model and set of tests, and the v0.2.0 release comes first. FR-41 tracks it.

### E: Rebuild the IT Service Desk example on `strands`

Not needed. The Research Assistant example already shows a `strands` agent with tools and retrieval.

---

## Consequences

- The UseCases stack deploys four examples: `hr-assistant`, `research-assistant`, `hr-summarizer` and `hr-policy-with-summary`.
- This is a breaking change. A registry record with `runtime: "bedrock-agent"` no longer runs: the router returns "No deployment configured for runtime: bedrock-agent", and a `pipeline` step that uses such a use case fails as an unsupported runtime. Re-register it as `strands`, or wait for the harness runtime.
- A `deployBedrockAgentExample` field left in an `env.<name>.json` is ignored.
- Deploying Orchestration deletes the `accelerator-runtime-bedrock-agent` Lambda.
- Bedrock multi-agent collaboration stays dropped ([out of scope](../../requirements.md#10-explicitly-out-of-scope-for-now)). Multi-agent work goes through `pipeline` and AgentCore.

## Related

- [ADR-006](ADR-006-agentcore-integration.md): AgentCore integration
- [ADR-011](ADR-011-step-functions.md): Step Functions for the async runtimes
- [ADR-019](ADR-019-bedrock-knowledge-bases-backend.md): Bedrock Knowledge Bases, which stay
- [Runtimes](../../guides/choosing-a-runtime.md): the runtime comparison
