Write unit tests for a Accelerator Lambda function.

## What to do

1. Ask which Lambda to test (or accept a file path)
2. Read the handler file
3. Identify: all happy paths, all error branches, all validation logic, all metric emissions
4. Write tests covering all of these
5. Place in `tests/unit/test_{lambda_name}.py`

## Testing patterns for this codebase

### Mocking boto3 clients
```python
from unittest.mock import MagicMock, patch

def test_something(monkeypatch):
    mock_table = MagicMock()
    mock_table.get_item.return_value = {"Item": {"key": "value"}}
    with patch("handler.get_dynamodb_resource") as mock_db:
        mock_db.return_value.Table.return_value = mock_table
        result = handler.handler(event, None)
```

### Mocking invoke_model (Bedrock)
```python
def test_with_bedrock(monkeypatch):
    monkeypatch.setattr("utils.invoke_model", lambda **kw: {
        "content": "mocked answer",
        "usage": {"inputTokens": 100, "outputTokens": 50},
        "stopReason": "end_turn",
    })
```

### Mocking Lambda invocations (for router tests)
```python
def mock_invoke(fn_name, payload):
    responses = {
        "accelerator-circuit-breaker": {"enableAI": True, "activeModel": "..."},
        "accelerator-pre-validation":  {"valid": True},
    }
    return responses.get(fn_name, {})

monkeypatch.setattr("handler._invoke", mock_invoke)
```

### Required env vars in every test file
```python
import os
os.environ.setdefault("POWERTOOLS_SERVICE_NAME",     "accelerator-test")
os.environ.setdefault("POWERTOOLS_METRICS_NAMESPACE","GenAIAccelerator")
os.environ.setdefault("EMBEDDING_MODEL_ID",          "amazon.titan-embed-text-v2:0")
os.environ.setdefault("BEDROCK_MODEL_ID",            "eu.anthropic.claude-sonnet-4-6")
# Add any table/queue names the Lambda reads from os.environ
```

## What to test

For every Lambda:
- ✅ Happy path returns correct shape
- ✅ Missing required input returns appropriate error
- ✅ External service error is caught and returns error shape (never raises)
- ✅ Validation logic rejects invalid inputs
- ✅ Correct status codes (200, 400, 404, 429, 503)

For the router specifically:
- ✅ Circuit breaker open → 503
- ✅ Budget exceeded → 429
- ✅ Pre-validation fail → 400
- ✅ Unknown use case → 404
- ✅ Judge below threshold → escalated response
- ✅ Cache hit → cached:true, no runtime invoked

## Do NOT test

- AWS infrastructure (CDK stacks) — those are integration tests, not unit tests
- Actual Bedrock model quality — that's what evaluation/ is for
- DynamoDB data consistency — use moto if you need realistic DDB behaviour
