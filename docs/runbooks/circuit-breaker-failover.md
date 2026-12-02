# Runbook: Circuit Breaker / Model Failover

## What this is

Every model the platform calls has a fallback: an answer's model falls back to the use case's `fallbackModelId` or the deployment's `fallbackModelId`, and the judge's model to `judgeFallbackModelId`. Failover works at two levels ([ADR-010](../architecture/adr/ADR-010-model-failover.md)):

- **Per call.** When Bedrock throttles a model or it's unavailable, the failure is counted and the call is retried once on its fallback. It isn't retried if part of a streamed answer has been sent, or if an agent has called a tool other than document search, as that could repeat a change. An agent's user is then told an action may already have been made. The Strands container's log says `strands_unfinished_after_tools`, and agent-dispatcher's `managed_agent_failed` with `acted=True`.
- **Across requests (the circuit).** When a model has failed `modelFailoverThreshold` times (default 5) in the last 15 minutes, its circuit is open: requests call its fallback first, and the failing model becomes the retry. This happens wherever a request's models are chosen: the router for a use case's own model or the deployment's, each pipeline step for its own, and the judge for its own. A model failing for one use case is switched for every use case that uses it.

Failures are counted per model ID in the cost-budgets table (`<appName>-cost-budgets`), in 5-minute slots, with the key `model-failure:{modelId}:{slot}`. The slot is the Unix time divided by 300. The circuit reads the current slot and the two before it, so it closes by itself about 15 minutes after the failures stop. Each counter expires after an hour.

The circuit breaker Lambda (`<appName>-circuit-breaker`) only reads the AppConfig flags; it doesn't switch models. Users get no error when a model is switched, and nothing tells them.

---

## How to tell if a model's circuit is open

Set these once per terminal, from the repository root in the virtual environment. They give the commands below your deployment's Region and the names of its stacks and resources (`dev` is the environment; use yours):

```bash
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py dev --shell)"
```

