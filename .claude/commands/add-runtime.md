Scaffold a new runtime adapter for the Accelerator runtime router.

## Context

The runtime router dispatches to one of three runtimes. To add a fourth:
- Create `services/runtimes/{name}/src/handler.py`
- Register it in `RUNTIME_FN_MAP` in `services/runtime-router/src/handler.py`
- Add the CDK Lambda definition to `infra/lib/stacks/orchestration.ts`
- Add the env var `RUNTIME_{NAME_UPPER}_FN` to the router's environment

## Standard contract — every runtime MUST follow this

### Input (from router)
```python
{
  "requestId":           str,
  "query":               str,
  "userId":              str,
  "useCaseId":           str,
  "useCaseConfig":       dict,    # full registry record
  "activeModel":         str,
  "guardrailId":         str,
  "ragTopK":             int,
  "maxTokens":           int,
  "conversationHistory": list,    # Bedrock Converse format
  "enableStreaming":     bool,
  "sessionId":           str | None,
}
```

### Output (to router)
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

The router handles: caching, judging, HITL, audit logging, cost recording.
The runtime only needs to: retrieve context (if any) and generate an answer.

## Template

```python
"""
{Name} Runtime

{Description}

Best for: {use cases}
"""

import os, sys, json
sys.path.insert(0, "/opt/python")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../../shared/src"))

from utils import logger, tracer, metrics
from aws_lambda_powertools.metrics import MetricUnit
from aws_lambda_powertools.utilities.typing import LambdaContext


@tracer.capture_lambda_handler
@logger.inject_lambda_context(log_event=False)
@metrics.log_metrics(capture_cold_start_metric=True)
def handler(event: dict, context: LambdaContext) -> dict:
    request_id = event.get("requestId", "")
    logger.append_keys(request_id=request_id, runtime="{name}")

    try:
        # ... implementation ...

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
