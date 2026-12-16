# Request Flows

Two kinds of path, depending on the runtime configured for a use case: `simple-rag` answers in the request, and the three agent and pipeline runtimes answer asynchronously through Step Functions.

| Runtime | Path | Response |
|---|---|---|
| `managed-agent` | Async — the same path as `strands`, with the dispatcher running the agent on the deployment's AgentCore Harness | 202 + `requestId`; WebSocket push or client polls |
| `pipeline` | Async — delegates to Step Functions; steps run sequentially | 202 + `requestId`; WebSocket push or client polls |
| `simple-rag` | Sync — runs inline within the Lambda invocation | 200 with answer |
| `strands` | Async — delegates to Step Functions, which runs the agent in the shared Strands container on AgentCore Runtime, or in its own Lambda | 202 + `requestId`; WebSocket push or client polls |

---

## 1. Synchronous Query (simple-rag)

The synchronous path handles a query end-to-end within a single Lambda invocation and returns a complete answer in the HTTP response. The router runs a series of checks — circuit-breaker, cost budget, content pre-validation, use-case registry lookup, and semantic cache — before handing off to `simple-rag`, which retrieves relevant chunks from the vector store, calls Bedrock, and passes the answer to `llm-judge` for quality scoring. If the score is acceptable the answer is cached and returned; if it falls below the confidence threshold the request is escalated to the HITL workflow.

```mermaid
sequenceDiagram
    autonumber
    participant C as Client
    participant GW as API Gateway
    participant RR as runtime-router
    participant CB as circuit-breaker
    participant CE as cost-enforcer
    participant PV as pre-validation
    participant UCR as use-case-registry
    participant SC as semantic-cache
    participant SR as simple-rag
    participant IR as inbound-rag
    participant VS as Vector Store (S3 Vectors · OpenSearch Serverless · Knowledge Base)
    participant BR as Bedrock
    participant LJ as llm-judge
    participant DDB as DynamoDB

    C->>GW: POST /query {query, useCaseId, sessionId?}
    GW->>RR: invoke
    RR->>CB: get the AppConfig flags
    CB-->>RR: standard and judge models, feature switches, budgets
    RR->>CE: check_budget(userId): the global and per-user daily tokens
    CE-->>RR: OK — or 429 if a budget is used up
    RR->>UCR: get_use_case(useCaseId), then check the caller's groups
    UCR-->>RR: {runtime, systemPrompt, knowledgeIndexName, ...} — or 404 or 403
    RR->>PV: validate(query)
    PV-->>RR: safe (Comprehend language and PII checks passed) — or 400
    RR->>CE: check_use_case_budget(useCaseId, date)
    CE-->>RR: OK — or 429 if the use case's daily budget is used up
    RR->>DDB: the session: check it's the caller's, or start a new one, and load its turns (conversations)
    DDB-->>RR: earlier turns (none in a new conversation)
    RR->>SC: lookup(useCaseId:hash(query))
    SC-->>RR: cache miss
    RR->>DDB: the model's failures in the last 15 minutes (cost-budgets)
    DDB-->>RR: over the threshold: call the fallback first
    RR->>SR: invoke(query, modelId, fallbackModelId, systemPrompt, sessionId?)
    SR->>IR: search(query_embedding, knowledgeIndexName)
    IR->>VS: kNN query (top-k chunks)
    VS-->>IR: chunks + source metadata
    IR-->>SR: sources
    SR->>BR: invoke_model(messages, system_prompt, fallback_model_id?)
    BR-->>SR: answer (streaming or sync)
    SR-->>RR: {answer, sources, inputTokens, outputTokens}
    RR->>LJ: validate(query, answer, sources, judge models)
    LJ-->>RR: {score: 4, passed: true}
    RR->>SC: store(useCaseId:hash(query), answer)
    RR->>DDB: save the question and answer to the conversation
    RR->>DDB: write audit record ({appName}-metrics)
    RR-->>GW: {requestId, answer, sources, judgeScore, sessionId}
    GW-->>C: 200 OK
```

