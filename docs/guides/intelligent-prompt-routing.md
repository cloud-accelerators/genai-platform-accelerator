# Intelligent Prompt Routing

Bedrock Intelligent Prompt Routing lets a use case's model be a prompt router instead of a single model. A router holds two models from the same provider. Bedrock looks at each prompt when it's called and sends it to one of them: the cheaper model unless it expects the other to answer clearly better. The use case's code and settings stay the same; only its model changes.

The deployment defines its routers in configuration (`promptRouters`), up to three of them. None is used by default: an administrator chooses one as the model of a `simple-rag` use case.

For the reasoning, see [ADR-016](../architecture/adr/ADR-016-intelligent-prompt-routing.md).

---

## Routing is chosen per use case

A prompt router is only ever the model of an individual `simple-rag` use case, which an administrator chooses. It's never the deployment's model.

| Where | Prompt router allowed? | Why |
|---|---|---|
| A `pipeline` use case's `simple-rag` step | Yes, set on that step's use case | Each step is a `simple-rag` call |
| A `simple-rag` use case's `modelId` | Yes, as `prompt-router:<name>` | Its answers go through `invoke_model`, which records the model Bedrock actually used |
| A `strands` or `managed-agent` use case's `modelId` | No | The agent makes its own model calls and doesn't go through the router |
| `bedrockModelId` (the deployment's model) | No | It's also the model of every use case that ignores routers (`strands`, `managed-agent`), and of evaluation. A router there would also move every use case without its own model onto the router's models |
| `fallbackModelId`, per use case, per router or the deployment's | No | The fallback is there for when the router fails, so it must skip routing: a plain model or inference profile ID |
| `judgeModelId`, `judgeFallbackModelId` | No | The judge needs one known model, so its scores can be compared |
| The AppConfig model flags and `modelOverrides` | No | They stand for the deployment's models; a router there is replaced by the deploy-time value, with a warning |

Synth refuses a router in the deployment's model settings, and the registry refuses one anywhere but a `simple-rag` use case's `modelId`. A use case names a router by name, never by ARN: a router's ARN changes whenever its settings change.

---

## Check model and Region support first

Prompt routing only works with the models AWS lists as supported, in some Regions, and that list moves more slowly than new model releases. **As of 23 Nov 2026:**

- **No current Claude model supports prompt routing.** Bedrock refuses a router of Claude Haiku 4.5 and Sonnet 4.6 ("Routing is not supported for the specified model identifier"). AWS's ready-made Anthropic router still uses Claude 3 Haiku and 3.5 Sonnet, which are old models.
- **In eu-west-1 the supported pair still available is Amazon Nova Lite + Nova Pro** (`eu.amazon.nova-lite-v1:0`, `eu.amazon.nova-pro-v1:0`). No Nova 2 router is offered yet.
- **Prompt routing isn't offered in eu-west-2 (London).** It is in eu-west-1, eu-central-1, eu-west-3 and us-east-1. The supported Meta Llama models are only in US Regions.

Synth warns about a model or Region not known to support routing, and goes on: AWS adds them faster than the Accelerator's list changes. If AWS doesn't support the pair, Bedrock refuses the router when Foundation deploys.

Check the [supported models table](https://docs.aws.amazon.com/bedrock/latest/userguide/prompt-routing.html#prompt-routing-support) and the models' lifecycle status before defining a router: see [Model lifecycle](../runbooks/bedrock-model-access.md#model-lifecycle--models-are-retired-over-time).

Prompt routing is optimised for English prompts only.

---

## What it costs

Each routed request costs **$1.00 per 1,000 requests** on top of the tokens of whichever model answered (Amazon Bedrock pricing page, Intelligent Prompt Routing section, checked 23 Nov 2026; confirm it there, as prices change). Creating and keeping a router costs nothing as far as AWS's pages say. At about $0.001 a question, routing pays for itself when it moves enough questions from the stronger model to the cheaper one; see [Running costs](../running-costs.md).

---

## Step 1: Define the router

`env.example.json` has the setting as `_promptRouters`, which the stacks ignore, with one router of each kind and a `<choose …>` placeholder for each model and ARN. In `env.<env>.json`, rename it to `promptRouters`, keep the kind you need, replace its placeholders and delete the other. Each entry is keyed by a name (1–20 lowercase letters, numbers and hyphens), and you can rename it. Synth fails while a placeholder is left in `promptRouters`.

**Created by the platform**, from two models of the same provider. For a first try in an EU Region where routing is offered, such as eu-west-1, you can use these:

```json
"promptRouters": {
  "cost-saver": {
    "defaultModelId": "eu.amazon.nova-lite-v1:0",
    "alternateModelId": "eu.amazon.nova-pro-v1:0",
    "responseQualityDifference": 50,
    "fallbackModelId": "eu.anthropic.claude-haiku-4-5-20251001-v1:0"
  }
}
```

- `defaultModelId`: the model the router uses unless it expects the other to answer clearly better. AWS calls it the router's *fallback model*; the Accelerator doesn't, so "fallback" keeps one meaning: platform failover.
- `alternateModelId`: the other model.
- `responseQualityDifference`: how much better, **in percent, from 0 to 100 in steps of 5**, the alternate model's answer must be expected to be before the router chooses it. Higher keeps more questions on the default model. Bedrock refuses other values, such as 0.5.
- `fallbackModelId` (optional): the plain model tried when the router fails, for use cases on this router without their own.

An `eu.` ID works only in EU Regions. Elsewhere, use your geography's prefix, such as `us.` ([models outside the EU](../configuration.md#models-outside-the-eu)), and check the pair is in AWS's [supported models table](#check-model-and-region-support-first) for your Region.

Every setting of a router is fixed once it's created, so changing any of them replaces the router on the next Foundation deploy. Its name includes a hash of its settings, so the new one doesn't clash with the old. Use cases keep working, because they name the router, not its ARN.

**Brought by ARN**, a router that already exists in the deployment's account and Region, such as one of AWS's ready-made routers:

```json
"promptRouters": {
  "existing-router": { "arn": "<the router's ARN>" }
}
```

Set these once per terminal, from the repository root in the virtual environment. They give the commands below your deployment's Region and the names of its stacks and resources (`dev` is the environment; use yours):

```bash
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py dev --shell)"
```

To list AWS's ready-made routers in your Region with their ARNs, signed in to AWS for the target account (`--type custom` lists routers your account created instead):

```bash
aws bedrock list-prompt-routers --type default --query "promptRouterSummaries[].[promptRouterName,promptRouterArn]" --output text
```

Foundation reads the router's models when it deploys, so a router that doesn't exist fails the deploy. With `allowedModelIds` set, list the router's models there too.

Up to three routers can be defined: for example the same pair twice, with different `responseQualityDifference`, for cost-sensitive and quality-sensitive use cases.

Then deploy the Foundation stack, and the stacks that read the routers or allow their models (Knowledge, Orchestration and Observability), by name:

```bash
cd src/infra && npx cdk deploy ${STACK}Foundation-${ENV} ${STACK}Knowledge-${ENV} ${STACK}Orchestration-${ENV} ${STACK}Observability-${ENV} --context env=${ENV}
```

In dev and test, add `${STACK}UseCases-${ENV}` if you deploy the example use cases.

---

## Step 2: Allowed models

**With `allowedModelIds` unset**, any model is allowed, and IAM lets the platform call any router in the deployment's account and Region. Nothing to do.

**With `allowedModelIds` set**, each router is added for you, as `prompt-router:<name>`, with its models and its `fallbackModelId`. Don't list routers or router ARNs yourself: synth refuses them.

The exception is a router brought by `arn`. Its models aren't known until Foundation deploys, so they can't be added for you, and synth warns: **list its two models in `allowedModelIds` too.** IAM grants only listed models, and a router's call to a model that isn't listed fails with `AccessDeniedException`. Saving a use case on it is refused while either model isn't listed.

---

## Step 3: Choose the router for a use case

In the admin console's Use cases tab, open a `simple-rag` use case, untick **Use the default models** and choose the router under **Prompt routers** in the Model list. Routers are only offered for a `simple-rag` use case's model, never as the fallback model.

Or with the API, setting the use case's `modelId` to `prompt-router:<name>`. No deploy is needed:

```bash
curl -X PUT "https://${API}/registry/my-use-case" \
  -H "Authorization: Bearer ${TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{"modelId": "prompt-router:cost-saver"}'
```

The registry refuses a router name that isn't configured or is switched off, a router ARN, a router as `fallbackModelId`, a router for a runtime other than `simple-rag`, and a change of runtime while the use case is on a router (choose a plain model in the same change).

**Fallback model:** a use case on a router falls back to its own `fallbackModelId`, else its router's, else the deployment's. It doesn't have to be one of the router's models.

To stop routing, set `modelId` back to `null` (or tick **Use the default models**), and the use case returns to the deployment's models.

---

## Step 4: Check it's working

Ask the use case a question straight away.

### The logs

Each routed call writes a structured log event in the `<appName>-runtime-simple-rag` log group (values are illustrative):

```json
{
  "message": "prompt_routing_resolved",
  "router": "cost-saver",
  "requested": "arn:aws:bedrock:eu-west-1:123456789012:prompt-router/abc123example",
  "invoked": "eu.amazon.nova-lite-v1:0"
}
```

In CloudWatch Logs Insights:

```
fields @timestamp, router, invoked
| filter message = "prompt_routing_resolved"
| stats count() by router, invoked
```

### The audit log

The `<appName>-metrics` DynamoDB table records `modelId` per request. For a routed use case it's the model that answered (for example Nova Lite's inference profile), not the router, so per-model costs in the audit trail are accurate. API responses report the same model in `modelUsed`.

### The metric and dashboard

`PromptRouterCalls`, in the `GenAIAccelerator` namespace, counts each routed call with two dimensions: `PromptRouter` (the router's name) and `InvokedModel` (the model that answered). The platform-health dashboard's **Prompt Router Calls by Model** graph, shown when the deployment defines routers, plots the split between each router's two models.

---

## When a router can't be used

A use case on a router never stops answering because of it. When its router can't be used, its questions are answered with **its own fallback model, else the deployment's model** (`bedrockModelId`, or AppConfig's `activeModel`), and its saved `modelId` is left as it is. That happens when:

- the router is **removed from `promptRouters`** in a redeploy;
- the router is **switched off in AppConfig**: `allowedModelIds` there no longer lists `prompt-router:<name>`, or either of its models (otherwise a model taken out of use would still be called through the router);
- the use case's **runtime isn't `simple-rag`** (the registry refuses this, so only a record written another way can get there).

If the router comes back under the same name, or is allowed again, the use case routes again with no change to it.

Each such answer logs `use_case_prompt_router_unavailable`, with the reason and the model used, and counts `UseCaseModelNotAllowed` (also counted for a use case whose own model was taken off the allowed list). Three things say so:

| Where | What it shows |
|---|---|
| The `<appName>-use-case-model-not-allowed` alarm | Emails the alert topic the first day a use case is answered with another model than its own ([Alarms and metrics](alarms-and-metrics.md)) |
| The admin console | The use case list flags it, and the use case's form says the router can't be used and which model answers instead |
| The daily model check's email | Every day while there are any: each use case, its router and why it can't be used |

To fix it, choose a configured router or a plain model for the use case, or put the router back in `promptRouters` (or AppConfig's `allowedModelIds`) and deploy.

---

## Which check catches what

| Problem | Caught by |
|---|---|
| A model not on the Accelerator's list of models known to support routing, a Region not known to offer routing, a router brought by `arn` while `allowedModelIds` is set (list its models) | Synth warns |
| A pair AWS doesn't support for routing, a model not offered in the Region, an `arn` in another account (synth, when the account is known) or that doesn't exist | Foundation deploy fails |
| A router used where it isn't allowed, a name that isn't configured, a router switched off | The registry, when the use case is saved |
| A router's model turning Legacy or nearing end of life, a router brought by `arn` that was deleted | The daily model check |
| A use case left on a router that was removed or switched off | The `use-case-model-not-allowed` alarm, the daily model check's email and the admin console |
| More than three routers, a duplicate or invalid name, an unknown setting, both or neither of the model pair and `arn`, a missing or repeated model, models from different providers, a model given as an ARN, `responseQualityDifference` not 0–100 in steps of 5, an `arn` that isn't a prompt router in the deployment's Region, a router as any deployment model or fallback, a router listed in `allowedModelIds` | Synth fails |

---

## Removing a router

Removing a router from `promptRouters` doesn't stop its use cases answering: each one then answers with its own fallback model, else the deployment's default model, and the alarm, the daily email and the admin console say so ([When a router can't be used](#when-a-router-cant-be-used)). To remove one cleanly:

1. **Find the use cases on it.** In the admin console, open each `simple-rag` use case whose Model is the router; or list them:

   ```bash
   eval "$(python src/scripts/accelerator_config.py dev --shell)"
   aws dynamodb scan --table-name ${APP}-use-case-registry \
     --filter-expression "modelId = :m" --expression-attribute-values '{":m": {"S": "prompt-router:cost-saver"}}' \
     --query 'Items[].useCaseId.S' --output text
   ```

2. **Move them** to another router or model, or tick **Use the default models**. Leaving one on the router is fine if answering with its fallback is what you want, but it's then reported every day until it's changed.
3. **Take the router out of `promptRouters`** in `env.<env>.json` (remove the entry, or rename the whole setting to `_promptRouters` to remove them all), and deploy every platform stack but Security, by name:

   ```bash
   cd src/infra && npx cdk deploy ${STACK}Foundation-${ENV} ${STACK}Knowledge-${ENV} ${STACK}Orchestration-${ENV} ${STACK}Observability-${ENV} --context env=${ENV}
   ```

   - **Foundation** deletes a router it created, and updates the routers the Lambdas read (or deletes that list when no router is left).
   - **Knowledge, Orchestration and Observability** drop the router from the allowed models and IAM, and, when no router is left, stop the Lambdas reading the list.
   Security doesn't change. Run `npx cdk diff` with the same stacks first to see the changes for your deployment. In dev and test, add `${STACK}UseCases-${ENV}` if you deploy the example use cases.
4. **A router the stack created** is deleted by that Foundation deploy. **A router given by `arn`** isn't, because the deployment doesn't own it: delete it yourself now, if nothing else uses it:

   With `ROUTER_ARN` set to the router's ARN, from `arn` in your config:

   ```bash
   aws bedrock delete-prompt-router --region ${REGION} --prompt-router-arn ${ROUTER_ARN}
   ```

   Do this after the deploy, not before: while it's still in `promptRouters`, every question to a use case on it fails (a missing router isn't an error model failover retries), and the daily model check emails every day that the router can't be found.
5. **Check nothing still names it:**

   ```bash
   aws lambda invoke --function-name ${APP}-model-lifecycle \
     --payload '{"notify": false}' --cli-binary-format raw-in-base64-out lifecycle.json
   jq '[.checked[].configuredId, .notAllowed[]]' lifecycle.json
   ```

   The router shouldn't be in the list, and nor should any use case on it.

## Retirement

The daily model check follows each router to the models behind it (both models, and its default, each through its inference profile to every Region it runs in), names the router and the use cases on it, and warns before any is retired. A router is reminded about **270 days before end of life**, as well as on the usual days (180, 120, 90, 60, 30, 14, then daily): replacing a router needs a change to `promptRouters` and a deploy, and Bedrock may not offer a newer pair that can route. The day a model turns Legacy is emailed whatever the days left, so the first warning comes when AWS publishes the date. See [Model lifecycle](../runbooks/bedrock-model-access.md#model-lifecycle--models-are-retired-over-time).

At end of life, calls through the router fail, and model failover answers with the use case's fallback model. To replace a router, change its models in `promptRouters` (its use cases keep its name), or move its use cases to another router or model first.

---

## Circuit breaker behaviour

Failures are counted against the router, not the model that answered. If the router fails `modelFailoverThreshold` times in 15 minutes, the use case calls its fallback model first, skipping the router, until the failures stop.

Failures are counted in 5-minute slots under the router's ARN. To find the ARN, read the routers parameter, then the router's failures in the last 15 minutes:

```bash
eval "$(python src/scripts/accelerator_config.py dev --shell)"
aws ssm get-parameter --name /${APP}-prompt-routers --query Parameter.Value --output text
```

```bash
ROUTER_ARN="arn:aws:bedrock:eu-west-1:123456789012:prompt-router/abc123example"
SLOT=$(( $(date +%s) / 300 ))
for s in $SLOT $((SLOT - 1)) $((SLOT - 2)); do
  aws dynamodb get-item \
    --table-name ${APP}-cost-budgets \
    --key "{\"budgetKey\": {\"S\": \"model-failure:${ROUTER_ARN}:$s\"}}" \
    --query "Item.failureCount.N" --output text
done
```

See [Circuit Breaker and Failover](../runbooks/circuit-breaker-failover.md).
