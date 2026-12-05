---
name: add-runtime
description: Scaffold a new runtime adapter (e.g. LangGraph, CrewAI) for the Accelerator runtime router, following the standard runtime contract. Use when adding a runtime alongside simple-rag, strands, managed-agent and pipeline.
---

Scaffold a new runtime adapter for the Accelerator runtime router.

## Context

The runtime router dispatches to one of four runtimes: `simple-rag` (sync), and `strands`, `managed-agent` and `pipeline` (async, via the `<appName>-agent-execution` Step Functions state machine — ADR-011). First decide which path the new runtime takes:

- **Sync** — can always answer well inside the 29-second API Gateway timeout. The router invokes it directly and runs judge / cache / audit itself
- **Async** — may take longer. The router returns 202, the SFN runs `agent-dispatcher` → your runtime → `async-postprocessor`, and the client polls `GET /query/{requestId}` (or gets a WebSocket push)

To add it:
- Create `src/services/runtimes/{name}/src/handler.py` (+ `tests/conftest.py`, `tests/test_handler.py`)
- Add `"{name}"` to `VALID_RUNTIMES` in `src/services/use-case-registry/src/handler.py`, plus any runtime-specific validation
- Sync: register it in `RUNTIME_FN_MAP` in `src/services/runtime-router/src/handler.py`, reading `RUNTIME_{NAME_UPPER}_FN`
- Async: add it to `ASYNC_RUNTIMES` in the router **and** add a branch in `src/services/agent-dispatcher/src/handler.py`
- Add the CDK Lambda definition to `src/infra/lib/stacks/orchestration.ts`, pass its name as an env var to the router (sync) or agent-dispatcher (async), and grant invoke
- Update `README.md`, `CLAUDE.md`, `docs/guides/choosing-a-runtime.md` (comparison table and decision guide) and `docs/guides/building-use-cases.md`, and the `add-use-case` skill's runtime list
- A new runtime is an architecture decision — write an ADR in `docs/architecture/adr/`

## Standard contract — every runtime MUST follow this

### Input (from router)
```python
{
  "requestId":           str,
  "query":               str,
  "userId":              str,
  "callerGroups":        list,    # the caller's groups, for the caller assertion sent to tools (ADR-025)
  "useCaseId":           str,
  "runtime":             str,
  "useCaseConfig":       dict,    # full registry record
  "activeModel":         str,
  "fallbackModel":       str,
  "guardrailId":         str,
  "ragTopK":             int,
  "maxTokens":           int,
  "conversationHistory": list,    # Bedrock Converse format
  "longTermMemories":    list,    # AgentCore Memory, when enabled
  "enableStreaming":     bool,
  "sessionId":           str | None,
  "connectionId":        str | None,  # WebSocket push target
  # ...plus post-processing flags used by async-postprocessor — ignore them
}
```

The full payload is `runtime_request`, built in step 7 ("Dispatch runtime") of `src/services/runtime-router/src/handler.py`.

### Output (to router / async-postprocessor)
```python
{
  "answer":       str,       # REQUIRED
  "sources":      [str],     # REQUIRED (may be empty)
  "chunks":       [dict],    # REQUIRED for judge — [{text, source}]
  "inputTokens":  int,
  "outputTokens": int,
  "error":        str | None # set this instead of raising if recoverable
}
```

The router (sync) or async-postprocessor (async) handles: caching, judging, HITL, audit logging, cost recording.
The runtime only needs to: retrieve context (if any) and generate an answer.

## Template

```python
"""
{Name} Runtime — {one-line role}.

{Description. Best for: {use cases}.}
"""

import os
import sys

sys.path.insert(0, "/opt/python")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../../shared/src"))

from aws_lambda_powertools.metrics import MetricUnit
from aws_lambda_powertools.utilities.typing import LambdaContext
from utils import invoke_model, logger, metrics, tracer


@tracer.capture_lambda_handler
@logger.inject_lambda_context(log_event=False)
@metrics.log_metrics(capture_cold_start_metric=True)
def handler(event: dict, context: LambdaContext) -> dict:
    request_id = event.get("requestId", "")
    logger.append_keys(request_id=request_id,
                       use_case_id=event.get("useCaseId", ""), runtime="{name}")

    try:
        # ... implementation — call invoke_model(..., fallback_model_id=event["fallbackModel"]) ...

        metrics.add_metric("{Name}RuntimeInvocations", MetricUnit.Count, 1)
        return {
            "answer":       answer,
            "sources":      sources,
            "chunks":       chunks,
            "inputTokens":  input_tokens,
            "outputTokens": output_tokens,
        }

    except Exception:
        logger.exception("{name}_runtime_error")
        return {"error": "{Name} runtime failed", "answer": "",
                "sources": [], "chunks": []}
```
