# ADR-016: Bedrock Intelligent Prompt Routing

**Date:** 15 Sep 2026  
**Status:** Accepted  
**Deciders:** Platform Engineering  
**Requirement:** FR-24 in the [requirements](../../requirements.md)

> **Superseded in part.** The original decision below (a router ARN as `bedrockModelId`, the routed model read from a response header, the `PromptRoutingResolved` metric) no longer holds. Routers are now defined in `promptRouters` and chosen per `simple-rag` use case, the routed model comes from the Converse trace, and `PromptRouterCalls` replaces the metric: see the updates of 21 Nov 2026 and 23 Nov 2026 at the end.

> **Updated 20 Dec 2026.** The platform no longer has default models: since 17 Dec 2026 the deployer sets all four in `env.<env>.json`, and synth fails until they do ([ADR-028](ADR-028-no-default-models.md)). Where an update below says "the Accelerator's default models", read Claude Sonnet 4.6 and Haiku 4.5, the models the docs use as examples. A router's `defaultModelId` is unaffected: it's the router's own baseline model, set in `promptRouters`.

---

## Context

Amazon Bedrock Intelligent Prompt Routing allows a single routing profile ARN to be used as a model identifier. Bedrock inspects each prompt at invocation time and routes it to the most appropriate foundation model in the profile — typically a cheaper or faster model for simpler queries and a more capable model for complex ones. The caller's code does not change; only the `modelId` value changes.

The question was whether to support routing profiles as a valid `bedrockModelId` value, and how this interacts with the platform's existing model failover mechanism (ADR-010).

---

## Decision

**Support Bedrock Intelligent Prompt Routing transparently.** A routing profile ARN is a valid value for `bedrockModelId`. No code path changes are required; Bedrock handles routing internally. The platform adds:

1. **`modelUsed` accuracy** — `invoke_model` and `invoke_model_stream` extract the actual invoked model from the `x-amzn-bedrock-invoked-model-id` HTTP response header and return it in `modelUsed`. Previously `modelUsed` reflected the requested model ID (or client-side failover model); now it reflects the model Bedrock actually ran.

2. **Routing observability** — when the header differs from the requested `model_id`, a `prompt_routing_resolved` log event and a `PromptRoutingResolved` CloudWatch metric are emitted. This makes routing activity visible without requiring a separate instrumentation layer.

