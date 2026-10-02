Scaffold a new Lambda function following Accelerator conventions.

## What to do

1. Ask for: function name (kebab-case), purpose in one sentence, trigger type (API / S3 / SQS / EventBridge / direct invoke)
2. Create the following files:
   - `services/{name}/src/handler.py`
   - `services/{name}/requirements.txt`
   - `services/{name}/tests/test_{name_underscored}.py`
3. Add the Lambda to the appropriate CDK stack

## handler.py template to follow

```python
"""
{FunctionName} Lambda

{one-paragraph description of what it does and why}
"""

import os
import sys
import json

sys.path.insert(0, "/opt/python")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../shared/src"))

from utils import logger, tracer, metrics, success, error
# import other utils as needed: get_dynamodb_resource, get_s3_client, etc.

from aws_lambda_powertools.metrics import MetricUnit
from aws_lambda_powertools.utilities.typing import LambdaContext


@tracer.capture_lambda_handler
@logger.inject_lambda_context(log_event=False)
@metrics.log_metrics(capture_cold_start_metric=True)
def handler(event: dict, context: LambdaContext) -> dict:
    logger.info("{function_name}_start")

    try:
        # implementation

        metrics.add_metric("{FunctionName}Invocations", MetricUnit.Count, 1)
        return success({"result": "ok"})

    except Exception:
        logger.exception("{function_name}_error")
        metrics.add_metric("{FunctionName}Errors", MetricUnit.Count, 1)
        return error("Internal server error", 500)
```

## requirements.txt template

```
boto3>=1.34.0
botocore>=1.34.0
aws-lambda-powertools[all]>=3.29.0
```

## CDK addition

Add to the appropriate stack in `infra/lib/stacks/`. Always include:
- `layers: [powertoolsLayer]`
- `role: fo.lambdaRole`
- `environment: sharedEnv` (or spread + additions)
- Correct `timeout` and `memorySize` for the workload

## Test template

```python
import sys, os, pytest
from unittest.mock import MagicMock, patch

sys.path.insert(0, ...)
os.environ.setdefault("POWERTOOLS_SERVICE_NAME", "accelerator-test")
os.environ.setdefault("POWERTOOLS_METRICS_NAMESPACE", "GenAIAccelerator")

def test_handler_success(...):
    ...

def test_handler_error(...):
    ...
```
