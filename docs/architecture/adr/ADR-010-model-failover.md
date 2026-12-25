# ADR-010: Automatic Model Failover

**Date:** 15 Sep 2026  
**Status:** Accepted, amended 18 Nov 2026 (every model, rolling window) and 30 Nov 2026 (failures partway through an answer)  
**Deciders:** Platform Engineering  
**Requirement:** FR-22 in the [requirements](../../requirements.md)

---

## Amendment (30 Nov 2026): failures partway through an answer

Bedrock can fail after it has started to stream an answer. Two things were wrong:

- **These failures were missed.** A stream's error names start with a lowercase letter (`serviceUnavailableException`), and only capitalised names were recognised. On dev, a Strands agent's request failed this way without trying its fallback. `invoke_model_stream` didn't handle errors in the stream at all, and nothing counted them.
- **The fallback could repeat an action.** The Strands container and the managed-agent adapter start the whole agent again on the fallback. With a fake model and booking tool, a recognised error after the booking made both book twice. Recognising more errors alone would have made this more likely.

**What changed:**

- **Error names are matched whatever their case,** and `ModelStreamErrorException`, which Bedrock returns only in a stream, is added to the list. Each failure is counted for its model, including when the fallback isn't tried. `InternalServerException` and other errors still don't use the fallback.
- **An agent is never started again after it has called a tool other than document search.** The platform can't tell which tools make changes, so it treats them all as if they do. This means an agent that has only read data through a tool doesn't get its fallback either. The Strands container notes each tool as it starts, because an agent can trim its own messages. The managed-agent adapter uses the tool calls in the harness's stream. A call seen just before the failure counts, as the tool may have run.
- **If an agent run fails after such a tool, the user is told** that the answer couldn't be finished, that an action may already have been made, and to check before asking again. That's also what they're told when a run fails without saying which tools it called, such as when it crashes, when a later pipeline step fails, or when the workflow itself fails. Only a `simple-rag` run, or an agent run that reports document search alone, suggests asking again.
- **Streamed `simple-rag` answers use the fallback only if no text has been sent.** After that, the request fails.
- **The Strands adapter never calls an agent's own Lambda again once it has started.** It used boto3's default settings, which wait 60 seconds for a reply and then call again, starting a second run. It now uses the settings the other callers of agents do: only a throttled call, which never started, is retried.

**Alternatives:** carrying on from the failed agent's messages on the fallback would keep its tool results. It wouldn't show whether a tool that was running had finished, and the harness can't do it across sessions. Marking each tool as safe to repeat needs a setting in every tool source. Either can be added later if agents that only read data fail too often.

## Amendment (18 Nov 2026)

As first built, the cross-invocation switch below protected only the deployment's own model, and only for a day at a time. Three things were wrong with it:

- **Use cases with their own model weren't covered.** The circuit breaker Lambda read the failure count of AppConfig's `activeModel` alone. A use case with its own `modelId` called that model first on every request, however often it failed, and reached its fallback only through the per-call retry. When the deployment's model was switched, a use case naming the same model kept calling it.
- **The judge had no failover and no runtime control.** `judgeModelId` was only an environment variable on the judge Lambda, which called it with no fallback.
- **A switch lasted until midnight UTC.** Failures were counted per model per day, so a ten-minute spike at 09:00 kept every request on the fallback all day, and the primary was never tried again.

**What changed:**

