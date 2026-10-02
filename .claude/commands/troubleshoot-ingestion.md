Troubleshoot a document ingestion failure or stuck ingestion.

## What to do

1. Ask: which document (S3 key or filename), which use case, which environment
2. Generate the queries below — provide as copy-pasteable blocks
3. When the user pastes results back, diagnose and suggest the fix

## Step 1 — Check ingestion table status

```bash
# Scan for the document by S3 key (replace {KEY} with actual key)
aws dynamodb scan \
  --table-name accelerator-ingestion \
  --filter-expression "contains(s3Key, :key)" \
  --expression-attribute-values '{":key":{"S":"{KEY}"}}' \
  --region {REGION} \
  --output json | python3 -c "
import json,sys
data = json.load(sys.stdin)
for item in data.get('Items',[]):
    print(json.dumps({k: list(v.values())[0] for k,v in item.items()}, indent=2))
print(f'Total: {data[\"Count\"]} records')
"
```

**Interpret status field:**

| Status | Meaning | Action |
|---|---|---|
| `PROCESSING` | Lambda still running OR crashed mid-flight | Check CloudWatch logs |
| `COMPLETE` | Succeeded — check chunksIndexed count | If 0, text extraction may have failed silently |
| `FAILED` | Lambda threw an exception | Check errorMessage field + CloudWatch |
| No record | Lambda never ran | Check S3 event trigger config |

## Step 2 — CloudWatch Insights (ingestion Lambda logs)

```
fields @timestamp, @message, @logStream
| filter @logStream like /accelerator-ingestion/
| filter @message like "{FILENAME}"
| sort @timestamp desc
| limit 50
```
Run against log group: `/aws/lambda/accelerator-ingestion`

**Also check for errors in the last hour:**
```
fields @timestamp, @message
| filter @logStream like /accelerator-ingestion/
| filter level = "ERROR" or @message like "ERROR" or @message like "Exception"
| sort @timestamp desc
| limit 20
```

## Step 3 — Verify S3 trigger is configured

```bash
aws s3api get-bucket-notification-configuration \
  --bucket accelerator-knowledge-{ACCOUNT}-{REGION} \
  --region {REGION} \
  --query 'LambdaFunctionConfigurations'
```

**Expected:** should show a rule for prefix `documents/` pointing to `accelerator-ingestion`.
**If empty:** the CDK stack needs redeploying — `cdk deploy AcceleratorOrchestration-{env}`

## Step 4 — Check OpenSearch has the chunks

```bash
# Count chunks for this document (replace {DOC_ID} with documentId from ingestion table)
curl -X GET "https://{OPENSEARCH_ENDPOINT}/{INDEX_NAME}/_count" \
  -H "Content-Type: application/json" \
  --aws-sigv4 "aws:amz:{REGION}:aoss" \
  --user "{AWS_ACCESS_KEY_ID}:{AWS_SECRET_ACCESS_KEY}" \
  -d '{"query":{"term":{"documentId":"{DOC_ID}"}}}'
```

Or via the seed script:
```bash
python3 scripts/seed_knowledge_base.py \
  --source-dir /tmp/test-single-doc \
  --endpoint {OPENSEARCH_ENDPOINT} \
  --region {REGION}
```

## Step 5 — Check use-case registry for correct index name

```bash
aws dynamodb get-item \
  --table-name accelerator-use-case-registry \
  --key '{"useCaseId":{"S":"{USE_CASE_ID}"}}' \
  --region {REGION} \
  --query 'Item.knowledgeIndexName'
```

The document must be uploaded to `documents/{USE_CASE_ID}/` — the prefix determines which use case and index it lands in.

## Common failures and fixes

| Symptom | Cause | Fix |
|---|---|---|
| Status=FAILED, errorMessage contains "pypdf" | PDF has no extractable text (scanned) | Textract fallback should handle it — check if Textract IAM permission is on lambdaRole |
| Status=FAILED, errorMessage contains "Unsupported file type" | File extension not .pdf/.txt/.md/.docx | Convert or rename the file |
| Status=COMPLETE but chunksIndexed=0 | File was empty or all chunks < 50 chars | Check source document content |
| Status=COMPLETE but queries return no results | Wrong index name | Check use-case registry knowledgeIndexName matches OpenSearch index |
| No ingestion record at all | S3 prefix wrong — not under `documents/` | Re-upload to `s3://.../documents/{USE_CASE_ID}/filename` |
| Status stuck at PROCESSING | Lambda timeout (>10 min for large PDF) | Check file size — split large PDFs or increase Lambda timeout in CDK |
| OpenSearch connection timeout | VPC routing issue | Check Lambda security group has outbound to OpenSearch collection endpoint |

## Re-trigger ingestion manually

If the S3 event was missed, re-trigger by copying the file in place:

```bash
# Re-trigger by copying object to itself (generates new PutObject event)
aws s3 cp \
  s3://accelerator-knowledge-{ACCOUNT}-{REGION}/documents/{USE_CASE_ID}/{FILENAME} \
  s3://accelerator-knowledge-{ACCOUNT}-{REGION}/documents/{USE_CASE_ID}/{FILENAME} \
  --metadata-directive REPLACE \
  --region {REGION}
```
