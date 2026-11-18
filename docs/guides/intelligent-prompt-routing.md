# Intelligent Prompt Routing

Bedrock Intelligent Prompt Routing lets you set a prompt router ARN as your `bedrockModelId`. (The Accelerator's docs and code call this a *routing profile*; AWS calls it a *prompt router*.) Bedrock inspects each prompt at invocation time and routes it to the most appropriate model in the router — typically a faster, cheaper model for simple queries and a more capable model for complex ones. Your code and config stay the same; only the ARN value changes.

For the architectural rationale and the interaction with model failover (ADR-010), see [ADR-016](../architecture/adr/ADR-016-intelligent-prompt-routing.md).

---

## Check model support first

Prompt routing only works with the models AWS lists as supported, and that list moves more slowly than new model releases. **As of 30-09-2026:**

- **No current Claude model supports prompt routing.** The Claude models on the supported list (Claude 3 Haiku, 3.5 Haiku, 3.5 Sonnet) have all been retired, and the model cards for Claude Haiku 4.5, Sonnet 4.6 and Sonnet 5.5 list Intelligent Prompt Routing as not supported. The Accelerator's default models can't be used in a router.
- **In eu-west-1 the only supported pair still available is Amazon Nova Lite + Nova Pro**, through their EU cross-Region inference profiles.
- The supported Meta Llama models are only available in US Regions.

Check the [supported models table](https://docs.aws.amazon.com/bedrock/latest/userguide/prompt-routing.html#prompt-routing-support) and the model's lifecycle status before building a router — see [Model lifecycle](../runbooks/bedrock-model-access.md#model-lifecycle--models-are-retired-over-time). A router whose models are retired fails on every call.

---

## Constraints

**All models in a router must be from the same model family,** and the console requires exactly two. Bedrock doesn't route between families — a router mixing Nova and Llama models is rejected when CloudFormation creates it. Valid combinations are Nova-to-Nova (Lite ↔ Pro) or Llama-to-Llama.

The Accelerator does not add its own validation for this — the CDK deploy fails immediately if the combination is invalid, which is the right place to catch it. There is no runtime impact.

Prompt routing is optimised for English prompts only.

---

## Prerequisites

- Accelerator deployed ([deployment guide](deployment.md))
- Both router models available in your account and Region (see [Bedrock Model Access](../runbooks/bedrock-model-access.md))
- A router created in CDK (steps below)

IAM is already in place: the stacks' Bedrock permissions include `prompt-router/*` and `default-prompt-router/*` (see `src/infra/lib/bedrock-iam.ts`).

**Runtime scope:** routing applies to the `simple-rag` and `pipeline` runtimes only. `strands` manages its own model selection and are unaffected by this setting.

---

## Step 1 — Create a router in CDK

Add a `CfnIntelligentPromptRouter` to the orchestration stack. The router is a global infrastructure resource — it belongs alongside the other Bedrock config in `src/infra/lib/stacks/orchestration.ts`.

```typescript
import * as bedrock from "aws-cdk-lib/aws-bedrock";

// In OrchestrationStack constructor, after the existing sharedEnv block.
// Nova Lite and Nova Pro are only callable from eu-west-1 through their EU
// cross-Region inference profiles, so the router targets the profile ARNs.
const novaProfile = (id: string) =>
  `arn:aws:bedrock:${this.region}:${this.account}:inference-profile/${id}`;

const promptRouter = new bedrock.CfnIntelligentPromptRouter(
  this, "PromptRouter", {
    promptRouterName: "genai-accelerator-prompt-router",
    description:      "Routes prompts between Nova Lite and Nova Pro",
    // Both models must be from the same family — mixing Nova and Llama is
    // rejected by Bedrock at deploy time.
    models: [
      { modelArn: novaProfile("eu.amazon.nova-pro-v1:0") },
      { modelArn: novaProfile("eu.amazon.nova-lite-v1:0") },
    ],
    // The fallback is the baseline: the router only switches to the other model
    // when it predicts a better response by at least responseQualityDifference.
    fallbackModel: { modelArn: novaProfile("eu.amazon.nova-lite-v1:0") },
    routingCriteria: {
      // 0–1: how much better the other model's predicted response must be
      // before routing away from the fallback. Lower = uses Nova Pro more often.
      responseQualityDifference: 0.5,
    },
    tags: Object.entries(props.tags).map(([k, v]) => ({ key: k, value: v })),
  }
);
```

The construct exposes the ARN as `promptRouter.attrPromptRouterArn`. Pass it into `sharedEnv` (or use it directly as the `BEDROCK_MODEL_ID` value) so it reaches the Lambda environment:

```typescript
// In the sharedEnv block — replace the existing BEDROCK_MODEL_ID line:
BEDROCK_MODEL_ID: promptRouter.attrPromptRouterArn,
```

**Alternative — console:** if you prefer to create the router manually, open the Bedrock console → **Prompt routers**, configure the two models, fallback and quality threshold, then copy the resulting router ARN into `bedrockModelId` in `env.dev.json`.

---

## Step 2 — Set the fallback model

`fallbackModelId` must be a **model or inference profile ID**, not another router ARN. If the routing service itself becomes unavailable, requests are switched to `fallbackModelId` to bypass routing entirely — a router ARN would fail in exactly the same way.

The fallback doesn't have to be from the router's model family. The default Claude Haiku 4.5 profile works:

```json
{
  "fallbackModelId": "eu.anthropic.claude-haiku-4-5-20251001-v1:0"
}
```

`bedrockModelId` doesn't need to be set in `env.dev.json` when using the CDK approach — the router ARN is wired directly from `promptRouter.attrPromptRouterArn` into `BEDROCK_MODEL_ID` in the stack (see Step 1). If you created the router via the console instead, set `bedrockModelId` to the router ARN here.

---

## Step 3 — Redeploy

```bash
cd src/infra && npx cdk deploy GenaiAcceleratorOrchestration-dev --context env=dev
```

Only the orchestration stack needs redeploying — `BEDROCK_MODEL_ID` flows into all Lambda environment variables via `sharedEnv`.

---

## Step 4 — Verify it is working

### Check the CloudWatch metric

After a few queries, open CloudWatch → **Metrics** → `GenAIAccelerator` namespace and look for `PromptRoutingResolved`. This metric increments each time Bedrock resolves the router to a model other than the ARN you configured (i.e. every successful routed call).

If `PromptRoutingResolved` stays at zero, Bedrock is returning the router ARN itself as the invoked model ID — check that the router ARN is correct and that the router is active in the console.

### Check the logs

Each routed invocation emits a structured log event (values are illustrative):

```json
{
  "message": "prompt_routing_resolved",
  "requested": "arn:aws:bedrock:eu-west-1:123456789012:prompt-router/abc123example",
  "invoked": "amazon.nova-lite-v1:0"
}
```

Search for `prompt_routing_resolved` in the `genai-accelerator-runtime-router` log group in CloudWatch Logs Insights:

```
fields @timestamp, requested, invoked
| filter message = "prompt_routing_resolved"
| sort @timestamp desc
| limit 50
```

### Check the audit log

The `genai-accelerator-metrics` DynamoDB table records `modelId` per request. When routing is active, `modelId` shows the resolved model (e.g. Nova Lite), not the router ARN. This gives accurate per-model cost attribution in the audit trail.

---

## Circuit breaker behaviour

Failures are counted against the router ARN, not the resolved model. If the routing service fails `modelFailoverThreshold` times in 15 minutes, requests call `fallbackModelId` first, skipping the router, until the failures stop.

Failures are counted in 5-minute slots. To see the router's failures in the last 15 minutes:

```bash
ROUTER_ARN="arn:aws:bedrock:eu-west-1:123456789012:prompt-router/abc123example"
SLOT=$(( $(date +%s) / 300 ))
for s in $SLOT $((SLOT - 1)) $((SLOT - 2)); do
  aws dynamodb get-item \
    --table-name genai-accelerator-cost-budgets \
    --key "{\"budgetKey\": {\"S\": \"model-failure:${ROUTER_ARN}:$s\"}}" \
    --query "Item.failureCount.N" --output text
done
```

See [Circuit Breaker and Failover](../runbooks/circuit-breaker-failover.md).

**With `allowedModelIds` set,** list the router's ARN and every model it routes to: IAM then grants only the listed models, and a call the router sends to a model that isn't listed fails with `AccessDeniedException`.

---

## Reverting to a direct model

Remove the `CfnIntelligentPromptRouter` construct from `orchestration.ts` and restore `BEDROCK_MODEL_ID` in `sharedEnv` to read from config:

```typescript
BEDROCK_MODEL_ID: props.config.bedrockModelId,
```

Then redeploy the orchestration stack. CDK will delete the router and the Lambdas will revert to using the model or profile ID from `env.dev.json`.