- **The circuit is checked where each request's models are chosen, for whichever model that is.** `choose_models(model, fallback)` in `utils.py` reads the model's failures and, at or over `modelFailoverThreshold`, returns the pair switched round: the fallback is called first and the failing model becomes the retry, so a request still has two chances. The router calls it for the use case's own models or the deployment's, the pipeline executor for each step, and the judge for its own models. Failures are counted per model ID, so a model failing for one use case is switched for every use case that uses it.
- **The circuit breaker Lambda only reads AppConfig.** It returns the flags as configured and no longer switches anything, so the admin console shows the real default models.
- **Failures are counted in 5-minute slots, and the check reads the last three.** The key is `model-failure:{modelId}:{slot}`, where the slot is the Unix time divided by 300, with a 1-hour TTL. A switch starts within minutes of a burst and ends by itself about 15 minutes after the failures stop.
- **A fallback that fails too is counted**, so its own circuit can open.
- **The judge's models are in AppConfig:** `judgeModel` and `judgeFallbackModel`, seeded from `judgeModelId` and a new optional `judgeFallbackModelId` (default `bedrockModelId`). The router sends them to the judge, which checks their circuit and calls its model with the fallback.
- **The Strands container counts its own model failures** with the same keys, since it calls Bedrock through Strands and not through `invoke_model`. The router chooses its models before the request is dispatched.

**Not done:** sending a small share of requests to a switched model to notice that it has recovered sooner. The 15-minute window makes it unnecessary for now. Agent Lambdas that a team writes themselves (`strandsAgentFunctionName`) choose and call their own models, and are outside the circuit.

The sections below describe the decision as first made. Where they mention the date-scoped counter, the circuit breaker reading `activeModel`, or a reset at midnight, read the amendment instead.

---

## Context

The platform routes all inference through a primary Bedrock model (`bedrockModelId`).
Bedrock models can become transiently unavailable due to throttling, capacity events,
or model-specific outages.  Previously, a failure caused the request to error out and
required a human operator to notice the CloudWatch alarm and manually update the
AppConfig flag.  The mean time to recovery was 10–30 minutes.

Two automatic responses are needed:

1. **Within a single invocation** — if the primary model fails, retry once immediately
   with a designated fallback model so the user gets an answer rather than a 500.
2. **Across invocations** — if the primary model is consistently failing, all subsequent
   requests should route directly to the fallback without wasting an attempt on the
   broken model.

---

## Decision

### Within-invocation retry (`invoke_model` / `invoke_model_stream`)

Retries operate at two layers:

**Layer 1 — boto3 standard retry mode (SDK-level, before our code sees the error)**

All Bedrock clients (`bedrock-runtime`, `bedrock-agent-runtime`, `bedrock-agent`) are
configured with `Config(retries={"mode": "standard", "max_attempts": 3})`.  In standard
mode, boto3 retries up to 3 total attempts using exponential backoff with **full jitter**
(random delay in `[0, cap]`), which prevents concurrent Lambda invocations from
retrying in lockstep and compounding a throttle.  The error surfaces to our code only
if all 3 SDK attempts fail.

**Layer 2 — Accelerator failover with jitter (after SDK retries are exhausted)**

`utils.invoke_model` and `utils.invoke_model_stream` catch the following Bedrock error
codes once the SDK has given up, and switch to the model named in `FALLBACK_MODEL_ID`:

| Error code | Meaning |
|---|---|
| `ModelErrorException` | Model returned an error response |
| `ModelNotReadyException` | Model is loading / not yet warm |
| `ModelStreamErrorException` | The model failed while streaming its answer (added 30 Nov 2026) |
| `ModelTimeoutException` | Model took too long to respond |
| `ServiceUnavailableException` | Bedrock service degradation |
| `ThrottlingException` | Account quota or model capacity limit hit |

Before calling the fallback, a random sleep in `[0, 1.0]` seconds is applied (full
jitter).  This additional spread reduces collision between Lambda instances that all
failed over at the same moment and are now racing to call the fallback model.

```mermaid
flowchart TB
    Call["invoke_model / invoke_model_stream\ncalled with primary modelId"]
    SDK["boto3 standard retry\n≤3 attempts · exponential backoff + jitter"]
    OK{Success?}
    Return(["Return response\nmodelUsed: primary"])
    Retryable{"Retryable error?"}
    Counter["Increment failure counter\naccelerator-cost-budgets\nmodel-failure:{modelId}:{date} · 2-day TTL"]
    Sleep["Sleep 0–1 s (full jitter)\navoids thundering herd on fallback"]
    Retry["Retry with FALLBACK_MODEL_ID"]
    ReturnFallback(["Return response\nmodelUsed: fallback"])
    Fatal(["Raise exception\nno retry"])

    Call --> SDK --> OK
    OK -->|"yes"| Return
    OK -->|"no"| Retryable
    Retryable -->|"yes — see error codes above"| Counter --> Sleep --> Retry --> ReturnFallback
    Retryable -->|"no"| Fatal
```

