# ADR-013: Pipeline Runtime Does Not Support Token Streaming

**Date:** 15 Sep 2026  
**Status:** Accepted  
**Deciders:** Platform Engineering  
**Requirement:** FR-5 in the [requirements](../../requirements.md)

---

## Context

The `simple-rag` runtime supports token-by-token streaming via WebSocket (ADR-004). The `bedrock-agent` runtime also supports streaming — the Bedrock Agent event stream is already token-granular, so forwarding chunks to the WebSocket connection is straightforward. The question of whether `pipeline` should also support streaming was raised when `bedrock-agent` gained it.

The `pipeline` runtime executes a sequence of registered use cases, where each step's output becomes the next step's input. A pipeline with three steps might execute: `simple-rag` (research) → `simple-rag` (analysis) → `strands` (synthesis).

## Decision

The `pipeline` runtime does not support token streaming. It remains async-only — result delivered via WebSocket push or polling when all steps complete.

## Rationale

**The UX contract is undefined.** With a single runtime, streaming means "here are the answer tokens as they are generated." With multiple sequential steps, it is unclear what to stream:

- Stream the final step only? The client sees nothing for minutes while steps 1–N run.
- Stream all steps? The client receives interleaved fragments from different agents with no clear narrative structure.
- Stream with step separators? Requires a new client-side protocol that no existing consumer implements.

There is no established answer for what "streaming a pipeline" means from a user perspective, and inventing a protocol without real usage to validate it would produce something nobody uses.

**Complexity is disproportionate to benefit.** A streaming implementation would require:
1. Threading `connectionId` into each step's invocation payload
2. Coordinating which step is "active" at any given moment
3. Sending inter-step signals (e.g. `{"type": "step-start", "step": 2}`) so the client can render progress
4. Handling partial failure mid-stream (step 2 fails after step 1 has already streamed tokens)

This is a non-trivial protocol design problem in addition to an implementation problem. The effort-to-value ratio is poor compared to the alternatives below.

**The async push pattern is a good substitute.** Pipeline use cases are inherently longer-running (sum of all step latencies). Users of pipeline use cases already accept that answers take time. Delivering the complete result via WebSocket push when all steps finish is a well-understood pattern and does not require new client logic.

## Alternatives rejected

**Stream final step only**: Clients would see no output for the full duration of steps 1–N, then suddenly receive a token stream for the last step. This provides worse perceived performance than simply waiting for the push — the user knows something is happening with a push, but silence followed by sudden streaming is disorienting.

**Stream all steps with separators**: Requires a new event protocol (`step-start`, `step-end`, `step-error`) that no current Accelerator client supports. Deferred until real usage establishes what clients actually need.

## Consequences

- `pipeline` remains async-only; result delivered via WebSocket push or `GET /query/{requestId}` polling
- No client-side changes required for pipeline use cases
- If streaming per-step becomes a genuine requirement from adopters, the right approach is a new event protocol designed around real usage — not a retrofit of the current chunk-push model
