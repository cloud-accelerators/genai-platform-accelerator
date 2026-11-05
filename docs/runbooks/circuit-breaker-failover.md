# Runbook: Circuit Breaker / Model Failover

## What this is

The circuit breaker silently promotes the fallback model when the primary Bedrock model fails repeatedly. It operates across invocations via a DynamoDB counter (`genai-accelerator-cost-budgets` table, key pattern `model-failure:{modelId}:{date}`). Once the failure count exceeds `modelFailoverThreshold` (default: 5), every subsequent request that day uses `fallbackModelId` instead of `bedrockModelId` — with no error returned to users and no visible signal unless you know where to look.

The counter resets at UTC midnight (TTL 48h on the counter item).

---

## How to tell if the circuit breaker has fired

There is no dashboard alert for failover activation. Check CloudWatch Logs for the signal:

```bash
aws logs filter-log-events \
  --log-group-name /aws/lambda/genai-accelerator-circuit-breaker \
  --filter-pattern "model_circuit_breaker_activated" \
  --start-time $(( ($(date +%s) - 86400) * 1000 ))
```

Or query the failure counter directly:

```bash
aws dynamodb get-item \
  --table-name genai-accelerator-cost-budgets \
  --key "{\"budgetKey\":{\"S\":\"model-failure:eu.anthropic.claude-sonnet-4-6:$(date -u +%Y-%m-%d)\"}}"
```

A `failureCount` at or above your `modelFailoverThreshold` confirms the circuit breaker is active.

---

## What users experience

Requests continue to succeed — the fallback model responds instead of the primary. Response quality may be different. If `fallbackModelId` is a smaller/cheaper model (e.g. Haiku instead of Sonnet), answers may be shorter or less nuanced. Users see no error message.

---

## Causes

| Cause | Signal |
|---|---|
| Primary model throttled by AWS | `ThrottlingException` in Lambda logs |
| Model in maintenance window | `ModelNotReadyException` in Lambda logs |
| Model ID misconfigured | `ModelNotFound` or `ValidationException` |
| Region outage | Multiple services failing simultaneously |

---

## How to reset

**Step 1 — confirm the primary model is healthy:**

```bash
aws bedrock-runtime converse \
  --model-id eu.anthropic.claude-sonnet-4-6 \
  --messages '[{"role":"user","content":[{"text":"ping"}]}]'
```

If this succeeds, the model is available.

**Step 2 — delete the failure counter:**

```bash
aws dynamodb delete-item \
  --table-name genai-accelerator-cost-budgets \
  --key "{\"budgetKey\":{\"S\":\"model-failure:eu.anthropic.claude-sonnet-4-6:$(date -u +%Y-%m-%d)\"}}"
```

The circuit breaker reads the counter on every request. Deleting the item resets it to zero immediately — no Lambda restart needed.

**Step 3 — verify:**

Ask the circuit breaker which model it now returns. `activeModel` should be your `bedrockModelId` again:

```bash
aws lambda invoke --function-name genai-accelerator-circuit-breaker \
  --cli-binary-format raw-in-base64-out --payload '{}' /tmp/flags.json && cat /tmp/flags.json
```

The query response doesn't say which model answered. Each request's audit record does: `modelId` in `genai-accelerator-metrics` (`pk = REQUEST#<requestId>`) is the model that served it. The `genai-accelerator-circuit-breaker` log should show no `model_circuit_breaker_activated` from now on. It only logs `appconfig_refreshed` when a Lambda instance starts or the flags change, so don't wait for that.

---

## Adjusting the threshold

If the circuit breaker is firing too aggressively (primary model has transient spikes), raise `modelFailoverThreshold` in `env.dev.json` and redeploy:

```bash
cd src/infra && npx cdk deploy GenaiAcceleratorOrchestration-dev --context env=dev
```

If it is not firing when it should (users experiencing errors before failover kicks in), lower the threshold. Default is 5; 2–3 is appropriate for high-availability use cases.

---

## Prevention

- Set `fallbackModelId` to a model in a different model family if possible — throttling events often affect an entire family simultaneously
- Subscribe the `alarmEmailAddress` to `genai-accelerator-runtime-router-errors` CloudWatch alarm — repeated errors before the circuit breaks will surface there
- Review the failure counter daily during high-traffic periods: `genai-accelerator-cost-budgets` table, filter by `model-failure:` key prefix
