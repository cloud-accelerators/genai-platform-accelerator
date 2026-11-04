# ADR-020: The bedrock-agent Runtime Is Legacy

**Date:** 2026-11-04  
**Status:** Accepted  
**Deciders:** Platform Engineering

---

## Context

The `bedrock-agent` runtime hands a request to an Amazon Bedrock Agent, and the `BedrockAgentUseCase` construct creates that agent with its own knowledge base. The optional UseCases stack deployed one as the IT Service Desk example.

Amazon Bedrock Agents is now Amazon Bedrock Agents Classic, and since 30 July 2026 it has been in [maintenance mode](https://docs.aws.amazon.com/bedrock/latest/userguide/agents-classic-maintenance-mode.html):

- `CreateAgent` and `InvokeInlineAgent` are refused for any AWS account without Bedrock Agents activity in the past 12 months. The check is per account, and there's no exception process.
- Existing agents keep working, and every other API (invoke, update, prepare, aliases, action groups, knowledge bases) stays available.
- No new features are coming, and models released after 30 July 2026 are only available through Amazon Bedrock AgentCore.
- There's no end-of-life date.
- Bedrock Knowledge Bases aren't affected.

Deploying the UseCases stack to the dev sandbox on 2026-11-04 failed for this reason. The account had never used Bedrock Agents, so `CreateAgent` returned `AccessDenied` with "Bedrock Agents is in Maintenance Mode. New agent creation is not available for accounts without prior service usage", and the whole stack rolled back. Most deployments of the Accelerator will be in new accounts like this one.

---

## Decision

**`bedrock-agent` stays as a legacy runtime for accounts that already use Bedrock Agents. It is no longer recommended for new use cases.**

1. **The runtime and its code stay.** The router, `agent-dispatcher`, the runtime adapter and `BedrockAgentUseCase` are unchanged, so a deployment in an account with existing agents can keep registering `bedrock-agent` use cases. They get fixes but no new features.
2. **The example is opt-in.** The UseCases stack deploys the IT Service Desk example only when `deployBedrockAgentExample` is `true`. It defaults to `false`, so the stack deploys in any account.
3. **The docs present `strands` as the agent runtime.** New use cases that need tools or multi-step reasoning use `strands` on AgentCore Runtime, and document Q&A uses `simple-rag`. The runtime comparison and guides label `bedrock-agent` as legacy and link here.
4. **A config-driven agent runtime on the AgentCore managed harness is the planned replacement** (roadmap item 47). The harness declares an agent's model, tools and instructions as configuration, which AWS describes as the closest match to Bedrock Agents. Its design gets its own ADR when it's built.

---

## Alternatives Considered

### A: Remove the runtime

Rejected. It still works in accounts that used Bedrock Agents in the past year, costs nothing to keep, and removing it would break those deployments' registered use cases. Without a replacement, those teams would have nowhere to move.

### B: Keep it as a main runtime

Rejected. Most new deployments can't create an agent, so the default UseCases stack would fail in the accounts most likely to try it. The runtime is also limited to models released before 30 July 2026, so it falls further behind the other runtimes over time.

### C: Replace it with the AgentCore managed harness now

Deferred. It's a new runtime adapter, construct, IAM model and set of tests, and the UseCases test and v0.2.0 release come first. The opt-in flag unblocks those today.

### D: Rebuild the IT Service Desk example on `strands`

Not needed. The Research Assistant example already shows a `strands` agent with tools and retrieval.

---

## Consequences

- With the default config, the UseCases stack deploys four examples (`hr-assistant`, `research-assistant`, `hr-summarizer`, `hr-policy-with-summary`) instead of five.
- An account with Bedrock Agents activity can set `deployBedrockAgentExample: true` to deploy the IT Service Desk example, or register its existing agents through `POST /registry`.
- `bedrock-agent` use cases are limited to models Bedrock Agents Classic already supports. The default `eu.anthropic.claude-sonnet-4-6` works today; later models won't be added.
- Roadmap item 21 (Bedrock multi-agent collaboration) is dropped, since it builds on Bedrock Agents Classic. Multi-agent work goes through `pipeline` and AgentCore instead.
- A `pipeline` step can still be a `bedrock-agent` use case in an account that has one.

## Related

- [ADR-006](ADR-006-agentcore-integration.md): AgentCore integration
- [ADR-011](ADR-011-step-functions.md): Step Functions for async runtimes, which `bedrock-agent` still uses
- [Runtimes](../runtimes.md): the runtime comparison