**Narrowed 21 Nov 2026:** a router is now only ever the `modelId` of a `simple-rag` use case, never `bedrockModelId`. See [the update below](#update-21 Nov 2026-routers-defined-in-configuration).

---

## Interaction with ADR-010 (Model Failover)

ADR-010 defines a circuit breaker: when a model's same-day failure count exceeds `modelFailoverThreshold`, all requests are redirected to `fallbackModelId`. This counter is keyed on the model ID that failed.

**Update (18 Nov 2026):** ADR-010's amendment counts failures over the last 15 minutes instead of the day, for every model a request uses. Failures are still keyed on the router ARN, so what follows still holds.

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

- Deployers can set `bedrockModelId` to a routing profile (prompt router) ARN (e.g. `arn:aws:bedrock:eu-west-1:123456789012:prompt-router/abc123example`) and the platform routes transparently. (Withdrawn 21 Nov 2026: routers are chosen per `simple-rag` use case only.)
- `fallbackModelId` must always be a direct foundation model ID when using a routing profile as `bedrockModelId`.
- `modelUsed` in API responses now reflects the model Bedrock actually ran, which may differ from `bedrockModelId` when routing is active.
- Audit log entries and token cost attribution reflect the resolved model, giving accurate per-model cost visibility.
- The `PromptRoutingResolved` CloudWatch metric allows operators to observe how often routing selects a model other than the default.

### Update 30 Sep 2026: model support

AWS's list of models supported by prompt routing has not kept up with new releases. Every Claude model on it has since been retired, and the model cards for Claude Haiku 4.5, Sonnet 4.6 and Sonnet 5.5 list prompt routing as not supported — so the Accelerator's default models can't be used in a router. In eu-west-1 the only supported pair still available is Amazon Nova Lite + Nova Pro, through their EU inference profiles. The decision above still stands: routing remains an opt-in config value, and the guide now shows the Nova pair and says to check model support first. IAM for routers (`prompt-router/*`, `default-prompt-router/*`) was added to `bedrockModelResources()` at the same time.

### Model family constraint

All models in a routing profile must be from the same model family. Bedrock rejects cross-family profiles (e.g. Claude + Llama) at the CloudFormation resource creation level — the CDK deploy fails before any runtime is involved. The Accelerator adds no additional validation; the deploy-time failure is the correct enforcement point. (The 21 Nov 2026 update below adds a synth check for routers defined in configuration.)

### Runtime scope

Routing applies only to runtimes that invoke Bedrock through `invoke_model` / `invoke_model_stream` in `utils.py`:

| Runtime | Routing supported? | Notes |
|---|---|---|
| `managed-agent` | ✗ Not applicable | The AgentCore Harness runs its own agent loop and model calls ([ADR-024](ADR-024-managed-agent-runtime.md)) |
| `pipeline` | ✅ Yes | Each pipeline step is a `simple-rag` invocation; orchestrator audit log records the resolved model |
| `simple-rag` | ✅ Yes | Fully supported — `modelUsed` is propagated to the audit log |
| `strands` | ✗ Not applicable | The Strands SDK drives its own Bedrock invocations inside the AgentCore container; `invoke_model` is not in the call path |

The `bedrock-agent` runtime that was in this table was removed ([ADR-020](ADR-020-bedrock-agent-runtime-legacy.md)).

### Update 21 Nov 2026: routers defined in configuration

**Status of this update:** built 23 Nov 2026; see the update below for what dev showed and what changed from this plan.

Setting a router today means building it by hand (CDK or the console) and pasting its ARN in as a model. Nothing stops a router being chosen for a runtime that ignores it, as a fallback model or as the judge, and an operator can't take it out of use quickly. The decisions below make a router something a deployment switches on deliberately and administrators choose per use case.

**Configuration.** An optional `promptRouters` map in `env.<env>.json` holds up to three routers, keyed by a name (lowercase letters, numbers and hyphens). With none, nothing changes. Each router is one of:

- **Created by the platform:** `defaultModelId` and `alternateModelId` (two models of the same family) and `responseQualityDifference` (a percentage, 0–100 in steps of 5; this said 0–1 until dev showed otherwise).
- **Brought by ARN:** `arn` of a router that already exists in the deployment's account and Region, including AWS's ready-made `default-prompt-router/…` routers.

Either kind may also set `fallbackModelId` (see below).

```json
"promptRouters": {
  "nova-saver": {
    "defaultModelId": "eu.amazon.nova-lite-v1:0",
    "alternateModelId": "eu.amazon.nova-pro-v1:0",
    "responseQualityDifference": 70,
    "fallbackModelId": "eu.amazon.nova-lite-v1:0"
  },
  "existing": { "arn": "arn:aws:bedrock:eu-west-1:123456789012:prompt-router/abc" }
}
```

**Naming.** AWS calls the router's baseline model its `fallbackModel` (its API describes it as "the default model to use when the routing criteria is not met") and both models together `models`. The Accelerator calls them `defaultModelId` and `alternateModelId`, so "fallback" keeps one meaning everywhere: `fallbackModelId`, the plain model the platform calls when the main model fails. Primary/secondary was rejected because the docs already call `bedrockModelId` the primary model, and "secondary" reads as failover.

**Where routers are used.**

- A router is never the default. `bedrockModelId` and `fallbackModelId` stay plain models, and a use case uses a router only when an administrator chooses it. The reasons:
  - `bedrockModelId` is also the model of the runtimes that ignore routers (`strands`, `managed-agent`) and of evaluation, which need a model they can call directly.
  - A router as the default would move every use case without its own model onto the router's model family, today Nova, without anyone choosing it.
  - A router the platform creates has no ARN until Foundation deploys, so it can't be written into `env.<env>.json`. Naming it (below) solves that for use cases, but the default stays a plain model for the first two reasons.
  - A fallback exists for when the router fails, so it must skip routing.
- These rules apply from this update, before the build: the docs offer a router only as a `simple-rag` use case's `modelId`, and no longer describe setting `bedrockModelId` to a router ARN. Until the checks below are built, the registry and synth don't enforce them, and a router ARN that doesn't exist fails only when a question is asked.
- Use cases save `prompt-router:<name>`, not the ARN, and the platform looks up the ARN at runtime, so a router that's replaced (and gets a new ARN) doesn't break them.
- The registry and admin console offer a router only as the `modelId` of a `simple-rag` use case, which includes one used as a pipeline step. It's refused as `fallbackModelId`, `judgeModelId`, `judgeFallbackModelId` and `bedrockModelId`, for an unknown name, and when a use case on a router changes to another runtime. A raw router ARN as a model is refused from now on, a breaking change noted in the changelog: no current Claude model supports routing, so it's unlikely to be in use.
- A use case with a Prompt Management prompt that names a model still uses the use case's model, the router.

**Fallback.** A use case on a router keeps a plain `fallbackModelId`: its own, else its router's `fallbackModelId`, else the deployment's. Model failover (ADR-010) works as above, counting failures against the router.

**Allowed models and narrowing.** At synth, each router's `prompt-router:<name>` and both its models are added to `allowedModelIds` (when it's set) and to IAM. The AppConfig copy can narrow them like any model: taking `prompt-router:<name>`, or either of the router's models, off the list switches that router off, and its use cases fall back as for a model no longer allowed. Without the second rule a model "taken out of use" would still be called through the router. AppConfig can't add or change routers: what can be called stays fixed at deploy time.

