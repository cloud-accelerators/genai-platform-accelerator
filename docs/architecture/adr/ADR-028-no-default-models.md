# ADR-028: No Default Models

**Date:** 17 Dec 2026  
**Status:** Accepted  
**Deciders:** Platform Engineering  
**Requirement:** FR-22 and FR-37 in the [requirements](../../requirements.md)

---

## Context

[ADR-017](ADR-017-eu-inference-profiles.md) chose the platform's default models: Claude Sonnet 4.6 to answer and Claude Haiku 4.5 to judge, through EU inference profiles. They reached a deployment in three ways:

1. **The example config** set them, so a copied `env.example.json` deployed them without anyone choosing.
2. **Chains in the config:** left out, `fallbackModelId` became `judgeModelId`, and `judgeFallbackModelId` became `bedrockModelId`. Synth never checked that `bedrockModelId` and `judgeModelId` were set at all.
3. **Hard-coded IDs in code:** the judge Lambda, the research assistant example and the `AcceleratorPrompt` construct fell back to Sonnet or Haiku when a setting was missing, and the circuit breaker filled a missing fallback with another of the deployment's models.

Each of these hides a choice that belongs to the deployer:

- **Models cost money.** The model is the biggest part of what a question costs ([running costs](../../running-costs.md)), and a deployer should pick it knowing that.
- **Bedrock retires models on its own schedule.** A default nobody chose is a default nobody watches: Claude 3 Haiku's end of life broke the default judge in September 2026 (ADR-017).
- **A Landing Zone may not allow a model.** Service control policies, data residency rules or an approved list may rule a model out, and a hidden default fails only when it's first called.
- **A fallback that quietly becomes another model** isn't a fallback the deployer planned. A deployment whose judge falls back to the answer model, unasked, pays Sonnet prices for judging during an incident.

---

## Decision

**The platform has no default models. The deployer sets all four, and synth fails until they do.**

- `bedrockModelId`, `fallbackModelId`, `judgeModelId` and `judgeFallbackModelId` are required. `loadConfig` stops with one message naming each one that's missing, empty or not a model ID.
- No model stands in for another: the fallback chains are gone, and each Lambda reads each model from its own environment variable, with no fallback to another variable or to a model ID.
- `env.example.json` has a placeholder for each model and for `allowedModelIds`, which synth refuses, so every deployment chooses its models.
- `AcceleratorPrompt` takes its `modelId`, the model for trying the prompt in the Bedrock console, from the caller.

ADR-017's preference for data residency stands for the examples: the docs and `env.ci.json` use EU inference profiles, and `embeddingModelId`, `rerankModelId` and `knowledgeBaseParsingModelId` are unchanged.

---

## Consequences

**Positive**

- Every deployment's models are a decision its deployer made, recorded in its config, and the daily model check watches models someone knows about.
- A missing model fails at synth, with the setting named, instead of at a request or by quietly calling another model.

**Negative**

- Getting started has one more step: choosing four models. The getting-started guide and configuration reference suggest models, but the deployer has to fill them in.
- A deployment whose config left out `fallbackModelId` or `judgeFallbackModelId` fails synth until it sets them, to the model it was already using if nothing should change.

**Not decided here**

- Which models suit which use cases. The docs suggest a larger model to answer and a smaller one to judge, as examples only.

---

## Related

- [ADR-010: Automatic Model Failover](ADR-010-model-failover.md)
- [ADR-017: Default Models via EU Cross-Region Inference Profiles](ADR-017-eu-inference-profiles.md): superseded in part by this record
- [Configuration: Models](../../configuration.md#models)
