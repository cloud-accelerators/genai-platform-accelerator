# ADR-004: Streaming via API Gateway WebSockets

**Date:** 15-09-2026  
**Status:** Accepted  
**Deciders:** Platform Engineering  
**Requirements:** FR-3 and FR-8 in the [requirements](../../requirements.md)

---

## Context

Synchronous Lambda + REST API cannot stream tokens. Users wait for the full
response before seeing anything — typically 10–20 seconds for a 2K-token answer.

## Decision

Add a **WebSocket API** (API Gateway) alongside the existing REST API.
Streaming is opt-in per use case (`enableStreaming: true`).

Flow:
1. Client opens WebSocket connection → receives `connectionId`
2. Client sends query including `connectionId`
3. Router passes `connectionId` to simple-rag runtime
4. Runtime calls `converse_stream` and pipes chunks via `postToConnection`
5. Client receives `{"type":"chunk","text":"..."}` events, then `{"type":"done"}`

The `bedrock-agent` runtime also supports streaming — the
Bedrock Agent event stream is already token-granular, so each chunk is
forwarded to the WebSocket connection as it arrives. `WS_CALLBACK_URL`
must be set in the Lambda environment (wired in CDK alongside the other
runtimes). See ADR-013 for the decision not to support streaming in the
`pipeline` runtime. `strands` streaming is on the roadmap (FR-71 in the [requirements](../../requirements.md)).

## Alternatives rejected

**SSE via REST**: Lambda response streaming requires Function URLs, not API
Gateway — incompatible with the Cognito authorizer pattern in use.

**Polling**: Poor UX. The streaming approach is worth the WebSocket complexity.

## Update (01-12-2026): answers that could be sent for review aren't streamed

Each part of an answer was sent for streaming before the judge scored it. If the
answer then went to human review, the user would already have seen the draft, and
the WebSocket wasn't told about the review. The stacks also didn't give `simple-rag`
permission to send WebSocket messages, so every attempt to stream failed before any
text was sent. It now has the permission, so streaming needs this rule.

The router now turns streaming off for a request when the judge and human review
are both on for it. It uses the same value to decide whether to escalate, so a
streamed answer can't be escalated. Once the judge passes the answer, the whole
answer is sent. If it's escalated, only the review message is sent.

The judge and human review are on by default. A use case can stream by setting its
own `enableStreaming` to `true` and turning off human review or the judge. Its
low-scoring answers then go to users, not reviewers.

**Rejected:**
- **Streaming the answer, then taking it back.** The user has already seen it,
  and a client can keep it.
- **Holding the parts back, then streaming them once the judge passes.** The wait
  is just as long, so this only looks like streaming.
- **Judging the answer as it's written.** The judge needs the whole answer, and
  earlier parts would already have been sent.

## Update (01-12-2026): the deployment setting is removed

The config had an `enableStreaming` setting for the whole deployment, but the stacks
never passed it to the router, so it did nothing. It's removed, and synth stops if a
config still has it. Each use case makes its own choice, and streaming is off unless
it sets `enableStreaming` to `true`. The router and the admin console no longer use
a deployment value, and `SimpleRagUseCase` now takes `enableStreaming`.

**Rejected: making the setting work.**
- **It would only have been a default, not an off switch,** because a use case's own
  value overrides it. A switch that stops all streaming would be separate work.
- **It could have started streaming where nobody chose it.** Many config files
  already said `true`. Turning the judge or human review off for the whole
  deployment, such as during an incident, could then have started streaming for
  every `simple-rag` use case that hadn't set its own value. Now only the use cases
  that chose streaming can start.