**Retirement.** The daily model check already follows routers to their models. It also names the router and the use cases on it, and starts alerting earlier than for a single model, because a retired model breaks every call through the router. At end of life, or when a router is removed from the configuration, only that router's use cases fall back, with a warning.

**Checks, and where each runs.**

| Problem | Caught by |
|---|---|
| A model not on the Accelerator's list of models known to support routing, or a Region or partition without prompt routing | Synth warns (AWS's list changes faster than the code) |
| A pair AWS doesn't support for routing, or a model not offered in the Region | Deploy fails when the router is created |
| A router model turning Legacy or nearing end of life | The daily model check |
| An `arn` router that doesn't exist | Saving a use case on it, and the daily model check |
| More than three routers, a duplicate or invalid name, both or neither of the model pair and `arn`, a missing or repeated model, models of different families, `responseQualityDifference` not 0–100 in steps of 5, an `arn` that isn't a prompt router in the account and Region, a router as `fallbackModelId` | Synth fails |

**Observability.** `PromptRoutingResolved` counts every routed call, so it says little. A metric with the router and the model that answered as dimensions shows the split between the two models, with a dashboard widget.

**Example.** When at least one router is configured, the optional UseCases stack also registers a `simple-rag` example use case on the first router.

**Rejected alternatives.** One router per deployment (two routers with the same pair and different `responseQualityDifference` serve cost-sensitive and quality-sensitive use cases); any number of routers (each adds alerts, IAM and console entries); letting AppConfig add routers (IAM must stay fixed at deploy time).

**To confirm in dev before building.**

1. Whether `defaultModelId` must also be in AWS's `models` list. AWS's console asks for exactly two models, its API for at least one, and its CLI example puts one model in `models` and the other in `fallbackModel`.
2. Whether changing a router's models replaces it. Assume it does: name the router with a short hash of its settings so a replacement doesn't clash, and pass the name-to-ARN map through AppConfig or SSM rather than a CloudFormation export, which can't change while another stack uses it.
3. That routers work with ConverseStream, which `simple-rag` uses to stream.
4. That a use case's guardrail still applies through a router.
5. That a use case's inference settings, such as `maxTokens`, are valid for both of a router's models.

Routers are created in the Foundation stack, with the other shared resources.

---

### Update 23 Nov 2026: what dev showed, and what was built