**Cache hit:** if step 14 returns a hit (cosine similarity ≥ `similarityThreshold`), steps 15–25 are skipped and the cached answer is returned directly. It's still added to the conversation, so a follow-up question keeps its context. A question in a conversation that already has turns skips the cache, so its answer can use that context.

**Judge fail:** if `judgeScore < judgeConfidenceThreshold`, the router starts the HITL Workflow SFN (see section 4 below), writes the audit record with `escalated: true` and the model's draft as `answer`, and returns an escalation message instead of the draft. The conversation keeps that message, marked as waiting for review, not the draft; the reviewer's decision replaces it later (section 4). The async post-processor does the same for the agent runtimes.

**Streaming:** with `enableStreaming` on for the use case, and its judge or human review off, simple-rag sends the answer over the client's WebSocket connection as Bedrock writes it, then returns the full response as usual. An answer that could be sent for human review is never streamed, since the user mustn't see a draft a reviewer might replace ([streaming tokens](../guides/real-time-results.md#streaming-tokens-simple-rag)).

**Guardrail block:** if Bedrock stops the reply because the guardrail intervened, simple-rag returns `guardrailIntervened: true` and the router skips the judge, HITL, cache write and conversation history. It still records token usage and writes the audit record, and returns the guardrail's blocked message with `judgeScore: null`.

---

## 2. Asynchronous Query (strands and managed-agent)

The same circuit-breaker, cost-enforcer, pre-validation, and registry lookup steps run first. The router then hands off to Step Functions and returns 202 without waiting for the agent. A `managed-agent` request follows the same path, with the dispatcher running the agent on the AgentCore Harness where the diagram shows `strands`, allowing long-running agent executions to bypass the 29-second API Gateway timeout.

```mermaid
sequenceDiagram
    autonumber
    participant C as Client
    participant GW as API Gateway
    participant RR as runtime-router
    participant SFN as Agent Execution SFN
    participant AD as agent-dispatcher
    participant RT as strands
    participant AP as async-postprocessor
    participant LJ as llm-judge
    participant DDB as DynamoDB (async-results)
    participant QS as query-status

    Note over RR: circuit-breaker · cost-enforcer · pre-validation · registry lookup (same as sync)
    C->>GW: POST /query {query, useCaseId}
    GW->>RR: invoke
    RR->>SFN: StartExecution({requestId, query, useCaseId, sessionId, modelId})
    RR-->>GW: {requestId, sessionId, status: "running"}
    GW-->>C: 202 Accepted

    loop Poll until COMPLETED, ESCALATED or FAILED
        C->>GW: GET /query/{requestId}
        GW->>QS: invoke
        QS->>DDB: get(requestId)
        DDB-->>QS: {status: RUNNING}
        QS-->>C: 202 {status: RUNNING}
    end

    SFN->>AD: DispatchAgent task (12-min Lambda timeout)
    AD->>RT: invoke the shared container or agent Lambda
    RT-->>AD: {answer, sources, tokenUsage}
    AD-->>SFN: task success

    SFN->>AP: PostProcess task
    AP->>LJ: validate(query, answer, sources)
    LJ-->>AP: {score, passed}
    Note over AP: saves the question and answer to the conversation
    AP->>DDB: write {requestId, status: COMPLETED, answer, sources, judgeScore}
    AP-->>SFN: task success

    C->>GW: GET /query/{requestId}
    GW->>QS: invoke
    QS->>DDB: get(requestId)
    DDB-->>QS: {status: COMPLETED, answer, sources, judgeScore}
    QS-->>C: 200 {status: COMPLETED, answer, sources, judgeScore}
```

Results are stored in `<appName>-async-results` with a 24-hour TTL. If the judge score is below threshold, `async-postprocessor` starts the HITL Workflow SFN before writing the final result.

---

## 3. Asynchronous Query (pipeline)

The same preamble checks run first. The router starts the same Agent Execution SFN used by `strands`, and returns 202. The `DispatchAgent` task (`agent-dispatcher`) sees `runtime = "pipeline"` and invokes `pipeline-executor`, which orchestrates all steps itself, running each step on its own runtime in sequence (its runtime Lambda, the shared Strands container, or `agent-dispatcher` for a `managed-agent` step) and passing the prior step's output as context to the next.

```mermaid
sequenceDiagram
    autonumber
    participant C as Client
    participant GW as API Gateway
    participant RR as runtime-router
    participant SFN as Agent Execution SFN
    participant AD as agent-dispatcher
    participant PE as pipeline-executor
    participant S1 as Step 1 runtime
    participant SN as Step N runtime
    participant AP as async-postprocessor
    participant LJ as llm-judge
    participant DDB as DynamoDB (async-results)
    participant QS as query-status

    Note over RR: circuit-breaker · cost-enforcer · pre-validation · registry lookup
    C->>GW: POST /query {query, useCaseId}
    GW->>RR: invoke
    RR->>SFN: StartExecution({requestId, query, runtime: "pipeline", useCaseConfig})
    RR-->>GW: {requestId, sessionId, status: "running"}
    GW-->>C: 202 Accepted

    SFN->>AD: DispatchAgent task
    AD->>PE: invoke (runtime = "pipeline")
    PE->>S1: invoke(query, earlier turns)
    S1-->>PE: {answer, sources, chunks}
    Note over PE: every earlier step's answer goes to the next step, with its task
    PE->>SN: invoke(query, earlier turns, earlier steps' answers)
    SN-->>PE: {answer, sources, chunks}
    PE-->>AD: {finalAnswer, every step's sources and chunks}
    AD-->>SFN: task success

    SFN->>AP: PostProcess task
    Note over AP: judge settings are the pipeline use case's, not the steps'
    AP->>LJ: validate(query, finalAnswer, every step's chunks)
    LJ-->>AP: {score, passed}
    AP->>DDB: write {requestId, status: COMPLETED, answer, sources, judgeScore}
    AP-->>SFN: task success

    C->>GW: GET /query/{requestId}
    GW->>QS: invoke
    QS->>DDB: get(requestId)
    DDB-->>QS: {status: COMPLETED, answer, sources, judgeScore}
    QS-->>C: 200 {status: COMPLETED, answer, sources, judgeScore}
```

`llm-judge` runs once on the **final step output only** — intermediate step answers are not individually scored. Each step gets the original question, the earlier steps' answers and the conversation's earlier turns. The question and final answer are saved to the conversation like any other. WebSocket push works identically to `strands` — include `connectionId` in the POST body to receive the result as a push rather than polling.

See [ADR-013](adr/ADR-013-pipeline-streaming-not-supported.md) for why the pipeline runtime does not support token streaming.

---

## Choosing a delivery method for async results

Both delivery methods are supported simultaneously — the Accelerator decides which to use based on whether `connectionId` is present in the request.

| | WebSocket push | Polling |
|---|---|---|
| **Best for** | Interactive UI — user is waiting at a screen | Server-side caller — batch job, cron, backend service |
| **Connection management** | Client must handle WebSocket reconnection | No persistent connection required |
| **Fallback** | If connection drops, result is still in DDB | Always works |
| **How to activate** | Include `"connectionId"` in `POST /query` body | Omit `connectionId` — poll `GET /query/{requestId}` |
| **Latency** | Result delivered instantly on completion | Artificial delay equal to polling interval |
| **Overhead** | None after connection is open | One Lambda invocation + DDB read per poll tick |

**Use WebSocket push** when a user is sitting at a screen waiting for an answer. Open a WebSocket connection before (or immediately after) submitting the query, pass the `connectionId` in the request body, and the result arrives the instant `async-postprocessor` finishes — no polling overhead, no artificial delay.

**Use polling** when the caller is a server-side process with no UI to update — a Lambda, a batch job, a CI pipeline, a CLI script. Polling is simpler to implement from server code and there is no meaningful latency cost when no human is waiting.

The DDB record is always written regardless of which delivery method is used, so a client that misses a WebSocket push (due to a dropped connection) can always fall back to `GET /query/{requestId}`.

See [ADR-014](adr/ADR-014-websocket-push.md) for implementation details.

---

## 4. HITL Escalation

Triggered when `llm-judge` returns `score < judgeConfidenceThreshold`. Initiated from either the sync router or the async post-processor.

```mermaid
sequenceDiagram
    autonumber
    participant RR as runtime-router / async-postprocessor
    participant SFN as HITL Workflow SFN
    participant QE as quality-exception
    participant DDB as DynamoDB (hitl-queue)
    participant HN as hitl-notifier
    participant Expert as Human Expert
    participant HRU as HITL Review UI
    participant HAPI as hitl-review-api
    participant CONV as DynamoDB (conversations)
    participant User as Original User

    Note over RR: judgeScore < judgeConfidenceThreshold
    RR->>CONV: save the escalation message, review PENDING
    RR->>SFN: StartExecution({requestId, sessionId, query, draftAnswer, sources})

    SFN->>QE: WriteHitlRecord
    QE->>DDB: write {reviewId, requestId, sessionId, query, draftAnswer, status: PENDING}
    QE-->>SFN: {reviewId}

    SFN->>HN: NotifyExpertAndWait — stores task token, starts 24 h timeout
    HN->>Expert: Email notification with review link

    Note over SFN: ⏸ Paused — WAIT_FOR_TASK_TOKEN (up to hitlTimeoutHours, default 24 h)

    Expert->>HRU: Open review interface
    HRU->>HAPI: GET /hitl/{reviewId}
    HAPI-->>HRU: {query, answer, sources, judgeScore}
    Expert->>HRU: Submit decision (approve with the final answer, or reject)
    HRU->>HAPI: PUT /hitl/{reviewId} {action, correctedAnswer?, reviewerNotes?, knowledgeQuestion?}
    Note over HAPI: With knowledgeQuestion, checks the question and answer for personal details first. Only then is the answer added to the knowledge base
    HAPI->>SFN: SendTaskSuccess(taskToken, {action, correctedAnswer, reviewerNotes, correction?})
    HAPI->>CONV: replace the escalation message: the approved answer, or "couldn't confirm", with the notes
    User->>CONV: sees the decision when the chat app reads the conversation (GET /sessions/{sessionId})

    Note over SFN: ▶ Resumed

    SFN->>SFN: SaveCorrection — with knowledgeQuestion only: writes corrections/{reviewId}.json for the feedback loop
    SFN->>HN: NotifyUser (outcome)
    HN->>User: Email — approved response or corrected answer (subscribed users only)

    SFN-->>SFN: Done (HitlReviewApproved or HitlReviewRejected)
```

**Timeout:** if no review decision is submitted within 24 hours the SFN transitions to `HitlReviewTimeout` (Fail state). There is no heartbeat timeout: nothing sends heartbeats while a reviewer decides, so one would end every review early. If the expert can't be notified, it transitions to `HitlReviewFailed` instead. Either way, the `<appName>-hitl-workflow-failed` alarm emails.

**Adding an answer to the knowledge base:** the answer is saved for the feedback loop only once the approval has gone through, so a decision that fails and is tried again never adds one. While the workflow waits, the decision carries it and `SaveCorrection` writes it; Step Functions retries the write, and if it still fails, the user is told and the run ends in `CorrectionNotSaved`. After the review window, `hitl-review-api` writes it once the decision is recorded. The feedback loop then adds it only if the review is still approved with the same question and answer.
