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

Set the document's key, or the part of it you know, such as its filename:

```bash
export KEY=documents/policy-assistant/leave-policy.pdf
```

```bash
aws dynamodb scan --table-name ${APP}-ingestion --filter-expression "contains(s3Key, :key)" --expression-attribute-values "{\":key\":{\"S\":\"${KEY}\"}}" --region ${REGION} --query "Items[].{documentId: documentId.S, s3Key: s3Key.S, status: status.S, chunksIndexed: chunksIndexed.N, errorMessage: errorMessage.S, bkbJobId: bkbJobId.S}" --output json
```

**Interpret status field:**

| Status | Meaning | Action |
|---|---|---|
| `PROCESSING` | Lambda still running OR crashed mid-flight | Check CloudWatch logs |
| `COMPLETE` | Succeeded — check chunksIndexed count | If 0, text extraction may have failed silently |
| `FAILED` | Lambda threw an exception | Check errorMessage field + CloudWatch |
| `SKIPPED` | Not in a use case's folder (`documents/<useCaseId>/`) | Upload it to the use case's folder |
| `SYNCING` / `WAITING_FOR_SYNC` | `bedrock-kb` only: a Knowledge Base sync is running, or waiting for another one | See Step 4 |
| No record | Lambda never ran | Check S3 event trigger config |

## Step 2 — CloudWatch Insights (ingestion Lambda logs)

Run these against log group `/aws/lambda/<appName>-ingestion`, replacing `{FILENAME}`:
```
fields @timestamp, @message, @logStream
| filter @message like "{FILENAME}"
| sort @timestamp desc
| limit 50
```

**Also check for errors in the last hour:**
```
fields @timestamp, @message
| filter level = "ERROR" or @message like "ERROR" or @message like "Exception"
| sort @timestamp desc
| limit 20
```

## Step 3 — Verify the S3 → SQS trigger and the DLQ

```bash
aws s3api get-bucket-notification-configuration --bucket ${APP}-knowledge-${ACCOUNT}-${REGION} --region ${REGION} --query QueueConfigurations
```

**Expected:** a rule for prefix `documents/` pointing to `<appName>-ingestion-queue`.
**If empty:** the notification lives in the Foundation stack — redeploy `${STACK}Foundation-${ENV}`. The queue → Lambda event source mapping lives in `${STACK}Orchestration-${ENV}`.

Messages that failed 3 times:

```bash
aws sqs get-queue-attributes --queue-url $(aws sqs get-queue-url --queue-name ${APP}-ingestion-dlq --query QueueUrl --output text --region ${REGION}) --attribute-names ApproximateNumberOfMessages --region ${REGION}
```

## Step 4 — Check the vector store has the chunks