The five questions above were checked in eu-west-1 with the CLI, against AWS's Nova router and short-lived test routers:

1. **The default model must be in `models`.** Bedrock refuses a router whose `fallbackModel` isn't also in `models` ("The fallback model is not present in the list of models for routing"). The platform sends both models in `models` and `defaultModelId` as `fallbackModel`, as AWS's own routers do.
2. **Every setting replaces the router.** In CloudFormation's `AWS::Bedrock::IntelligentPromptRouter`, the models, `fallbackModel`, routing criteria, name and description are all create-only; only tags update. The router's name carries a hash of its settings, and its name-to-ARN map is in an SSM parameter (`/<appName>-prompt-routers`) the Lambdas read at runtime, cached for five minutes, rather than a CloudFormation export.
3. **ConverseStream works** through a router, and routes between both models. The model that answered is in the response's `trace.promptRouter.invokedModelId` (the stream's `metadata` event), not in a response header as the code had assumed, so `modelUsed` and the old `PromptRoutingResolved` metric only ever showed failover. The routed model is now read from the trace.
4. **A use case's guardrail applies** through a router, on Converse and ConverseStream.
5. **Inference settings pass through:** `maxTokens` of 10,000, `temperature` and `topP` were accepted for the Nova pair, whose two models have the same limits. A pair with different limits would need settings valid for both.

Also found:

- **`responseQualityDifference` is a percentage**, 0–100 in steps of 5: Bedrock refuses 0.5 ("must be a value multiple of 5") and 105. The decisions above said 0–1, and are corrected.
- **Bedrock refuses a pair from different providers** ("is from a different provider than the other models"), and **refuses Claude Haiku 4.5 with Sonnet 4.6** ("Routing is not supported for the specified model identifier"). In eu-west-1 the usable pair is Nova Lite and Nova Pro v1, through their EU profiles; prompt routing isn't offered in eu-west-2 at all.
- **A router's models are inference-profile ARNs** in Bedrock's answers, which the daily model check didn't follow (it assumed foundation-model ARNs), and it didn't check the router's default model. Both are fixed.
- **Price:** $1.00 per 1,000 routed requests on top of the model's tokens, per the Bedrock pricing page (Intelligent Prompt Routing), checked 23 Nov 2026. Nothing says creating or keeping a router costs anything.

What was built differs from the plan in these ways:

- **A router given by `arn`:** Foundation reads its models with `GetPromptRouter` when it deploys, so a router that doesn't exist fails the deploy, earlier than the registry and daily check planned above. Its models can't be added to `allowedModelIds` and IAM at synth, since they aren't known then: with `allowedModelIds` set, the deployer lists them, synth warns, and the registry refuses a use case on the router while either isn't allowed.
- **IAM for a created router** grants `prompt-router/*` in the deployment's account and Region, since its ARN isn't known at synth in the stacks that call it; its models are still listed, so with `allowedModelIds` set IAM grants only them for the calls the router makes.
- **Removed or switched-off routers:** the use case answers with its own fallback model, else the deployment's model, never with the removed router's fallback, and its saved `modelId` is kept, so it routes again if the router comes back. `UseCaseModelNotAllowed`, which also counts a use case whose own model isn't allowed, now has an alarm (`<appName>-use-case-model-not-allowed`) and is counted in the platform-wide series whatever dimensions the caller adds; the daily model check emails the use cases and why; the admin console flags them.
- **Retirement:** a router is also reminded about 270 days before end of life, against 180 for a single model, because replacing it needs a config change and a deploy, and Bedrock may not offer a newer pair. The day a model turns Legacy is emailed whatever the days left, so the first warning comes when AWS publishes the date.
- **Metric:** `PromptRoutingResolved` is replaced by `PromptRouterCalls`, with `PromptRouter` and `InvokedModel` dimensions, graphed on the platform-health dashboard when routers are defined.

The [Intelligent Prompt Routing guide](../../guides/intelligent-prompt-routing.md) has the steps and the table of which check catches what.

---

## Related

- [ADR-010: Automatic Model Failover](ADR-010-model-failover.md) — circuit breaker and failure counter design
