---
name: add-lambda
description: Scaffold a new Python Lambda following Accelerator conventions — handler, co-located tests, CDK wiring and the project structure page. Use when adding a new Lambda function to src/services.
---

Scaffold a new Lambda function following Accelerator conventions.

## What to do

1. Ask for: function name (kebab-case), purpose in one sentence, trigger type (API / S3 / SQS / EventBridge / direct invoke / Step Functions task)
2. Create the following files:
   - `src/services/{name}/src/handler.py`
   - `src/services/{name}/tests/conftest.py` (copy from any existing Lambda, e.g. `src/services/semantic-cache/tests/conftest.py`)
   - `src/services/{name}/tests/test_handler.py`
   - `src/services/{name}/requirements.txt` — **only** if the Lambda needs packages beyond the Powertools layer and the Lambda runtime (`aws-lambda-powertools`, `boto3` and `botocore` are already provided — never list them). Pin each package to an exact version (`==`) and add the folder to the Lambdas' `pip` update's `directories` in `.github/dependabot.yml`
3. Add the Lambda to the appropriate CDK stack in `src/infra/lib/stacks/`, with its trigger (see "Wiring the trigger" below)
4. Add the Lambda to `docs/project-structure.md`, in order under `src/services/`
5. Run the checks a new Lambda touches: its tests, `ruff check`, `python src/scripts/type_check.py` (it finds the new folder by itself), and in `src/infra` `npx tsc --noEmit`, `npm run lint`, `npm test` and `npm run synth:ci`. The pre-push hook runs the whole gate

## handler.py template to follow

```python
"""
{FunctionName} Lambda — {one-line role}.

{Short paragraph: what triggers it and why it exists.}
"""

import os
import sys

sys.path.insert(0, "/opt/python")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../shared/src"))

from aws_lambda_powertools.metrics import MetricUnit
from aws_lambda_powertools.utilities.typing import LambdaContext
from utils import error, logger, metrics, success, tracer

# import other utils as needed: get_dynamodb_resource, get_s3_client, etc.
# Initialise boto3 clients here, at module level, so warm invocations reuse them.


@tracer.capture_lambda_handler
@logger.inject_lambda_context(log_event=False)
@metrics.log_metrics(capture_cold_start_metric=True)
def handler(event: dict, context: LambdaContext) -> dict:
    logger.append_keys(request_id=event.get("requestId", ""),
                       use_case_id=event.get("useCaseId", ""))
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

`success` / `error` are for API Gateway handlers. Lambdas invoked directly or as a Step Functions task return a plain dict instead.

Never hardcode model IDs — read `os.environ["BEDROCK_MODEL_ID"]`.

## CDK addition

Add to the appropriate stack in `src/infra/lib/stacks/`:

```typescript
const myFn = new AcceleratorFunction(this, "MyFn", {
  ...vpcLambdaDefaults,                 // Orchestration's LAMBDA_DEFAULTS + VPC settings (none with serviceNetwork public)
  functionName: names.name("{name}"),   // starts with appName (lib/names.ts)
  code: serviceCode("../services/{name}"),           // lib/service-code.ts
  handler: "src/handler.handler",
  layers: [powertoolsLayer, sharedUtilsLayer(this)],   // lib/shared-utils-layer.ts
  environment: { ...sharedEnv /*, FUNCTION_SPECIFIC_VAR: ... */ },
  description: "{one-line role}",
});
fo.someTable.grantReadWriteData(myFn);  // grant only what it needs
```

- Use `AcceleratorFunction` (`lib/constructs/accelerator-function.ts`), not `lambda.Function`: it creates the `/aws/lambda/<functionName>` log group, and `logRetentionDays` in the config sets how long it keeps its logs. `functionName` is required
- `vpcLambdaDefaults` is Orchestration's. In another stack spread its own defaults, such as Knowledge's `lambdaDefaults`, or `LAMBDA_DEFAULTS` with `lambdaNetwork(fo.vpc, fo.lambdaSg)` (`lib/lambda-network.ts`) for a Lambda in the VPC; never `fo.vpc` directly
- `sharedEnv` sets `POWERTOOLS_SERVICE_NAME: METRICS_SERVICE` (`lib/metrics.ts`); a Lambda that doesn't spread it must set that itself, because the alarms select on the `service` dimension
- Override `timeout` / `memorySize` only where the workload needs it
- Use `serviceCode`, not `lambda.Code.fromAsset`: it leaves `tests/` and Python caches out of the package and its fingerprint
- If the Lambda has a `requirements.txt`, use `serviceCode` with bundling (see "Adding a new Lambda" in `CLAUDE.md`)
- Bedrock invoke permissions: `bedrockModelResources(this, config)` from `lib/bedrock-iam.ts` (with `allowedModelIds` set, it grants only those models and the embedding model)
- Vector store access: `s3VectorsAccessStatements(this, fo.s3VectorBucketArn, fo.dataKey)` from `lib/s3vectors-iam.ts` and/or `aoss:APIAccessAll`, plus `VECTOR_STORE_BACKEND` / `S3_VECTOR_BUCKET_NAME` env vars
- Never write a literal `arn:aws:` — use `arn:${partitionOf(this)}:`

## Wiring the trigger

- **EventBridge schedule:** an `events.Rule` with `ruleName: names.name("{name}")` and an `eventsTargets.LambdaFunction` target, as Orchestration's `OrphanedIndexCheckRule` does
- **SQS:** an `SqsEventSource` from `aws-lambda-event-sources` on a Foundation queue, with its dead-letter queue and a `dlqAlarm` in Observability
- **API:** a resource and method on the REST API, with the authorizer the other routes use; add the endpoint's row to `docs/api-reference.md`
- **Direct invoke or Step Functions:** grant the caller with `invokeLambdasStatement(this, names, ["{name}"])` (Orchestration), and pass the function's name to it as an env var

A metric the Lambda publishes that an alarm counts across the platform has one publisher, without a `UseCaseId` dimension; adding or changing an alarm also means a row in `docs/guides/alarms-and-metrics.md` and in `docs/runbooks/alarm-triage.md`.

## Test template

`tests/conftest.py` puts `../src` and `../../shared/src` on `sys.path` and clears the cached `handler` module between tests, so `import handler` inside a test gets this Lambda's handler.

```python
"""Unit tests for {name} — {what's covered}."""

import os
from unittest.mock import MagicMock

os.environ.update({
    "POWERTOOLS_SERVICE_NAME":      "accelerator-test",
    "POWERTOOLS_METRICS_NAMESPACE": "GenAIAccelerator",
    # plus any table/queue names the handler reads from os.environ
})


def _ctx():
    ctx = MagicMock()
    ctx.function_name = "genai-accelerator-{name}"
    return ctx


def test_handler_success(monkeypatch):
    import handler
    ...


def test_handler_error(monkeypatch):
    import handler
    ...
```

Run with `cd src/services && pytest {name}/tests/`.