The `ModelCircuitBreakerActivated` metric counts requests that called a fallback first, and each one logs `model_circuit_open`, naming the model, its fallback and its failure count. Check the logs of the three places that choose models (use your `appName` if it isn't the default):

```bash
for fn in runtime-router pipeline-executor llm-judge; do
  aws logs filter-log-events \
    --log-group-name /aws/lambda/${APP}-$fn \
    --filter-pattern model_circuit_open \
    --start-time $(( ($(date +%s) - 3600) * 1000 )) \
    --query "events[].message" --output text
done
```

Or list the failure counters directly:

```bash
aws dynamodb scan \
  --table-name ${APP}-cost-budgets \
  --filter-expression "begins_with(budgetKey, :p)" \
  --expression-attribute-values '{":p":{"S":"model-failure:"}}' \
  --query "Items[].[budgetKey.S, failureCount.N]" --output table
```

The current slot is `$(( $(date +%s) / 300 ))`. A model whose counts in that slot and the two before add up to `modelFailoverThreshold` or more has its circuit open.

Each request's audit record names the model that answered: `modelId` in `<appName>-metrics` (`pk = REQUEST#<requestId>`).

---

## What users experience

Requests carry on: the fallback answers instead. The answers may be different. If the fallback is a smaller, cheaper model (for example Haiku in place of Sonnet), they may be shorter or less nuanced.

If the fallback fails as well, the request fails. A fallback's failures are counted too, so its own circuit can open.

---

## Causes

| Cause | Signal |
|---|---|
| Bedrock or Regional outage | `ServiceUnavailableException`, other services failing too |
| Model ID wrong or retired | `ValidationException` or `ResourceNotFoundException`. These aren't counted and don't fail over: fix the setting ([Bedrock model access](bedrock-model-access.md)) |
| Model in a maintenance window | `ModelNotReadyException` |
| Model throttled by AWS (account quota or capacity) | `ThrottlingException` in the Lambda or container logs |

---

## How to reset

Usually there's nothing to do: once the model recovers and stops failing, its circuit closes within about 15 minutes.

To close it sooner, once the model works again:

**Step 1 — check the model is healthy:**

```bash
aws bedrock-runtime converse \
  --model-id eu.anthropic.claude-sonnet-4-6 \
  --messages '[{"role":"user","content":[{"text":"ping"}]}]'
```

**Step 2 — delete its counters for the last 15 minutes.** Set `MODEL` to the model ID from the log or the scan above:

```bash
MODEL=eu.anthropic.claude-sonnet-4-6
SLOT=$(( $(date +%s) / 300 ))
for s in $SLOT $((SLOT - 1)) $((SLOT - 2)); do
  aws dynamodb delete-item \
    --table-name ${APP}-cost-budgets \
    --key "{\"budgetKey\":{\"S\":\"model-failure:$MODEL:$s\"}}"
done
```

The circuit is checked on every request, so the next request calls the model first again.

**Step 3 — verify:** the logs above show no new `model_circuit_open` for that model, and new audit records name it in `modelId`.

---

## Moving traffic off a model by hand

The circuit only switches a model after it fails. To move requests off a model before that (a model behaving badly, or a planned change), change the models in AppConfig. No deploy is needed. The `circuit-breakers` profile holds the default models: `activeModel` and `fallbackModel` for answers, `judgeModel` and `judgeFallbackModel` for the judge. Use cases without their own model follow them within about 15 seconds; a use case with its own `modelId` keeps it.

To move **every** request off a model, whichever use case or setting names it, including use cases with their own model, add it to `modelOverrides` in the `incident-switches` profile, with the model to call instead: for example `"modelOverrides": {"eu.anthropic.claude-sonnet-4-6": "eu.anthropic.claude-haiku-4-5-20251001-v1:0"}`. The replacement is also checked by the circuit. No deploy undoes it ([incident switches](../configuration.md#incident-switches)), so remove the entry once the model is back.

**With `allowedModelIds` set, switch only to a model on the deployed list.** IAM grants only those models, so a model flag or override naming another is ignored: the flag keeps its deploy-time value, the override is dropped, and the logs show `model_flag_not_deployed` or `model_overrides_not_deployed`. This stops a typo or an unapproved model making every call fail. Keep a tested spare on the list for this ([when a model is retiring](bedrock-model-access.md#when-a-model-is-retiring)); to switch to a model that isn't on it, add it to `allowedModelIds` in `env.<env>.json` and deploy.

Follow the steps in [emergency budget increase](cost-budget-exhaustion.md#immediate-relief--emergency-budget-increase), editing the model flags instead of the budgets; for `modelOverrides`, set `PROFILE_NAME=incident-switches` in those steps (or choose that profile in the console). A deploy that changes any of the settings in the `circuit-breakers` profile writes them all back ([changing settings without a deploy](../configuration.md#changing-settings-without-a-deploy-appconfig)), so make a lasting change to the model flags in `env.<env>.json` too.

---

## Adjusting the threshold

If circuits open on short spikes that the per-call retry would have absorbed, raise `modelFailoverThreshold` in `env.<env>.json` and redeploy the Orchestration and Knowledge stacks (the router and pipeline executor are in Orchestration, the judge in Knowledge):

```bash
cd src/infra && npx cdk deploy ${STACK}Knowledge-${ENV} ${STACK}Orchestration-${ENV} --context env=${ENV}
```

If users see errors before a circuit opens, lower it. The default is 5; 2–3 suits use cases that must stay available.

---

## Prevention

- Give each model a fallback in a different model family where you can: throttling often hits a whole family at once.
- Keep the fallbacks on the [model lifecycle](bedrock-model-access.md#model-lifecycle--models-are-retired-over-time) check's list: a retired fallback doesn't help. The daily check covers `judgeFallbackModelId` too.
- Subscribe to the alert topic, so the runtime router error alarm reaches you when requests fail before a circuit opens.
