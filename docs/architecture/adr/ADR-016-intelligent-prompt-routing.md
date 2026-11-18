# ADR-016: Bedrock Intelligent Prompt Routing

**Date:** 15-09-2026  
**Status:** Accepted  
**Deciders:** Platform Engineering  
**Requirement:** FR-24 in the [requirements](../../requirements.md)

---

## Context

Amazon Bedrock Intelligent Prompt Routing allows a single routing profile ARN to be used as a model identifier. Bedrock inspects each prompt at invocation time and routes it to the most appropriate foundation model in the profile — typically a cheaper or faster model for simpler queries and a more capable model for complex ones. The caller's code does not change; only the `modelId` value changes.

The question was whether to support routing profiles as a valid `bedrockModelId` value, and how this interacts with the platform's existing model failover mechanism (ADR-010).

---

## Decision

**Support Bedrock Intelligent Prompt Routing transparently.** A routing profile ARN is a valid value for `bedrockModelId`. No code path changes are required; Bedrock handles routing internally. The platform adds:

1. **`modelUsed` accuracy** — `invoke_model` and `invoke_model_stream` extract the actual invoked model from the `x-amzn-bedrock-invoked-model-id` HTTP response header and return it in `modelUsed`. Previously `modelUsed` reflected the requested model ID (or client-side failover model); now it reflects the model Bedrock actually ran.

2. **Routing observability** — when the header differs from the requested `model_id`, a `prompt_routing_resolved` log event and a `PromptRoutingResolved` CloudWatch metric are emitted. This makes routing activity visible without requiring a separate instrumentation layer.

---

## Interaction with ADR-010 (Model Failover)

ADR-010 defines a circuit breaker: when a model's same-day failure count exceeds `modelFailoverThreshold`, all requests are redirected to `fallbackModelId`. This counter is keyed on the model ID that failed.

**Update (18-11-2026):** ADR-010's amendment counts failures over the last 15 minutes instead of the day, for every model a request uses. Failures are still keyed on the router ARN, so what follows still holds.

When `bedrockModelId` is a routing profile ARN:

- **The failure counter keys on the routing profile ARN**, not the resolved foundation model. If the Bedrock routing service is unavailable, the ARN is what the call was made against, and that is the correct failure point to track.
- **`fallbackModelId` must be a direct model ID** (not another routing profile). If the routing service fails, the fallback bypasses routing entirely — that is the correct recovery: skip the router and invoke a known model directly.
- The circuit breaker behavior is otherwise unchanged.

---

## What changes in the code

`invoke_model` and `invoke_model_stream` in `src/services/shared/src/utils.py`:

```
invoked_model_id = (
    response.get("ResponseMetadata", {})
    .get("HTTPHeaders", {})
    .get("x-amzn-bedrock-invoked-model-id", effective_model)
)
```

`modelUsed` in the return value is set to `invoked_model_id` instead of `effective_model`. When no routing header is present (direct model invocation, or the header is absent), `invoked_model_id` falls back to `effective_model`, so callers that don't use routing are unaffected.

---

## Alternatives Considered

### A: Require a separate `routingProfileId` config key

Rejected. Routing profiles are valid Bedrock model identifiers and work identically via the Converse API. Introducing a separate config key would add indirection and require a new code path in the router. Using it as `bedrockModelId` is cleaner and mirrors how AWS documents the feature.

### B: Add a dedicated routing runtime

Rejected. Routing is a Bedrock-managed feature that operates transparently at the invocation layer. Adding a `routing` runtime in the strategy pattern would conflate transport-level behavior (model selection) with use-case logic (what the agent does). The routing decision belongs in the infrastructure config, not in the runtime selector.

### C: Track the resolved model in the failure counter

Rejected. If the routing profile ARN is broken or unavailable, keying the counter on the resolved model would give the circuit breaker the wrong signal. The platform configured the routing profile ARN as the primary; that is the thing that failed.

---

## Consequences

- Deployers can set `bedrockModelId` to a routing profile (prompt router) ARN (e.g. `arn:aws:bedrock:eu-west-1:123456789012:prompt-router/abc123example`) and the platform routes transparently.
- `fallbackModelId` must always be a direct foundation model ID when using a routing profile as `bedrockModelId`.
- `modelUsed` in API responses now reflects the model Bedrock actually ran, which may differ from `bedrockModelId` when routing is active.
- Audit log entries and token cost attribution reflect the resolved model, giving accurate per-model cost visibility.
- The `PromptRoutingResolved` CloudWatch metric allows operators to observe how often routing selects a model other than the default.

### Update 30-09-2026: model support

AWS's list of models supported by prompt routing has not kept up with new releases. Every Claude model on it has since been retired, and the model cards for Claude Haiku 4.5, Sonnet 4.6 and Sonnet 5.5 list prompt routing as not supported — so the Accelerator's default models can't be used in a router. In eu-west-1 the only supported pair still available is Amazon Nova Lite + Nova Pro, through their EU inference profiles. The decision above still stands: routing remains an opt-in config value, and the guide now shows the Nova pair and says to check model support first. IAM for routers (`prompt-router/*`, `default-prompt-router/*`) was added to `bedrockModelResources()` at the same time.

### Model family constraint

All models in a routing profile must be from the same model family. Bedrock rejects cross-family profiles (e.g. Claude + Llama) at the CloudFormation resource creation level — the CDK deploy fails before any runtime is involved. The Accelerator adds no additional validation; the deploy-time failure is the correct enforcement point.

### Runtime scope

Routing applies only to runtimes that invoke Bedrock through `invoke_model` / `invoke_model_stream` in `utils.py`:

| Runtime | Routing supported? | Notes |
|---|---|---|
| `simple-rag` | ✅ Yes | Fully supported — `modelUsed` is propagated to the audit log |
| `pipeline` | ✅ Yes | Each pipeline step is a `simple-rag` invocation; orchestrator audit log records the resolved model |
| `bedrock-agent` | ✗ Not applicable | The model is configured on the Bedrock Agent resource itself, not via `bedrockModelId` |
| `strands` | ✗ Not applicable | The Strands SDK drives its own Bedrock invocations inside the AgentCore container; `invoke_model` is not in the call path |

---

## Related

- [ADR-010: Automatic Model Failover](ADR-010-model-failover.md) — circuit breaker and failure counter design
