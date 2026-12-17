# ADR-017: Default Models via EU Cross-Region Inference Profiles

**Date:** 30 Sep 2026  
**Status:** Accepted  
**Deciders:** Platform Engineering  
**Requirement:** NFR-12 in the [requirements](../../requirements.md)

> **Superseded in part.** The platform no longer has default models: since 17 Dec 2026 the deployer sets all four in `env.<env>.json`, and synth fails until they do ([ADR-028](ADR-028-no-default-models.md)). The preference for EU inference profiles below still holds for the models the docs and `env.ci.json` use as examples.

---

## Context

The default models in `env.example.json` were Claude 3.5 Sonnet v2 (`bedrockModelId`), Claude 3 Haiku (`judgeModelId`) and Claude 3.5 Haiku (`fallbackModelId`). By September 2026 Bedrock had retired the Claude 3 generation: Claude 3 Haiku reached end-of-life on 10 September 2026, so every judge call on a default deployment failed.

Replacing them raised two things the old defaults had hidden:

1. **Current Claude models can't be called by bare model ID from eu-west-1.** Claude Sonnet 4.6, Haiku 4.5 and Sonnet 5.5 must be called through a cross-Region inference profile. A profile routes each request to one of several Regions, so the model that serves it may not be in the deployment Region.
2. **Profiles differ in where data goes.** An `eu.` profile processes requests only in EU Regions. A `global.` profile can process them in any Region worldwide. The newest Sonnet (5.5) has only a `global.` profile.

The Accelerator is aimed at enterprise deployments on an existing Landing Zone, with eu-west-1 as the example Region. For those customers, keeping prompts and retrieved documents in the EU matters more than running the newest model.

---

## Decision

**Default to EU cross-Region inference profiles, and prefer data residency over the newest model.**

| Config field | Default |
|---|---|
| `bedrockModelId` | `eu.anthropic.claude-sonnet-4-6` |
| `embeddingModelId` | `amazon.titan-embed-text-v2:0` (unchanged — callable in-Region) |
| `fallbackModelId` | `eu.anthropic.claude-haiku-4-5-20251001-v1:0` |
| `judgeModelId` | `eu.anthropic.claude-haiku-4-5-20251001-v1:0` |

The same profile IDs are used for the hard-coded fallbacks in handlers and CDK constructs, so a missing environment variable can't reintroduce a retired model.

IAM for Bedrock invocation moves to one helper, `bedrockModelResources()` in `src/infra/lib/bedrock-iam.ts`. It grants the inference profile ARN, the foundation model in every destination Region (`arn:aws:bedrock:*::foundation-model/*`), the Region-less model ARN used by `global.` profiles, and prompt routers. The previous policies were scoped to `arn:aws:bedrock:${region}::foundation-model/*`, which denies profile calls.

---

## Alternatives Considered

### A: Claude Sonnet 5.5 via the global profile

Rejected as the default. Sonnet 5.5 is newer, cheaper per task and supported for longer (end-of-life no sooner than September 2027, against February 2027 for Sonnet 4.6). But from eu-west-1 it is only available through `global.anthropic.claude-sonnet-5-5`, which can process requests outside the EU. Deployers without residency constraints can opt in by setting `bedrockModelId`; the IAM helper already covers `global.` profiles.

### B: Bare model IDs, deploying to a Region with in-Region support

Rejected. Most current Claude models aren't offered in-Region at all; where they are (e.g. Sonnet 4.6 in eu-west-2), tying the Accelerator's defaults to one Region would break the example config for everyone else.

### C: Keep IAM scoped to named models

Rejected. Scoping `foundation-model` ARNs to the configured model IDs would need updating every time a model is retired, and profile calls still need every destination Region. Model choice is governed by config and by SCPs on `bedrock:InvokeModel`, which are the documented way to restrict models.

---

## Consequences

- Default deployments process inference only in EU Regions (Frankfurt, Stockholm, Milan, Spain, Ireland, Paris for eu-west-1 as the source Region).
- The IAM policies allow invoking any foundation model through any profile or Region. Organisations that need to restrict models should use an SCP or permission boundary that denies `bedrock:InvokeModel*` on unwanted model ARNs.
- The Bedrock Agent example (`BedrockAgentUseCase`) also defaults to `eu.anthropic.claude-sonnet-4-6`; its role gets `bedrock:GetInferenceProfile` as well.
- **Model retirement is now an operational task.** Defaults were checked on 30 Sep 2026, but Bedrock will retire these models too. The checks and the replacement checklist are in [Bedrock Model Access](../../runbooks/bedrock-model-access.md#model-lifecycle--models-are-retired-over-time). Claude Haiku 4.5 is the closest to retirement (end-of-life no sooner than 16 October 2026) and is the only current Haiku.
- No current Claude model supports Intelligent Prompt Routing (see the 30 Sep 2026 update in [ADR-016](ADR-016-intelligent-prompt-routing.md)).

---

## Updates

- **Update (11 Nov 2026):** model retirement is no longer only a manual check. A daily `model-lifecycle` Lambda in the Observability stack checks every model the deployment uses, from the model settings and any use case's own model, against Bedrock's lifecycle API, following each inference profile to its models in every Region it uses. It emails the alert topic when a model turns Legacy, at set points before its end of life and every day of the last week, and a `models-retiring` alarm fires the first day any model has a problem ([Retirement alerts](../../runbooks/bedrock-model-access.md#retirement-alerts)). The manual checks stay in the runbook for choosing a replacement. The Haiku 4.5 end-of-life floor above (16 October 2026) has passed: on 11 Nov 2026 Bedrock listed Haiku 4.5 as Active with no end-of-life date, and the daily check now watches it.
- **Update (17 Dec 2026):** the models above are no longer defaults. `env.example.json` has placeholders, no setting falls back to another model and no code falls back to a model ID, so each deployment chooses its own ([ADR-028](ADR-028-no-default-models.md)). The docs and `env.ci.json` keep them as examples.

---

## Related

- [ADR-010: Automatic Model Failover](ADR-010-model-failover.md) — `fallbackModelId` must also be an Active model
- [ADR-016: Bedrock Intelligent Prompt Routing](ADR-016-intelligent-prompt-routing.md)
- [Bedrock Model Access runbook](../../runbooks/bedrock-model-access.md)
