# API reference

Every endpoint needs the caller to be signed in the way the deployment's `authMode` sets: a Cognito or OIDC JWT in `Authorization: Bearer {TOKEN}`, a SigV4-signed request (`iam`), or an API key in `x-api-key` (`api-key`). See [Auth mode](configuration.md#auth-mode) in the configuration reference.

Two example frontends in `src/frontend/` demonstrate how to consume these endpoints — `use-case-chat` (chat with any registered use case) and `hitl-review` (reviewer interface). These are reference implementations only; you are expected to build your own UI or client against the API. To run them against a deployment, see [Example frontends](guides/example-frontends.md).

| Method | Path | Description |
|---|---|---|
| `POST` | `/query?useCaseId={id}` | [Ask a use case a question](#asking-a-question) |
| `GET` | `/query/{requestId}` | [Get the answer to an async question](#getting-an-async-answer) (`strands`, `pipeline`) |
| `GET` | `/registry` | [List the active use cases](#use-case-registry) |
| `POST` | `/registry` | Register a use case, or re-register a deregistered one |
| `GET` | `/registry/{useCaseId}` | Get a use case's settings |
| `PUT` | `/registry/{useCaseId}` | Change a use case's settings |
| `DELETE` | `/registry/{useCaseId}` | Deregister a use case (soft delete) |
| `GET` | `/hitl` | [List the answers waiting for human review](#human-review) |
| `GET` | `/hitl/{reviewId}` | Get one review |
| `PUT` | `/hitl/{reviewId}` | Approve or reject a review |
| `DELETE` | `/sessions/{sessionId}` | [Erase a session](#erasing-a-session) (GDPR Article 17) |

Errors return a JSON body with an `error` message and the status code: `400` for a bad request, `404` for something that doesn't exist, `409` for a conflict, `429` when a token budget is used up, `503` when the platform's AI is switched off, and `500` for anything else.

---

## Asking a question

`POST /query?useCaseId={id}`

The use case can also be given in an `X-Use-Case-Id` header or a `useCaseId` field in the body; without one, the question goes to the `default` use case.

| Body field | Type | Required | Description |
|---|---|---|---|
| `query` | string | Yes | The question |
| `sessionId` | string | No | Continue an earlier conversation: the `sessionId` from a previous answer. Without one, each user has one ongoing conversation per use case |
| `connectionId` | string | No | Push the answer to this WebSocket connection when it's ready (async runtimes). It must be a connection the caller opened ([WebSocket push](guides/building-use-cases.md#real-time-results-websocket-push)) |

| Header | Description |
|---|---|
| `X-Idempotency-Key` | A UUID. If the same caller sends the same key again within 5 minutes, they get the original response without the question being answered twice. Use it to retry safely after a network timeout. `simple-rag` only |

**`simple-rag` answers straight away**, with `200`:

```json
{
  "requestId": "uuid",
  "useCaseId": "hr-assistant",
  "sessionId": "uuid",
  "runtime": "simple-rag",
  "answer": "Full-time employees receive 25 days...",
  "sources": ["documents/hr-assistant/hr-policy.txt"],
  "judged": true,
  "judgeScore": 4,
  "cached": false,
  "guardrailIntervened": false
}
```

- **`judged`** says whether the judge scored the answer. When it's `false`, `judgeScore` is `null`: the judge is off for the use case ([turning the judge on and off](guides/building-use-cases.md#turning-the-judge-on-and-off)), or the guardrail blocked the answer.
- **`guardrailIntervened: true`** means the Bedrock guardrail blocked the question or the answer, and `answer` is its blocked message. A blocked answer isn't judged, sent for human review, cached or added to the conversation; it is recorded in the audit log.
- **A cached answer** has `"cached": true` and no `judgeScore`.
- **An answer sent to human review** ([when that happens](guides/building-use-cases.md#when-an-answer-goes-to-human-review)) isn't returned. The response says so instead:

```json
{
  "requestId": "uuid", "useCaseId": "hr-assistant", "sessionId": "uuid",
  "answer": "Your question has been escalated for expert review. You will receive a verified answer shortly.",
  "escalated": true,
  "estimatedResponseTime": "15 minutes"
}
```

**`strands` and `pipeline` answer asynchronously**, because an agent or a chain of steps can take longer than API Gateway's 29-second limit. The question returns `202` straight away; get the answer by polling ([below](#getting-an-async-answer)) or have it pushed to a WebSocket connection:

```json
{
  "requestId": "uuid", "useCaseId": "research-assistant", "sessionId": "uuid",
  "status": "running",
  "message": "Your request is being processed. Poll GET /query/{requestId} for the result."
}
```

If the use case's semantic cache has an answer, an async use case returns it straight away instead, with `200` and `"cached": true`.

**Refusals:** `400` when `query` is missing or pre-validation rejects the question, `404` for an unknown or inactive use case, `429` when the caller's, the use case's or the deployment's daily token budget is used up ([Cost Budget Exhaustion](runbooks/cost-budget-exhaustion.md)), and `503` while the platform's AI is switched off.

---

## Getting an async answer

`GET /query/{requestId}`

Poll every few seconds until `status` is no longer `RUNNING`. Results are kept for 24 hours.

| `status` | HTTP | What else is in the body |
|---|---|---|
| `RUNNING` | `202` | Nothing yet |
| `COMPLETED` | `200` | `answer`, `sources`, `judged`, `judgeScore` and `guardrailIntervened`, as for `simple-rag` |
| `ESCALATED` | `200` | `answer` saying the question has gone to an expert, `escalated: true` |
| `FAILED` | `200` | `error`, such as `"Agent execution failed. Please retry your request."` |

Every body also has `requestId`, `useCaseId`, `sessionId` and `completedAt`. An unknown or expired `requestId` returns `404`.

---

## Use case registry

Registering, changing and removing use cases. Changes take effect on the next question, with no deploy. [Building use cases](guides/building-use-cases.md) explains the settings in context.

| Request | Body | Returns |
|---|---|---|
| `GET /registry` | — | `200` with `useCases` (every active use case, sorted by display name) and `count` |
| `POST /registry` | The use case's fields (below) | `201` with the stored use case. `409` if an active use case has the same ID; a deregistered one is replaced |
| `GET /registry/{useCaseId}` | — | `200` with the use case, or `404` |
| `PUT /registry/{useCaseId}` | Only the fields to change | `200` with `useCaseId` and `updatedAt`. `409` if the use case doesn't exist. `useCaseId` can't be changed |
| `DELETE /registry/{useCaseId}` | — | `200` with `active: false`. The record stays, so `POST` can register it again |

A field with the wrong type or an unknown value is rejected with `400`, naming the field.

**Fields.** Only `useCaseId` and `runtime` are required, and `pipeline` for a pipeline. A setting you leave out uses the deployment's value from [`env.<env>.json`](configuration.md), where there is one.

| Field | Type | Default | Description |
|---|---|---|---|
| `useCaseId` | string | — | The use case's ID: used in requests, as its documents' folder and, by default, as its knowledge index. Can't be changed |
| `runtime` | `simple-rag` \| `strands` \| `pipeline` | — | How it answers ([choosing a runtime](architecture/runtimes.md)) |
| `displayName`, `description`, `category`, `tags` | string, string, string, list | the ID, empty | Shown in UIs and returned by the registry |
| `systemPrompt` | string | — | The model's instructions, written inline |
| `promptId`, `promptVersion` | string | —, `"1"` | Instructions from Bedrock Prompt Management instead ([prompt management](guides/building-use-cases.md#prompt-management)) |
| `knowledgeIndexName` | string | the `useCaseId` | Where its documents are kept and searched ([knowledge indexes](guides/building-use-cases.md#knowledge-indexes)) |
| `vectorStoreBackend` | `s3vectors` \| `bedrock-kb` | the deployment's | A different backend for this use case, one the deployment created ([per-use-case backends](configuration.md#per-use-case-backends)) |
| `ragTopK` | number | `ragTopK` | How many passages retrieval returns |
| `chunkStrategy` | `fixed` \| `semantic` \| `hierarchical` | `defaultChunkStrategy` | How its documents are split when ingested |
| `modelId` | string | `bedrockModelId` | The model that answers |
| `fallbackModelId` | string | `fallbackModelId` | The model tried when that one fails |
| `maxTokens` | number | `maxTokens` | The longest answer, in tokens |
| `guardrailId` | string | the deployment's guardrail | A different Bedrock guardrail |
| `strandsAgentFunctionName` | string | — | `strands` only: the agent Lambda to run. Without it, the agent runs in the shared AgentCore container |
| `pipeline` | list of `{stepId, useCaseId, description}` | — | `pipeline` only: the steps, in order ([building a pipeline](guides/building-use-cases.md#building-a-pipeline-use-case)) |
| `enableLlmJudge` | boolean | `true` | Have the judge score each answer ([which settings to use](guides/building-use-cases.md#which-settings-to-use)) |
| `judgeGroundingMode` | `grounded` \| `coherence` | `grounded` | How strictly the judge checks answers ([grounding modes](guides/building-use-cases.md#grounding-modes)) |
| `judgeConfidenceThreshold` | number, 1–5 | `judgeConfidenceThreshold` | The lowest score the use case accepts ([confidence thresholds](guides/building-use-cases.md#confidence-thresholds)) |
| `enableHitlEscalation` | boolean | `true` | Send answers scored below the threshold to human review |
| `judgePromptId`, `judgePromptVersion` | string | —, `"1"` | A [custom judge prompt](guides/building-use-cases.md#per-use-case-judge-prompts) |
| `enableSemanticCache` | boolean | `true` | Answer repeat questions from the semantic cache |
| `similarityThreshold` | number, 0–1 | `similarityThreshold` | How close a question must be to a cached one to use its answer |
| `enableConversationMemory` | boolean | `enableConversationMemory` | Keep the conversation, so follow-up questions make sense |
| `maxConversationTurns` | number | `maxConversationTurns` | How many turns of the conversation are kept |
| `enableStreaming` | boolean | `enableStreaming` | `simple-rag` only: stream the answer over the WebSocket as it's written |
| `dailyTokenBudget` | number | no cap | Tokens a day across all the use case's users; `0` means no cap ([cost budgets](guides/building-use-cases.md#cost-budgets)) |
| `active` | boolean | `true` | `PUT` only: `false` deregisters it, like `DELETE` |

`enableLlmJudge`, `enableHitlEscalation` and `enableSemanticCache` can only turn a feature off for the use case: when the deployment has it off, it's off for every use case.

---

## Human review

For reviewers: the answers the judge scored below a use case's confidence threshold. [HITL Queue Management](runbooks/hitl-queue-management.md) covers running the queue.

| Request | Returns |
|---|---|
| `GET /hitl` | `200` with `items` (the reviews waiting for a decision) and `count` |
| `GET /hitl/{reviewId}` | `200` with the review: the question, the draft answer, the judge's score and reasoning, and the sources. `404` if it doesn't exist |
| `PUT /hitl/{reviewId}` | `200` with `reviewId` and the new `status`, `APPROVED` or `REJECTED` |

`PUT /hitl/{reviewId}` takes:

| Body field | Type | Required | Description |
|---|---|---|---|
| `action` | `approve` \| `reject` | Yes | The decision |
| `correctedAnswer` | string | No | With `approve`: the answer the user gets, in place of the draft. It's also added to the use case's knowledge, so the same question is answered correctly next time |
| `reviewerNotes` | string | No | Notes kept with the review |

A review already decided returns `409`, as does a decision made in the first seconds after an escalation, before the review is ready: try again.

---

## Erasing a session

`DELETE /sessions/{sessionId}` deletes what the platform keeps about one conversation, for a user's right to erasure (GDPR Article 17): its conversation turns, and, when AgentCore Memory is in use, the caller's events in the session and the memories AgentCore extracted from them. AgentCore Memory is filed under the caller's user ID, so a caller can only erase their own.

```json
{ "deleted": true, "sessionId": "3f2a…", "memoryEventsDeleted": 4, "memoriesDeleted": 2 }
```

A session with nothing left to delete returns the same response with zero counts. A failure returns `500` and is safe to retry. AgentCore extracts memories a few minutes after each turn, so a memory still being extracted when the request arrives is missed; send it again a few minutes after the last question to delete that too. Audit records and human reviews aren't deleted: [What an erasure request deletes](runbooks/managing-users.md#what-an-erasure-request-deletes) lists what stays and for how long.
