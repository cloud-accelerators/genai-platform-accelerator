# ADR-015: Bedrock Prompt Flows Not Adopted

**Date:** 15 Sep 2026  
**Status:** Accepted  
**Deciders:** Platform Engineering  
**Requirement:** FR-5 in the [requirements](../../requirements.md)

---

## Context

Amazon Bedrock Prompt Flows provides a managed, visual orchestration layer for chaining prompts and models in a sequential pipeline. It overlaps in purpose with the Accelerator's `pipeline` runtime — the `pipeline-executor` Lambda that chains multiple use cases in sequence, passing each step's output as context to the next.

The question was whether to adopt Prompt Flows as an alternative or additional pipeline runtime.

---

## Decision

**Do not adopt Bedrock Prompt Flows.** The existing `pipeline` runtime is retained as the sole multi-step chaining mechanism.

---

## Reasons

### 1. The pipeline-executor already solves the problem

The `pipeline-executor` Lambda chains use cases sequentially, passing outputs between steps. It is already built, tested, and integrated with the router's runtime strategy pattern. Adopting Prompt Flows would replace working code with a managed service that covers a strict subset of the same capability.

### 2. Prompt Flows lacks step-level hooks

The Accelerator's quality layer applies at every inference step: LLM-as-Judge scores each response, HITL escalation fires if the score falls below threshold, and per-step token costs are tracked. Prompt Flows does not expose step-level callbacks or webhooks, so these quality gates cannot be applied inside a flow. Switching to Prompt Flows would mean losing judge scoring, HITL escalation, and cost tracking on intermediate pipeline steps — accepting lower quality guarantees in exchange for managed orchestration.

### 3. No incremental benefit for the target audience

The primary benefit of Prompt Flows is a visual, no-code editor in the AWS Console for non-developers. The Accelerator's audience is engineering teams deploying a governed AI platform. They have no need for the console editor and are comfortable with code. The trade-off of losing quality gates is not justified by a benefit the audience does not use.

### 4. Supporting both runtimes adds maintenance cost without payoff

Adding a `prompt-flows` runtime adapter would require:
- A new runtime entry in the router strategy pattern
- A different invocation model (Prompt Flows returns a flow execution ID, not a direct response)
- Parallel code paths for a feature that does less than the existing implementation

The cognitive overhead and surface area added does not deliver proportionate value.

---

## Alternatives Considered

### A: Replace pipeline-executor with Prompt Flows

Rejected. Prompt Flows cannot host step-level judge scoring or HITL escalation. Quality guarantees would be lost on intermediate steps.

### B: Support both pipeline-executor and Prompt Flows as parallel runtimes

Rejected. Two runtimes for the same concept increases maintenance cost and creates confusion about which to use. The existing runtime is strictly more capable.

### C: Use Prompt Flows for simple chains, pipeline-executor for quality-gated chains

Rejected. Deciding which runtime to use at registration time based on whether quality gates are needed adds accidental complexity. All use cases in this platform should have consistent quality controls by default.

---

## Consequences

- The `pipeline` runtime and `pipeline-executor` Lambda remain the sole multi-step chaining mechanism.
- No Prompt Flows resources are provisioned.
- This decision should be **revisited** if Bedrock Prompt Flows adds step-level callback hooks or event-driven integration points that would allow the judge/HITL/cost-tracking layer to be applied inside a flow.

---

## Related

- [ADR-011: Step Functions for HITL Orchestration and Async Agent Execution](ADR-011-step-functions.md)
- [ADR-013: Pipeline Streaming Not Supported](ADR-013-pipeline-streaming-not-supported.md)
