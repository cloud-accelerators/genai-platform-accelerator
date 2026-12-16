# ADR-011: Step Functions for HITL Orchestration and Async Agent Execution

**Date:** 15 Sep 2026  
**Status:** Accepted  
**Deciders:** Platform Engineering  
**Requirements:** FR-6 and FR-17 in the [requirements](../../requirements.md)

---

## Context

Two independent problems motivated this ADR:

### 1. Hand-rolled HITL state machine

The previous HITL flow tracked state manually in DynamoDB (`status: PENDING → APPROVED/REJECTED → RESOLVED`) across five separate Lambdas connected by SQS and S3 event triggers. This had several defects:

- No visibility into current workflow stage without querying DynamoDB directly.
- No timeout enforcement — a review could sit in `PENDING` indefinitely.
- Broken "resolved" notification path: the hitlNotifier expected a `{action: "resolved"}` SQS message, but nothing sent it.
- quality-exception had an SQS event source that would have created a processing loop (bug).
- State transitions were implicit (Lambda B "knows" Lambda A ran) rather than explicit.

### 2. 29-second API Gateway integration timeout

AWS API Gateway has a hard 29-second maximum integration timeout. Bedrock Agent and Strands multi-step reasoning workflows can exceed this. Without async execution, requests to these runtimes silently time out at the API Gateway, leaving the Lambda still running with nowhere to send the response.

---

## Decision

Replace both patterns with **AWS Step Functions Standard Workflows**.

### HITL Workflow (`accelerator-hitl-workflow`)

```
WriteHitlRecord (quality-exception Lambda)
  │  Creates DDB item, returns reviewId
  ▼
NotifyExpertAndWait (hitl-notifier Lambda, WAIT_FOR_TASK_TOKEN)
  │  Stores task token in DDB, emails expert panel via SNS
  │  ⏸ SFN pauses — resumes when hitl-review-api calls send_task_success
  ▼
ReviewOutcome (Choice)
  ├─ approved → NotifyUser (hitl-notifier Lambda) → Done
  └─ rejected → NotifyUser (hitl-notifier Lambda) → Done
  └─ task timeout (hitlTimeoutHours, default 24h) → Fail(ReviewTimeout)
```

```mermaid
flowchart TB
    Start(["judgeScore < judgeConfidenceThreshold\ntriggered by runtime-router or async-postprocessor"])
    WR["WriteHitlRecord\nquality-exception Lambda\nCreates DDB record · returns reviewId"]
    NW["NotifyExpertAndWait\nhitl-notifier Lambda · WAIT_FOR_TASK_TOKEN\nStores task token in DDB · emails expert panel"]
    Pause{{"⏸ SFN paused · task timeout 24 h"}}
    Resume["hitl-review-api\nreads taskToken from DDB\ncalls sfn.send_task_success"]
    Outcome{ReviewOutcome}
    Approve["NotifyUser\napproved — original answer delivered"]
    Reject["NotifyUser\nrejected — corrected answer delivered"]
    Timeout["Fail state\nReviewTimeout"]
    Done(["Done"])

    Start --> WR --> NW --> Pause
    Pause -->|"reviewer submits via HITL Review UI"| Resume --> Outcome
    Pause -->|"no decision within 24 h"| Timeout
    Outcome -->|"approved"| Approve --> Done
    Outcome -->|"rejected"| Reject --> Done
```

**Key contract:** hitl-review-api reads `taskToken` from DDB and calls `sfn.send_task_success({action, correctedAnswer, ...})`. This is the only resume mechanism — no polling, no SQS, no timers.

### Agent Execution Workflow (`accelerator-agent-execution`)

```
DispatchAgent (agent-dispatcher Lambda, 12-min SFN task timeout)
  │  Routes to bedrock-agent / strands Lambda / AgentCore Runtime
  ▼
PostProcess (async-postprocessor Lambda)
  │  LLM judge → HITL SFN start if low score → cache write → audit → write to async-results table
  ▼
Done
```

*Update 30 Sep 2026:* the `pipeline` runtime uses this same workflow. The router
treats `pipeline` as an async runtime, and `DispatchAgent` routes it to the
`pipeline-executor` Lambda. There is no separate pipeline state machine and no
sync fallback for `pipeline`.

