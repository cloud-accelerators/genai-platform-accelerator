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

```bash
aws dynamodb get-item \
  --table-name accelerator-metrics \
  --key '{"pk":{"S":"REQUEST#{REQUEST_ID}"},"sk":{"S":"{TIMESTAMP}"}}' \
  --region {region}
```

Or scan by requestId:
```bash
aws dynamodb query \
  --table-name accelerator-metrics \
  --key-condition-expression "pk = :pk" \
  --expression-attribute-values '{":pk":{"S":"REQUEST#{REQUEST_ID}"}}' \
  --region {region}
```

## Common failure patterns

| Symptom | Likely cause | Where to look |
|---|---|---|
| 503 | Circuit breaker open | AppConfig console → accelerator app |
| 429 | Token budget exceeded | `accelerator-cost-budgets` DynamoDB table |
| 400 with pii_detected | Comprehend flagged PII | pre-validation Lambda logs |
| judgeScore=1 | Judge model error or hallucination | llm-judge Lambda logs |
| answer="escalated" | Judge score below threshold | quality-exception logs, hitl-queue |
| cached=true but wrong answer | Cache namespace collision | Check useCaseId in request |
| Empty sources | No docs in OpenSearch index | Check ingestion table status |
