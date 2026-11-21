# Intelligent Prompt Routing

Bedrock Intelligent Prompt Routing lets a use case's model be a prompt router instead of a single model. (Older parts of the Accelerator's docs and code call this a *routing profile*; AWS calls it a *prompt router*.) A router holds two models of the same family. Bedrock looks at each prompt when it's called and sends it to one of them: usually the cheaper model for simple questions and the stronger one for harder ones. The use case's code and settings stay the same; only its model changes.

For the reasoning and how routing works with model failover, see [ADR-016](../architecture/adr/ADR-016-intelligent-prompt-routing.md).

---

## Routing is chosen per use case

A prompt router is only ever the model of an individual `simple-rag` use case, which an administrator chooses. It's never the deployment's model.

| Where | Prompt router allowed? | Why |
|---|---|---|
| A `simple-rag` use case's `modelId` | ✅ Yes | Its answers go through `invoke_model`, which records the model Bedrock actually used |
| A `pipeline` use case's `simple-rag` step | ✅ Yes, set on that step's use case | Each step is a `simple-rag` call |
| A `strands` or `managed-agent` use case's `modelId` | ✗ No | The agent makes its own model calls and doesn't go through the router |
| `bedrockModelId` (the deployment's model) | ✗ No | It's also the model of every use case that ignores routers (`strands`, `managed-agent`), and of evaluation. A router there would also move every use case without its own model onto the router's model family |
| `fallbackModelId`, per use case or the deployment's | ✗ No | The fallback is there for when the router fails, so it must skip routing: a plain model or inference profile ID |
| `judgeModelId`, `judgeFallbackModelId` | ✗ No | The judge needs one known model, so its scores can be compared |

**Today these rules are guidance, not checks.** The registry accepts a router ARN in any model field, and a router ARN in `bedrockModelId` still deploys and runs. Don't rely on either: routers defined in the platform's configuration are planned ([ADR-016](../architecture/adr/ADR-016-intelligent-prompt-routing.md#update-21-11-2026-routers-defined-in-configuration)), and from then on synth and the registry refuse a router anywhere except a `simple-rag` use case's model.

**A router ARN is not checked when it's set.** If it doesn't exist or has a typo, nothing fails at deploy or on save. Every question to that use case then fails with a Bedrock error, and `fallbackModelId` isn't tried, because a missing router isn't an error that model failover retries. Ask the use case a question straight after changing its model.

---

## Check model support first

Prompt routing only works with the models AWS lists as supported, and that list moves more slowly than new model releases. **As of 30-09-2026:**

- **No current Claude model supports prompt routing.** The Claude models on the supported list (Claude 3 Haiku, 3.5 Haiku, 3.5 Sonnet) have all been retired, and the model cards for Claude Haiku 4.5, Sonnet 4.6 and Sonnet 5.5 list Intelligent Prompt Routing as not supported. The Accelerator's default models can't be used in a router.
- **In eu-west-1 the only supported pair still available is Amazon Nova Lite + Nova Pro**, through their EU cross-Region inference profiles.
- The supported Meta Llama models are only available in US Regions.

Check the [supported models table](https://docs.aws.amazon.com/bedrock/latest/userguide/prompt-routing.html#prompt-routing-support) and the model's lifecycle status before building a router: see [Model lifecycle](../runbooks/bedrock-model-access.md#model-lifecycle--models-are-retired-over-time). A router whose models are retired fails on every call.

---

## Constraints

**Both models in a router must be from the same model family,** and the console requires exactly two. Bedrock doesn't route between families: a router mixing Nova and Llama models is rejected when it's created. Valid pairs are Nova Lite with Nova Pro, or two Llama models.

Prompt routing is optimised for English prompts only.

---

## Prerequisites

- Accelerator deployed ([deployment guide](deployment.md))
- Both router models available in your account and Region (see [Bedrock Model Access](../runbooks/bedrock-model-access.md))
- An administrator's token, or the admin console

---

## Step 1: Create the router

In the Bedrock console, open **Prompt routers**, choose the two models, the fallback model (AWS's name for the router's baseline model) and the response quality difference, and create it. Copy the router ARN, for example `arn:aws:bedrock:eu-west-1:123456789012:prompt-router/abc123example`.

You can create it with `CfnIntelligentPromptRouter` in your own CDK app instead. Create it in the same account and Region as the deployment. AWS's ready-made routers (`default-prompt-router/…`) work too.

---

## Step 2: Allow the router, if you use `allowedModelIds`

With `allowedModelIds` unset, IAM already lets the platform call any router in the deployment's account and Region (`prompt-router/*` and `default-prompt-router/*`, see `src/infra/lib/bedrock-iam.ts`). Skip to step 3.

With `allowedModelIds` set, add the router ARN **and both of its models** to the list in `env.<env>.json`, then deploy. IAM grants only the listed models, so a call the router sends to a model that isn't listed fails with `AccessDeniedException`. The admin console then offers the router as a model.

---

## Step 3: Set the use case's model

Set the `simple-rag` use case's `modelId` to the router ARN, and its `fallbackModelId` to a plain model or inference profile ID. No deploy is needed:

```bash
curl -X PUT "https://${API}/registry/my-use-case" \
  -H "Authorization: Bearer ${TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{"modelId": "arn:aws:bedrock:eu-west-1:123456789012:prompt-router/abc123example", "fallbackModelId": "eu.amazon.nova-lite-v1:0"}'
```

Or, when the router is in `allowedModelIds`, use the admin console's Use cases tab: untick **Use the standard models** and choose the router. Without `allowedModelIds`, the console lists only Bedrock's own models, so use the API.

The fallback doesn't have to be from the router's model family. If it's left unset, the use case uses the deployment's `fallbackModelId`.

To stop routing, set `modelId` back to `null` (or tick **Use the standard models**), and the use case returns to the deployment's models.

---

## Step 4: Check it's working

Ask the use case a question straight away. An error here usually means a wrong router ARN, or, with `allowedModelIds` set, a router model missing from the list.

### Check the logs

Each routed call writes a structured log event in the `<appName>-runtime-simple-rag` log group (values are illustrative):

```json
{
  "message": "prompt_routing_resolved",
  "requested": "arn:aws:bedrock:eu-west-1:123456789012:prompt-router/abc123example",
  "invoked": "amazon.nova-lite-v1:0"
}
```

In CloudWatch Logs Insights:

```
fields @timestamp, requested, invoked
| filter message = "prompt_routing_resolved"
| sort @timestamp desc
| limit 50
```

### Check the audit log

The `<appName>-metrics` DynamoDB table records `modelId` per request. For a routed use case it shows the model that answered (for example Nova Lite), not the router ARN, so per-model costs in the audit trail are accurate. API responses report the same model in `modelUsed`.

### Check the metric

The `PromptRoutingResolved` metric in the `GenAIAccelerator` namespace counts calls answered by a model other than the one requested. That includes every routed call, but also any call that failed over to `fallbackModelId`, so it shows routing is active rather than how much. The log events above show which model answered.

---

## Circuit breaker behaviour

Failures are counted against the router ARN, not the model that answered. If the router fails `modelFailoverThreshold` times in 15 minutes, the use case calls its `fallbackModelId` first, skipping the router, until the failures stop.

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

Replace `genai-accelerator` with your `appName` if you changed it. See [Circuit Breaker and Failover](../runbooks/circuit-breaker-failover.md).

**Retirement:** the daily model check follows a router to the models behind it, and warns before either is retired.