On failover, a DynamoDB counter is incremented in the `accelerator-cost-budgets` table
(key: `model-failure:{modelId}:{date}`) with a 2-day TTL.  The counter resets
automatically each day.

The returned dict from `invoke_model` includes a `modelUsed` key so callers and logs
can see which model actually responded.  The same value is available as the `modelUsed`
key in the `StopIteration.value` returned by the `invoke_model_stream` generator.

### Cross-invocation promotion (circuit breaker)

```mermaid
flowchart TB
    Request["Incoming request"]
    CB["circuit-breaker Lambda\nreads failure counter for activeModel on today's date"]
    Check{"failure count ≥\nmodelFailoverThreshold\ndefault: 5?"}
    Primary["Route with primary model\nbedrockModelId"]
    Fallback["Route with fallback model\nfallbackModelId\nEmit ModelCircuitBreakerActivated metric"]
    Reset(["Counter resets at UTC midnight\nor manual DDB item deletion"])

    Request --> CB --> Check
    Check -->|"no"| Primary
    Check -->|"yes"| Fallback
    Fallback -.->|"next calendar day"| Reset
```

On every request the circuit breaker Lambda reads the failure counter for
`flags.activeModel`.  If it equals or exceeds `MODEL_FAILOVER_THRESHOLD` (default 5),
the returned flags replace `activeModel` with `fallbackModel`.  The router then routes
the request directly to the fallback — no wasted retry.

The `ModelCircuitBreakerActivated` CloudWatch metric is emitted each time this happens.
Operators can set an alarm on this metric to investigate root cause while the platform
continues serving traffic.

### Configuration

| Config field | Default | Purpose |
|---|---|---|
| `fallbackModelId` | `judgeModelId` | Model to use when primary is unavailable |
| `modelFailoverThreshold` | `5` | Same-day failure count before circuit trips |

Both values are also seeded into AppConfig as `fallbackModel`; operators can change them
at runtime without a CDK redeploy.

---

## Alternatives Considered

### Update AppConfig on failure (rejected)

Having `invoke_model` call `appconfig:CreateHostedConfigurationVersion` +
`appconfig:StartDeployment` on each failure would propagate the override to all
replicas automatically.  Rejected because:

- AppConfig deployments require a deployment strategy (bake time); they are not instant.
- The Lambda role would need broad AppConfig write permissions.
- The circuit breaker's DynamoDB counter approach achieves the same result with simpler
  IAM and no deployment latency.

### Separate health-check Lambda on a schedule (rejected)

A scheduled Lambda that pings each model and updates AppConfig was considered.
Rejected because it adds operational complexity and has a minimum detection latency of
the schedule period (e.g. 1 minute).  The counter-based approach detects failures
within the very next request.

---

## Consequences

- **No code changes required in runtimes** — failover is entirely inside `utils.py`.
- **Failure counter reuses `accelerator-cost-budgets` table** — no new DynamoDB table needed.
- **Fallback model quality may differ** — callers receive a `modelUsed` field and the
  audit log records which model served the request; dashboards can track degraded mode.
- **Counter is date-scoped** — if the primary model recovers, the next day's requests
  automatically retry it (threshold resets at UTC midnight).  Operators can also manually
  reset the counter by deleting the DynamoDB item.
- **`ModelFailover` and `ModelCircuitBreakerActivated` metrics** should be added to the
  observability dashboard (ADR-005) and alerted on.
- **Amendment (18 Nov 2026):** the circuit check adds one DynamoDB read per model choice
  (a batch of three keys), on the router, each pipeline step and the judge, in place of
  the circuit breaker Lambda's one read per request. Reads are on-demand and cost
  fractions of a cent per thousand requests.
