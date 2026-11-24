---
name: troubleshoot-ingestion
description: Diagnose a document that failed to ingest or never shows up in RAG results — ingestion table, logs, S3 → SQS trigger, DLQ and vector store chunk count. Use when uploaded documents aren't being retrieved.
---

Troubleshoot a document ingestion failure or stuck ingestion.

## What to do

1. Ask: which document (S3 key or filename), which use case, which environment, and which `vectorStoreBackend` (opensearch / s3vectors / bedrock-kb)

The flow is: S3 PutObject under `documents/` → `<appName>-ingestion-queue` (SQS) → ingestion Lambda → vector store. Failed messages retry 3 times, then land in `<appName>-ingestion-dlq`.
2. Generate the queries below — provide as copy-pasteable blocks
3. When the user pastes results back, diagnose and suggest the fix

## Step 1 — Check ingestion table status

Set these once per terminal, from the repository root in the virtual environment. They give the commands below your deployment's Region and the names of its stacks and resources (`dev` is the environment; use yours):

```bash
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py dev --shell)"
```

```bash
# Scan for the document by S3 key (replace {KEY} with actual key)
aws dynamodb scan \
  --table-name ${APP}-ingestion \
  --filter-expression "contains(s3Key, :key)" \
  --expression-attribute-values '{":key":{"S":"{KEY}"}}' \
  --region ${REGION} \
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
| filter @logStream like /<appName>-ingestion/
| filter @message like "{FILENAME}"
| sort @timestamp desc
| limit 50
```
Run against log group: `/aws/lambda/<appName>-ingestion`

**Also check for errors in the last hour:**
```
fields @timestamp, @message
| filter @logStream like /<appName>-ingestion/
| filter level = "ERROR" or @message like "ERROR" or @message like "Exception"
| sort @timestamp desc
| limit 20
```

## Step 3 — Verify the S3 → SQS trigger and the DLQ

```bash
aws s3api get-bucket-notification-configuration \
  --bucket ${APP}-knowledge-${ACCOUNT}-${REGION} \
  --region ${REGION} \
  --query 'QueueConfigurations'
```

**Expected:** a rule for prefix `documents/` pointing to `<appName>-ingestion-queue`.
**If empty:** the notification lives in the Foundation stack — redeploy `${STACK}Foundation-${ENV}`. The queue → Lambda event source mapping lives in `${STACK}Orchestration-${ENV}`.

```bash
# Messages that failed 3 times
aws sqs get-queue-attributes \
  --queue-url $(aws sqs get-queue-url --queue-name ${APP}-ingestion-dlq --query QueueUrl --output text --region ${REGION}) \
  --attribute-names ApproximateNumberOfMessages \
  --region ${REGION}
```

## Step 4 — Check the vector store has the chunks

**S3 Vectors** (`s3vectors`):
```bash
# Look for chunks with this documentId (replace {DOC_ID} with documentId from ingestion table)
aws s3vectors list-vectors \
  --vector-bucket-name {S3_VECTOR_BUCKET_NAME} \
  --index-name {INDEX_NAME} \
  --return-metadata \
  --region ${REGION} \
  --output json | grep -c '"documentId": "{DOC_ID}"'
```

**OpenSearch Serverless** (`opensearch`):
```bash
# Count chunks for this document (replace {DOC_ID} with documentId from ingestion table)
curl -X GET "https://{OPENSEARCH_ENDPOINT}/{INDEX_NAME}/_count" \
  -H "Content-Type: application/json" \
  --aws-sigv4 "aws:amz:${REGION}:aoss" \
  --user "{AWS_ACCESS_KEY_ID}:{AWS_SECRET_ACCESS_KEY}" \
  -d '{"query":{"term":{"documentId":"{DOC_ID}"}}}'
```

**Bedrock Knowledge Base** (`bedrock-kb`): the ingestion record's `status` is `SYNCING`, `COMPLETE`, `FAILED` or `WAITING_FOR_SYNC` (another sync was running; SQS retries), or `DELETING` then `DELETED` after the document is deleted, and `bkbJobId` names the sync job — check it in the Bedrock console. Also check `<key>.metadata.json` exists beside the document: without it, retrieval's `indexName` filter never returns the document.

To re-index a test document directly into OpenSearch, use the seed script:
```bash
python3 src/scripts/seed_knowledge_base.py \
  --source-dir /tmp/test-single-doc \
  --endpoint {OPENSEARCH_ENDPOINT} \
  --region ${REGION}
```

## Step 5 — Check use-case registry for correct index name

```bash
aws dynamodb get-item \
  --table-name ${APP}-use-case-registry \
  --key '{"useCaseId":{"S":"{USE_CASE_ID}"}}' \
  --region ${REGION} \
  --query 'Item.knowledgeIndexName'
```

The document must be uploaded to `documents/{USE_CASE_ID}/` — the prefix determines which use case and index it lands in.

## Common failures and fixes

| Symptom | Cause | Fix |
|---|---|---|
| Status=FAILED, errorMessage contains "pypdf" | PDF has no extractable text (scanned) | Textract fallback should handle it — check the ingestion Lambda's role has the Textract permission |
| Status=FAILED, errorMessage contains "Unsupported file type" | File extension not .pdf/.txt/.md/.docx | Convert or rename the file |
| Status=COMPLETE but chunksIndexed=0 | File was empty or all chunks < 50 chars | Check source document content |
| Status=COMPLETE but queries return no results | Wrong index name | Check use-case registry knowledgeIndexName matches the vector store index |
| No ingestion record at all | S3 prefix wrong — not under `documents/` | Re-upload to `s3://.../documents/{USE_CASE_ID}/filename` |
| Status stuck at PROCESSING | Lambda timeout (>10 min for large PDF) | Check file size — split large PDFs or increase Lambda timeout in CDK |
| OpenSearch connection timeout | VPC routing issue | Check Lambda security group has outbound to OpenSearch collection endpoint |
| Messages in `<appName>-ingestion-dlq` | Same document failed 3 times | Fix the cause from the FAILED record, then re-trigger below |

## Re-trigger ingestion manually

If the S3 event was missed or the message went to the DLQ, re-trigger by copying the file in place:

```bash
# Re-trigger by copying object to itself (generates new PutObject event)
aws s3 cp \
  s3://${APP}-knowledge-${ACCOUNT}-${REGION}/documents/{USE_CASE_ID}/{FILENAME} \
  s3://${APP}-knowledge-${ACCOUNT}-${REGION}/documents/{USE_CASE_ID}/{FILENAME} \
  --metadata-directive REPLACE \
  --region ${REGION}
```