Set the document's `documentId` from the ingestion record and the use case's index (its `knowledgeIndexName`, or its useCaseId when that isn't set; see Step 5):

```bash
export DOC_ID=the-document-id INDEX_NAME=policy-assistant
```

**S3 Vectors** (`s3vectors`) — the vector bucket's name is the Foundation stack's `S3VectorBucketName` output. Count the document's chunks:
```bash
export VECTOR_BUCKET=$(aws cloudformation describe-stacks --stack-name ${STACK}Foundation-${ENV} --region ${REGION} --query "Stacks[0].Outputs[?OutputKey=='S3VectorBucketName'].OutputValue" --output text)
```
```bash
aws s3vectors list-vectors --vector-bucket-name ${VECTOR_BUCKET} --index-name ${INDEX_NAME} --return-metadata --region ${REGION} --query "length(vectors[?metadata.documentId=='${DOC_ID}'])"
```

**OpenSearch Serverless** (`opensearch`) — set `OPENSEARCH_ENDPOINT` to the collection's endpoint, without `https://`. The request is signed with your current credentials, including the session token that SSO credentials need, and from outside the VPC it only works if the collection allows public access:
```bash
eval "$(aws configure export-credentials --format env)"
```
```bash
curl -s "https://${OPENSEARCH_ENDPOINT}/${INDEX_NAME}/_count" -H "Content-Type: application/json" -H "x-amz-security-token: ${AWS_SESSION_TOKEN}" --aws-sigv4 "aws:amz:${REGION}:aoss" --user "${AWS_ACCESS_KEY_ID}:${AWS_SECRET_ACCESS_KEY}" -d "{\"query\":{\"term\":{\"documentId\":\"${DOC_ID}\"}}}"
```

**Bedrock Knowledge Base** (`bedrock-kb`): the ingestion record's `status` is `SYNCING`, `COMPLETE`, `FAILED` or `WAITING_FOR_SYNC` (another sync was running; SQS retries), or `DELETING` then `DELETED` after the document is deleted, and `bkbJobId` names the sync job — check it in the Bedrock console. Also check `<key>.metadata.json` exists beside the document: without it, retrieval's `indexName` filter never returns the document.

To index a folder of test documents straight into an OpenSearch index, bypassing ingestion (OpenSearch only; it doesn't create ingestion records):
```bash
python src/scripts/seed_knowledge_base.py --source-dir ./test-docs --endpoint ${OPENSEARCH_ENDPOINT} --index ${INDEX_NAME} --region ${REGION}
```

## Step 5 — Check use-case registry for correct index name

```bash
export USE_CASE_ID=policy-assistant
```
```bash
aws dynamodb get-item --table-name ${APP}-use-case-registry --key "{\"useCaseId\":{\"S\":\"${USE_CASE_ID}\"}}" --region ${REGION} --query "Item.{knowledgeIndexName: knowledgeIndexName.S, vectorStoreBackend: vectorStoreBackend.S}"
```

With no `knowledgeIndexName`, the index is named after the useCaseId; with no `vectorStoreBackend`, the use case uses the deployment's. The document must be uploaded to `documents/{USE_CASE_ID}/` — the prefix determines which use case and index it lands in.

## Common failures and fixes

| Symptom | Cause | Fix |
|---|---|---|
| Messages in `<appName>-ingestion-dlq` | Same document failed 3 times | Fix the cause from the FAILED record, then re-trigger below |
| No ingestion record at all | S3 prefix wrong — not under `documents/` | Re-upload to `s3://.../documents/{USE_CASE_ID}/filename` |
| Status=SKIPPED | Under `documents/` but not in a use case's folder | Re-upload to `documents/{USE_CASE_ID}/` |
| OpenSearch connection timeout | VPC routing issue (only with the Lambdas in the VPC, `serviceNetwork` `vpc`) | Check Lambda security group has outbound to OpenSearch collection endpoint |
| Status stuck at PROCESSING | Lambda timeout (>10 min for large PDF) | Check file size — split large PDFs or increase Lambda timeout in CDK |
| Status=COMPLETE but chunksIndexed=0 | File was empty or all chunks < 50 chars | Check source document content |
| Status=COMPLETE but queries return no results | Wrong index name | Check use-case registry knowledgeIndexName matches the vector store index |
| Scanned PDF fails or is retried | PDF has no text layer, so the Lambda reads it with Textract; a long one can take several SQS retries | Check the logs for Textract errors and that the ingestion Lambda's role has the Textract permissions |
| Status=FAILED, errorMessage contains "Unsupported file type" | File extension not .pdf, .docx, .html/.htm, .csv, .txt or .md | Convert or rename the file |

## Re-trigger ingestion manually

If the S3 event was missed or the message went to the DLQ, re-trigger by copying the file onto itself, which sends a new event. `--metadata-directive COPY` keeps its content type and metadata, including the `uploaded-by` the admin console records; S3 only accepts a copy onto itself when something is set, so it restates the bucket's encryption (S3-managed).

```bash
export BUCKET=${APP}-knowledge-${ACCOUNT}-${REGION} KEY=documents/policy-assistant/leave-policy.pdf
```
```bash
aws s3api copy-object --bucket ${BUCKET} --key ${KEY} --copy-source ${BUCKET}/${KEY} --metadata-directive COPY --server-side-encryption AES256 --region ${REGION}
```
