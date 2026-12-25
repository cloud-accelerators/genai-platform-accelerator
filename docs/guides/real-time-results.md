# Real-time results

This guide picks up once a use case is registered and answering, and covers getting its answers as soon as they're ready. The async runtimes, `strands`, `managed-agent` and `pipeline`, return HTTP 202 without waiting for the agent, unless the answer comes from the use case's semantic cache, when they return `200` with `"cached": true`. Without WebSocket, clients must poll `GET /query/{requestId}`. The Accelerator WebSocket API eliminates polling.

## When it's available

The WebSocket API only exists where it can be secured. API Gateway can't make a WebSocket API private and AWS WAF can't be attached to one, so it isn't created with `networkMode` `private` or `private-alb-waf`, nor with `authMode: "api-key"`, which has no per-user identity to tie a connection to. There, clients poll `GET /query/{requestId}`. The `WsApiUrl` stack output only exists when it's created.

## How to use it

**Step 1 — Connect** to the WebSocket URL (the Orchestration stack's `WsApiUrl` output), signed in the same way as the REST API:

- `cognito` and `oidc` auth modes: pass the same token you send to the REST API, the Cognito ID token or your IdP's token, as the `token` query parameter. Browsers can't set headers on a WebSocket connection.
- `iam` auth mode: sign the connection request with SigV4, as for the REST API.

```javascript
const ws = new WebSocket(`${wsApiUrl}?token=${idToken}`);
```

Here `wsApiUrl` is the `WsApiUrl` output, such as `wss://abc123.execute-api.<region>.amazonaws.com/live`, and `idToken` is the caller's token.

A connection without a valid token is refused with `401`. The token is only checked when the connection opens, so a connection stays open after the token expires.

**Then get the connection's ID.** API Gateway doesn't tell the client its connection ID, so send any message on the connection; the reply carries it:

```javascript
ws.onopen = () => ws.send(JSON.stringify({ action: "whoami" }));
ws.onmessage = (event) => {
  const message = JSON.parse(event.data);
  if (message.type === "connection") connectionId = message.connectionId;
};
```

`src/scripts/websocket_check.py` shows the whole flow in Python.

**Step 2 — Include `connectionId` in your REST query.** The commands here use the `API` and `TOKEN` that signing in as in [step 6 of Getting started](../getting-started.md#6-register-your-first-use-case) sets, with your use case's ID in place of `my-use-case`:

```bash
curl -X POST "${API}/query?useCaseId=my-use-case" \
  -H "Authorization: Bearer ${TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{
    "query": "Summarise the key findings from the annual report",
    "connectionId": "abc123def456"
  }'
```

It returns `202` without waiting for the agent, with the `requestId` and `"status": "running"`.

**Step 3 — Receive the result:**

```json
{
  "requestId":  "uuid",
  "status":     "COMPLETED",
  "useCaseId":  "my-use-case",
  "sessionId":  "uuid",
  "answer":     "The annual report highlights...",
  "sources":    ["documents/my-use-case/annual-report.pdf"],
  "judged":     true,
  "judgeScore": 4,
  "guardrailIntervened": false
}
```

If the answer goes to human review:
```json
{ "requestId": "uuid", "status": "ESCALATED", "escalated": true,
  "answer": "Your question has been escalated for expert review. You will receive a verified answer shortly." }
```

If the agent fails:
```json
{ "requestId": "uuid", "status": "FAILED", "error": "The answer couldn't be finished, and an action may already have been made. Check whether it was before asking again." }
```

These are the same results `GET /query/{requestId}` returns ([API reference](../api-reference.md#getting-an-async-answer)).

**The `connectionId` must be one you opened.** The router only pushes to a connection opened by the same signed-in user as the query; any other `connectionId` is ignored (logged as `ws_connection_not_owned`), and you get the result by polling as if you'd sent none.

**The `connectionId` is optional.** Without one, async requests return 202 and you poll. Include it only when you want push delivery.

## Streaming tokens (simple-rag)

`simple-rag` supports token-by-token streaming, **but only when the answer can't be sent for human review**. Once text has been streamed, it can't be taken back, so when the judge and human review are both on, as they are by default, nothing is sent until the judge has scored the whole answer: if it passes, the whole answer is sent over the WebSocket, and if not, only the review message ([streaming](../configuration.md#streaming)). To stream, all three of these are needed:

- **`enableStreaming: true` on the use case.** It's off by default, and there's no deployment setting
- **Human review or the judge off** for the use case. Low-scoring answers then go to users, not reviewers, and with the judge off answers aren't scored at all. The guardrail still checks them
- **A `connectionId`** in the POST body:
```bash
curl -X POST "${API}/query?useCaseId=my-use-case" \
  -H "Authorization: Bearer ${TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{"query": "A question your documents answer", "connectionId": "abc123def456"}'
```

For example, this turns streaming on for a registered use case, keeping the judge but turning human review off, with an administrator's token:
```bash
curl -X PUT "${API}/registry/my-use-case" \
  -H "Authorization: Bearer ${TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{"enableStreaming": true, "enableHitlEscalation": false}'
```

Token chunks arrive on the WebSocket connection as the model generates them, followed by the final result:
```json
{ "type": "chunk",  "text": "The annual " }
{ "type": "chunk",  "text": "leave policy..." }
{ "type": "done",   "inputTokens": 512, "outputTokens": 128 }
{ "requestId": "uuid", "useCaseId": "my-use-case", "answer": "...", "sources": ["..."], "judged": true, "judgeScore": 4, ... }
```

The last message is the same as the `POST /query` response, and has no `type`. When an answer isn't streamed, it's the only message. If the answer goes to human review, the only message is the review message, without any of the draft:
```json
{ "requestId": "uuid", "useCaseId": "my-use-case", "sessionId": "...", "status": "ESCALATED", "escalated": true, "answer": "Your question has been escalated for expert review. You will receive a verified answer shortly.", ... }
```

If the model fails before any text is sent, the fallback model is tried. If it fails after that, no `done` or `result` message is sent and the `POST /query` request returns an error, so the client should drop the partial answer.

If a part can't be sent, such as when the user refreshes the page or loses their network, no more parts and no `done` are sent. The answer is still finished, judged, saved to the conversation and counted towards the budgets, and the `POST /query` response has all of it. The result message is still sent, in case the connection is still open, as it can be after a throttled send. **So a client should always replace the parts it has with the result message's `answer`,** and never take parts without a `done` for the whole answer. `StreamSendFailed` counts sends that failed ([metrics](alarms-and-metrics.md)).

`strands`, `managed-agent` and `pipeline` do not support token streaming — they push the final result only when execution completes.

---

**Next:** to define use cases in CDK rather than in the admin console or through the API, [CDK constructs](cdk-constructs.md).