```mermaid
flowchart TB
    Router["runtime-router\nbedrock-agent or strands runtime selected\nwrites RUNNING to accelerator-async-results\ncalls sfn.start_execution · returns 202 + requestId"]
    DA["DispatchAgent\nagent-dispatcher Lambda · 12-min task timeout\nroutes to bedrock-agent · strands · or AgentCore Runtime"]
    RT["Runtime Lambda or AgentCore Runtime container"]
    PP["PostProcess\nasync-postprocessor Lambda\nllm-judge → HITL SFN if score < threshold\ncache write · audit · writes COMPLETED to async-results"]
    Done(["Done"])
    DDB[("accelerator-async-results\nTTL 24 h")]

    subgraph polling ["Client polling"]
        Client(["Client\nGET /query/{requestId}"])
        QS["query-status Lambda"]
    end

    Router -->|"fire-and-forget ~5 ms"| DA --> RT --> PP --> Done
    PP --> DDB
    Client --> QS --> DDB
```

**Router change:** for `bedrock-agent` and `strands` runtimes, the router:
1. Writes a `RUNNING` record to `accelerator-async-results` DynamoDB table.
2. Calls `sfn.start_execution` (fire-and-forget, ~5 ms).
3. Returns `HTTP 202` with `requestId`.

Client receives the result via WebSocket push (if `connectionId` was included in the request) or polls `GET /query/{requestId}` until status is `COMPLETED`, `ESCALATED`, or `FAILED`. See [ADR-014](ADR-014-websocket-push.md) for the push mechanism.

---

## Alternatives Considered

### A: Keep SQS + DynamoDB, fix the bugs

Rejected. This would fix the broken notification path but not the visibility or timeout problems. The state machine remains implicit.

### B: EventBridge Pipes

Considered for the HITL flow. EventBridge Pipes could route SQS messages to targets, but doesn't provide the WAIT_FOR_TASK_TOKEN pattern that enables the human-in-the-loop pause. It also doesn't solve the 29-second timeout.

### C: Express Workflows

Express Workflows cost less per execution (duration + steps) but have a 5-minute maximum duration. HITL reviews can take hours, so Standard Workflows are required. For the Agent Execution flow, Standard Workflows were chosen for consistency and their superior execution history visibility.

### D: Async Lambda (InvocationType=Event) without SFN

For the 29-second timeout problem, the router could fire-and-forget a Lambda invocation. But there is no SFN-level state tracking, no retry on Lambda failure, and no clean way to run post-processing (judge, cache, audit) after the runtime completes.

---

## Consequences

### Positive

- **Visible state:** AWS Console Step Functions view shows exactly where each HITL review is in the workflow.
- **Timeout enforcement:** task timeout `hitlTimeoutHours` (default 24 h). Reviews that expire fail cleanly. (A 2-hour heartbeat timeout was removed on 03 Nov 2026: with no heartbeats sent, it ended every review after 2 hours.)
- **Fixed notification loop:** resolved notification is an explicit SFN state, not a missing SQS message.
- **No API GW timeout for agents:** the async path returns 202 without waiting for the agent. (This used to say "in < 50 ms", which was wrong: the router first checks the budgets, the question and the cache. Corrected 01 Dec 2026.)
- **Reduced Lambda count for HITL flow:** quality-exception is now a pure data writer; hitlNotifier handles both expert and user notifications as direct SFN invocations.

### Negative / Trade-offs

- **Standard Workflow cost:** $0.025 per 1,000 state transitions. For HITL, ~5 transitions per review. For agent execution, ~3 transitions per request. At typical enterprise volumes (thousands/month) this is negligible.
- **Polling for async agents:** clients must implement a polling loop against `GET /query/{requestId}`. A future ADR can add WebSocket push once the pattern is validated.
- **A Lambda still waits for each agent run:** only human review waits without one. agent-dispatcher runs for as long as the agent does, and the pipeline executor for the whole pipeline, so a long run is paid for while it waits (up to 12 and 14 minutes).
- **Increased cold-start surface:** two new Lambdas (agent-dispatcher, async-postprocessor) add cold-start latency to the agent execution path. Mitigated by provisioned concurrency if needed.
- **New DynamoDB table:** `accelerator-async-results` stores in-flight and completed async results with 24 h TTL. Adds one table to the foundation.

---

## New Infrastructure

| Resource | Type | Purpose |
|---|---|---|
| `accelerator-agent-dispatcher` | Lambda | SFN DispatchAgent task |
| `accelerator-agent-execution` | SFN Standard | Async agent execution |
| `accelerator-async-postprocessor` | Lambda | SFN PostProcess task |
| `accelerator-async-results` | DynamoDB | Polling store for async results |
| `accelerator-hitl-workflow` | SFN Standard | HITL review orchestration |
| `accelerator-query-status` | Lambda | GET /query/{requestId} |

---

## Related

- [ADR-001: Infrastructure as Code — AWS CDK (TypeScript)](ADR-001-iac-choice.md)
