---
name: write-test
description: Write co-located pytest unit tests for an Accelerator Lambda — happy paths, error branches, validation and metrics, mocked without AWS credentials. Use when adding or improving tests for a handler.
---

Write unit tests for an Accelerator Lambda function.

## What to do

1. Ask which Lambda to test (or accept a file path)
2. Read the handler file
3. Identify: all happy paths, all error branches, all validation logic, all metric emissions
4. Write tests covering all of these
5. Place in the Lambda's own folder: `src/services/{lambda}/tests/test_handler.py` (runtimes: `src/services/runtimes/{name}/tests/`). Add a `tests/conftest.py` copied from another Lambda if it doesn't have one — it puts `../src` and `../../shared/src` on `sys.path` and clears the cached `handler` module between tests, so import `handler` inside each test
6. Run with `cd src/services && pytest {lambda}/tests/`, and `ruff check` on the folder: it checks the tests too, including import order (put `patch` in the file's imports, not inside a test)

## Testing patterns for this codebase

### Mocking boto3 clients
Most handlers create their clients at module level (`comprehend = boto3.client("comprehend")`, `_table = get_dynamodb_resource().Table(...)`), so replace the handler's attribute after importing it:
```python
def test_something(monkeypatch):
    import handler
    client = MagicMock()
    client.detect_dominant_language.return_value = {"Languages": [{"LanguageCode": "en", "Score": 0.99}]}
    monkeypatch.setattr(handler, "comprehend", client)
```
A handler that calls `get_dynamodb_resource()` when it runs can be patched at that name instead:
```python
from unittest.mock import MagicMock, patch

def test_something(monkeypatch):
    mock_table = MagicMock()
    mock_table.get_item.return_value = {"Item": {"key": "value"}}
    with patch("handler.get_dynamodb_resource") as mock_db:
        mock_db.return_value.Table.return_value = mock_table
        result = handler.handler(event, _ctx())  # MagicMock context with function_name set
```

### Mocking invoke_model (Bedrock)
```python
def test_with_bedrock(monkeypatch):
    import handler
    # patch the name the handler imported, not utils itself
    monkeypatch.setattr(handler, "invoke_model", lambda *a, **kw: {
        "content": "mocked answer",
        "usage": {"inputTokens": 100, "outputTokens": 50},
        "stopReason": "end_turn",
        "modelUsed": "test-model",
    })
```

### Mocking Lambda invocations (for router tests)
The router reads each Lambda's name from an env var (`CIRCUIT_BREAKER_FN`, `PRE_VALIDATION_FN`, `SEMANTIC_CACHE_FN`, `LLM_JUDGE_FN`, …), so key the mock on the names the test sets.
```python
def mock_invoke(fn_name, payload):
    responses = {
        os.environ["CIRCUIT_BREAKER_FN"]: {"enableAI": True, "activeModel": "..."},
        os.environ["PRE_VALIDATION_FN"]:  {"valid": True},
    }
    return responses.get(fn_name, {})

monkeypatch.setattr(handler, "_invoke", mock_invoke)
```

### Checking metrics
```python
with patch.object(handler.metrics, "add_metric") as add_metric:
    handler.handler(event, _ctx())
add_metric.assert_called_once_with("PreValidationPassed", handler.MetricUnit.Count, 1)
```

### Required env vars in every test file
Set these at module level, before any test imports `handler`.
```python
import os
os.environ.setdefault("POWERTOOLS_SERVICE_NAME",     "accelerator-test")
os.environ.setdefault("POWERTOOLS_METRICS_NAMESPACE","GenAIAccelerator")
os.environ.setdefault("EMBEDDING_MODEL_ID",          "amazon.titan-embed-text-v2:0")
os.environ.setdefault("BEDROCK_MODEL_ID",            "test-model")
# Add any table/queue names the Lambda reads from os.environ
```

## What to test

For every Lambda:
- ✅ Happy path returns correct shape
- ✅ Missing required input returns appropriate error
- ✅ External service error is caught and returns error shape (never raises)
- ✅ Validation logic rejects invalid inputs
- ✅ Correct status codes (200, 400, 403, 404, 429, 503)

For the router specifically:
- ✅ Circuit breaker open → 503
- ✅ Budget exceeded → 429
- ✅ Pre-validation fail → 400
- ✅ Unknown use case → 404
- ✅ Caller not in the use case's allowedGroups → 403
- ✅ Async runtime (strands / managed-agent / pipeline) → 202, SFN started
- ✅ Judge below threshold → escalated response
- ✅ Cache hit → cached:true, no runtime invoked

## Do NOT test

- CDK stacks — those have their own Jest tests in `src/infra/tests/`
- Actual Bedrock model quality — that's what the nightly evaluation (`src/services/evaluation`) is for
- DynamoDB data consistency — use moto if you need realistic DDB behaviour
