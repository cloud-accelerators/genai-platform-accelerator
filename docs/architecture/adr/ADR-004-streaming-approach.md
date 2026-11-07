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
