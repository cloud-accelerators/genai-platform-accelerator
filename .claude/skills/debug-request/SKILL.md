---
name: debug-request
description: Trace a failed or unexpected Accelerator request by requestId — CloudWatch Insights queries, X-Ray link, audit-table and async-result lookups. Use when a query returned an error, a wrong answer or never finished.
---

Debug a failed or unexpected Accelerator request using requestId.

## What to do

1. Ask for the requestId (format: UUID v4)
2. Ask which environment (dev / prod)
3. Generate the CloudWatch Insights queries to run — provide these as copy-pasteable blocks
4. Interpret the results when the user pastes them back

## CloudWatch Insights queries to generate

### Full request trace (all Lambdas)
```
fields @timestamp, @message, @logStream
| filter @message like /"{REQUEST_ID}"/
| sort @timestamp asc
| limit 100
```
Run against log group: `/aws/lambda/accelerator-*`

### Find the judge score
```
fields @timestamp, @message
| filter @message like /"{REQUEST_ID}"/
| filter @message like /judge/
| sort @timestamp asc
```

### Find HITL escalation
```
fields @timestamp, @message
| filter @message like /"{REQUEST_ID}"/
| filter @message like /hitl/
```
Escalations start the `<appName>-hitl-workflow` Step Functions state machine — check its executions in the console for the review state.

### Find cost recorded
```
fields @timestamp, @message
| filter @message like /"{REQUEST_ID}"/
| filter @message like /record_usage/
```

## X-Ray trace

Provide this console URL:
```
https://{region}.console.aws.amazon.com/xray/home#/traces?filter=annotation.request_id%3D%22{REQUEST_ID}%22
```

## DynamoDB audit lookup

Set these once per terminal, from the repository root in the virtual environment. They give the commands below your deployment's Region and the names of its stacks and resources (`dev` is the environment; use yours):

```bash
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py dev --shell)"
```

```bash
aws dynamodb get-item \
  --table-name ${APP}-metrics \
  --key '{"pk":{"S":"REQUEST#{REQUEST_ID}"},"sk":{"S":"{TIMESTAMP}"}}' \
  --region ${REGION}
```

Or query by requestId:
```bash
aws dynamodb query \
  --table-name ${APP}-metrics \
  --key-condition-expression "pk = :pk" \
  --expression-attribute-values '{":pk":{"S":"REQUEST#{REQUEST_ID}"}}' \
  --region ${REGION}
```

## Async runtimes (strands / managed-agent / pipeline)

These return 202 and run in the `<appName>-agent-execution` state machine. Check the result record:
```bash
aws dynamodb get-item \
  --table-name ${APP}-async-results \
  --key '{"requestId":{"S":"{REQUEST_ID}"}}' \
  --region ${REGION}
```
If its status is stuck at `RUNNING`, find the SFN execution for the requestId and check which task failed (agent-dispatcher or async-postprocessor). Records expire after 24 hours.

## Common failure patterns

| Symptom | Likely cause | Where to look |
|---|---|---|
| 202 but polling never completes | Async SFN execution failed | `<appName>-agent-execution` executions, agent-dispatcher logs |
| 400 with pii_detected | Comprehend flagged PII | pre-validation Lambda logs |
| 429 | Token budget exceeded | `<appName>-cost-budgets` DynamoDB table |
| 503 | Circuit breaker open | AppConfig console → accelerator app |
| cached=true but wrong answer | Cache namespace collision | Check useCaseId in request |
| Empty sources | No docs in the use case's index | Check ingestion table status — use the `troubleshoot-ingestion` skill |
| `escalated: true` in the response | Judge score below threshold | quality-exception logs, `<appName>-hitl-queue`, `<appName>-hitl-workflow` executions |
| judgeScore=1 | Judge model error or hallucination | llm-judge Lambda logs |
