# API reference

Every endpoint needs the caller to be signed in the way the deployment's `authMode` sets: a Cognito or OIDC JWT in `Authorization: Bearer {token}`, a SigV4-signed request (`iam`), or an API key in `x-api-key` (`api-key`). See [Auth mode](configuration.md#auth-mode) in the configuration reference.

Two example frontends in `src/frontend/` demonstrate how to consume these endpoints — `use-case-chat` (chat with any registered use case) and `hitl-review` (reviewer interface). These are reference implementations only; you are expected to build your own UI or client against the API. To run them against a deployment, see [Example frontends](guides/example-frontends.md).

## Inference

| Method | Path | Description |
|---|---|---|
| `POST` | `/query?useCaseId={id}` | Submit a query — returns answer, sources, judgeScore |

## Use case registry (admin/platform)

| Method | Path | Description |
|---|---|---|
| `GET` | `/registry` | List all active use cases |
| `POST` | `/registry` | Register a use case, or re-register a deregistered one (`409` if one with that ID is active) |
| `GET` | `/registry/{useCaseId}` | Get use case configuration |
| `PUT` | `/registry/{useCaseId}` | Update use case configuration |
| `DELETE` | `/registry/{useCaseId}` | Deregister a use case (soft delete) |

## Async results and human review

| Method | Path | Description |
|---|---|---|
| `GET` | `/query/{requestId}` | Poll async agent execution result (strands / pipeline) |
| `GET` | `/hitl` | List pending human review items |
| `GET` | `/hitl/{reviewId}` | Get a specific review item |
| `PUT` | `/hitl/{reviewId}` | Approve or reject a review item |
| `DELETE` | `/sessions/{sessionId}` | GDPR Article 17 — delete a session's conversation turns, and the caller's AgentCore Memory events in it with the memories extracted from them ([below](#erasing-a-session)) |

**Query response:**
```json
{
  "requestId": "uuid",
  "useCaseId": "hr-assistant",
  "sessionId": "uuid",
  "runtime": "simple-rag",
  "answer": "Full-time employees receive 25 days...",
  "sources": ["s3://genai-accelerator-knowledge-.../hr-policy.pdf"],
  "judged": true,
  "judgeScore": 4,
  "cached": false,
  "guardrailIntervened": false
}
```

`judged` says whether the LLM-as-Judge scored the answer. When it's `false`, `judgeScore` is `null`: the judge is turned off for the use case ([turning the judge on and off](guides/building-use-cases.md#turning-the-judge-on-and-off)), or the guardrail blocked the answer. When the Bedrock guardrail blocks the question or answer, `answer` is the guardrail's blocked message, `guardrailIntervened` is `true`, `judged` is `false` and `judgeScore` is `null`. A blocked answer isn't judged, sent for human review, cached or added to the conversation history; it is recorded in the audit log.

**Async runtimes** (`strands`, `pipeline`) return HTTP 202, or `200` with `"cached": true` when the answer comes from the use case's semantic cache. Poll `GET /query/{requestId}` until `status` is `COMPLETED`, `ESCALATED` or `FAILED`, or include `"connectionId"` in the POST body for WebSocket push delivery. The WebSocket connection is signed in like the REST API, and results only go to the caller's own connection. It's only available with `networkMode: "regional-waf"` and an auth mode other than `api-key`. See [Building use cases](guides/building-use-cases.md#real-time-results-websocket-push) for the WebSocket flow.

**Idempotency:** send `X-Idempotency-Key: <uuid>` on `POST /query` for sync runtimes. If the same key is received within 5 minutes from the same user, the original response is returned without re-running inference. Use this to safely retry on network timeouts.

**GET /query/{requestId} — failed async response:**
```json
{ "requestId": "uuid", "status": "FAILED", "error": "Agent execution failed. Please retry your request." }
```

## Erasing a session

`DELETE /sessions/{sessionId}` deletes what the platform keeps about one conversation, for a user's right to erasure (GDPR Article 17): its conversation turns, and, when AgentCore Memory is in use, the caller's events in the session and the memories AgentCore extracted from them. AgentCore Memory is filed under the caller's user ID, so a caller can only erase their own.

```json
{ "deleted": true, "sessionId": "3f2a…", "memoryEventsDeleted": 4, "memoriesDeleted": 2 }
```

A session with nothing left to delete returns the same response with zero counts. A failure returns `500` and is safe to retry. AgentCore extracts memories a few minutes after each turn, so a memory still being extracted when the request arrives is missed; send it again a few minutes after the last question to delete that too. Audit records and human reviews aren't deleted: [What an erasure request deletes](runbooks/managing-users.md#what-an-erasure-request-deletes) lists what stays and for how long.
