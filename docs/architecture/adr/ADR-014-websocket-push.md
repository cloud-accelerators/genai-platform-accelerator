# ADR-014: WebSocket Push for Async Agent Results

**Date:** 15 Sep 2026  
**Status:** Accepted  
**Deciders:** Platform Engineering  
**Requirement:** FR-8 in the [requirements](../../requirements.md)

---

## Context

The `bedrock-agent` and `strands` runtimes are async: the router starts a Step Functions execution and returns 202 without waiting for the agent, to avoid the API Gateway 29-second hard timeout. The initial implementation wrote the finished result to `accelerator-async-results` (DynamoDB, TTL 24 h) and exposed a `GET /query/{requestId}` polling endpoint via the `query-status` Lambda.

Polling works but has two problems for interactive clients:

1. **Waste.** Each poll is a Lambda invocation and a DynamoDB read, most of which return `PENDING`. An agent that takes 45 seconds generates 15+ wasted round trips at a 3-second interval.
2. **Latency.** Polling interval is artificial delay — the client does not learn the result is ready until the next tick fires.

The Accelerator already has a WebSocket API (API Gateway `@connections` + `ws-handler` Lambda for `$connect`/`$disconnect`) deployed for streaming `simple-rag` tokens. Reusing the same connection to push async results eliminates both problems.

---

## Decision

`async-postprocessor` pushes the finished result directly to the client's WebSocket connection if one is active when the Step Functions task completes. Polling via `query-status` remains supported as the fallback path.

**How it works:**

1. The client opens a WebSocket connection (`$connect`) before or immediately after submitting the query. The `ws-handler` Lambda stores the `connectionId` in DynamoDB against the user's session.
2. The client sends `POST /query` with the async runtime. The router records the `connectionId` alongside the pending execution in `accelerator-async-results`.
3. When `async-postprocessor` finishes (judge + cache + audit), it attempts a `POST /@connections/{connectionId}` via the API Gateway Management API to push the result to the open connection.
4. The result is also written to `accelerator-async-results` regardless — the DDB record is the source of truth.
5. If the connection is stale or the push fails (client disconnected), `async-postprocessor` catches the `GoneException` and continues without error. The client can fall back to polling.

`agent-failure-handler` (the SFN catch state) follows the same pattern: it pushes a `FAILED` result to the WebSocket connection and writes to DDB.

```mermaid
flowchart TD
    subgraph happy ["WebSocket push (interactive client)"]
        A["Client opens WebSocket\n(ws-handler stores connectionId)"]
        B["POST /query → 202\n(router records connectionId)"]
        C["SFN: agent-dispatcher → runtime → async-postprocessor"]
        D["async-postprocessor:\njudge · cache · audit\nPOST /@connections/{connectionId}"]
        E["Client receives result\nover existing WebSocket"]
        A --> B --> C --> D --> E
    end

    subgraph fallback ["Polling fallback (batch / disconnected client)"]
        F["POST /query → 202"]
        G["SFN runs…"]
        H["async-postprocessor:\njudge · cache · audit\nwrite accelerator-async-results DDB"]
        I["Client polls GET /query/{requestId}\nuntil status = COMPLETED"]
        F --> G --> H --> I
    end

    D -->|"GoneException\n(stale connection)"| H
```

---

## Options considered

| Option | Why rejected |
|---|---|
| Long-polling (`query-status` holds the connection) | Lambda cannot hold open an API Gateway connection beyond 29 s; does not solve the problem |
| Polling only (prior state) | Wasteful and adds artificial latency for interactive clients |
| SNS notification | Good for human notification (email, mobile push); not suitable for programmatic clients waiting on a response in a UI |
| SQS | Pull model — no better than polling; adds a queue to manage |

---

## Consequences

**Benefits:**
- Interactive clients receive results with no polling overhead and no artificial delay
- `agent-failure-handler` can push failure state immediately — no need for the client to poll until TTL
- Reuses existing WebSocket infrastructure — no new API Gateway or connection plumbing

**Trade-offs:**
- Clients that want push must manage WebSocket reconnection (network drop, tab hide/restore). The polling path is always available as a fallback.
- `async-postprocessor` must handle `GoneException` from the Management API cleanly — a stale connection must not fail the SFN task
- The `connectionId` must be passed through the execution chain (`router → SFN input → async-postprocessor`) — adds a field to the SFN payload contract

**Security (added 03 Nov 2026):**
- `$connect` was originally unauthenticated, and the router pushed to any `connectionId` a caller named. `$connect` now requires the same sign-in as the REST API (a JWT in the `token` query parameter for `cognito` and `oidc`, SigV4 for `iam`), the connection is stored against the caller's ID, and the router only pushes to a connection the requesting user owns.
- The WebSocket API isn't created with the private network modes, since API Gateway can't make it private ([ADR-008](ADR-008-network-mode.md)), nor with `api-key` auth, which has no per-user identity. Polling covers those deployments.
- `simple-rag` token streaming uses the same connection, so it doesn't happen in those deployments either: `enableStreaming` has no effect and the answer comes back whole in the `POST /query` response.
- In `regional-waf`, AWS WAF is attached to the REST API stage only; WAF can't be attached to a WebSocket API. The WebSocket API is protected by the `$connect` sign-in, connection ownership, and a `$default` route that only replies with the connection ID.

**Invariants:**
- `accelerator-async-results` is always written, regardless of whether the push succeeds. It is the authoritative record of the result.
- The polling endpoint (`GET /query/{requestId}`) always works. Push is additive, not a replacement.
- WebSocket connections are not required for async queries — a client that only polls is fully supported.
