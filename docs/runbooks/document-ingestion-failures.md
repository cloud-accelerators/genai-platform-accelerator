# Runbook: Document Ingestion Failures

## What this is

Document ingestion is triggered automatically when a file is uploaded to `s3://genai-accelerator-knowledge-{account}-{region}/documents/{useCaseId}/`. The `genai-accelerator-ingestion` Lambda uses the use case's backend: its `vectorStoreBackend` registry field, or else the deployment's.

- **S3 Vectors or OpenSearch Serverless:** the Lambda chunks the document, generates embeddings via Titan, and indexes the chunks into the use case's index.
- **Bedrock Knowledge Base:** the Lambda writes a `.metadata.json` file beside the document, starts a sync of the Knowledge Base's data source and waits for it; Bedrock chunks and embeds. See [Bedrock Knowledge Base use cases](#bedrock-knowledge-base-use-cases).

Status is recorded in the `genai-accelerator-ingestion` DynamoDB table. Failures are silent from the user's perspective — documents simply don't appear in search results.

The commands below are for zsh or bash on macOS, with `export AWS_PAGER=""` set and the Region in `AWS_REGION` or your profile.

---

## Symptoms

- Users report that recently uploaded documents aren't being found
- RAG responses reference outdated information despite new documents being uploaded
- Context recall drops in RAGAS evaluation (see [ragas-evaluation.md](ragas-evaluation.md))

---

## Step 1 — Check ingestion status

Find failed documents:

```bash
aws dynamodb scan \
  --table-name genai-accelerator-ingestion \
  --filter-expression "#s = :failed" \
  --expression-attribute-names '{"#s": "status"}' \
  --expression-attribute-values '{":failed": {"S": "FAILED"}}' \
  --projection-expression "documentId, s3Key, errorMessage, updatedAt"
```

Find documents still in progress. `PROCESSING` older than 15 minutes suggests a Lambda timeout; `SYNCING` and `WAITING_FOR_SYNC` are Knowledge Base statuses (see below):

```bash
aws dynamodb scan \
  --table-name genai-accelerator-ingestion \
  --filter-expression "#s IN (:processing, :syncing, :waiting)" \
  --expression-attribute-names '{"#s": "status"}' \
  --expression-attribute-values '{":processing": {"S": "PROCESSING"}, ":syncing": {"S": "SYNCING"}, ":waiting": {"S": "WAITING_FOR_SYNC"}}' \
  --projection-expression "documentId, s3Key, #s, vectorBackend, bkbJobId, ingestedAt"
```

---

## Step 2 — Check Lambda logs for the error

The `date` option shown is macOS's; on Linux use `$(date -d '24 hours ago' +%s000)`.

```bash
aws logs filter-log-events \
  --log-group-name /aws/lambda/genai-accelerator-ingestion \
  --filter-pattern "ERROR" \
  --start-time $(date -v-24H +%s000) \
  | jq '.events[].message' | head -20
```

Common errors and what they mean:

| Error | Cause | Fix |
|---|---|---|
| `UnsupportedDocumentException` | File format not supported | Convert to PDF or plain text before uploading |
| `EmbeddingError` | Titan embedding model unavailable | Check model access; see [bedrock-model-access.md](bedrock-model-access.md) |
| `OpenSearch connection refused` | OpenSearch Serverless collection not active | Check collection status in AWS console |
| `Lambda timeout` | Document too large | Split into smaller files (< 50 pages recommended) |
| `AccessDeniedException` | The ingestion Lambda's role is missing a permission for the backend | Each Lambda has its own role. Check the `genai-accelerator-ingestion` role has `s3vectors:*` on the vector bucket, `aoss:APIAccessAll` on the collection, or `bedrock:StartIngestionJob` on the Knowledge Base, as the backend needs; redeploy Orchestration if not |
| `Knowledge Base sync <jobId> FAILED: <reasons>` | Bedrock's sync of the data source failed | See [Bedrock Knowledge Base use cases](#bedrock-knowledge-base-use-cases) |

---

## Step 3 — Re-trigger ingestion

Re-uploading the file to S3 triggers the Lambda again via the S3 event notification. To re-upload a single document:

```bash
aws s3 cp ./my-document.pdf \
  s3://genai-accelerator-knowledge-{account}-{region}/documents/hr-assistant/my-document.pdf
```

Or an entire directory:

```bash
aws s3 sync ./documents/ \
  s3://genai-accelerator-knowledge-{account}-{region}/documents/hr-assistant/ \
  --exclude "*.DS_Store"
```

Or invoke the ingestion Lambda directly with a synthetic S3 event:

```bash
aws lambda invoke \
  --function-name genai-accelerator-ingestion \
  --cli-binary-format raw-in-base64-out \
  --payload '{
    "Records": [{
      "s3": {
        "bucket": {"name": "genai-accelerator-knowledge-{account}-{region}"},
        "object": {"key": "documents/hr-assistant/my-document.pdf"}
      }
    }]
  }' \
  /tmp/ingestion-result.json && cat /tmp/ingestion-result.json
```

---

## Step 4 — Verify the document is indexed

After re-ingestion, confirm the use case's retrieval returns chunks from the document. Set `vectorStoreBackend` to the use case's backend, or leave it out for the deployment's:

```bash
aws lambda invoke \
  --function-name genai-accelerator-inbound-rag \
  --cli-binary-format raw-in-base64-out \
  --payload '{
    "query": "a phrase from the document",
    "topK": 3,
    "indexName": "hr-knowledge",
    "vectorStoreBackend": "s3vectors"
  }' \
  /tmp/rag-result.json && cat /tmp/rag-result.json
```

If chunks are returned with the expected source, ingestion succeeded.

---

## Bedrock Knowledge Base use cases

For a use case on the Knowledge Base, the ingestion record goes `PROCESSING` → `SYNCING` (with `bkbJobId`) → `COMPLETE` or `FAILED`.

| Symptom | Cause | Fix |
|---|---|---|
| `WAITING_FOR_SYNC` | Bedrock runs one sync per data source at a time, and another sync ran for the Lambda's whole run | Nothing; SQS retries the document. If it ends in the dead-letter queue, upload the file again |
| Stays `SYNCING` | The sync outlasted the Lambda (about 9 minutes) | Check the job, below. When it completes, the document is searchable even though the record still says `SYNCING` |
| `FAILED` with `Knowledge Base sync … FAILED` | Bedrock couldn't sync, for example the Knowledge Base role can't read the bucket | Check the job's `failureReasons`, below |
| `COMPLETE` but the document is never returned | Its `.metadata.json` is missing or has a different `indexName`, so retrieval's filter excludes it | Check the metadata file, below; upload the document again under `documents/<useCaseId>/` |

Check a sync job. The Knowledge Base ID is the Foundation stack's `KnowledgeBaseId` output (use your configured `bedrockKnowledgeBaseId` instead if the stack didn't create one). Set `JOB_ID` to the record's `bkbJobId` from step 1, and `ENV` to your environment:

```bash
ENV=dev
JOB_ID=N4YLRJDMBN
KB_ID=$(aws cloudformation describe-stacks --stack-name GenaiAcceleratorFoundation-${ENV} \
          --query "Stacks[0].Outputs[?OutputKey=='KnowledgeBaseId'].OutputValue" --output text)
DS_ID=$(aws bedrock-agent list-data-sources --knowledge-base-id ${KB_ID} \
          --query "dataSourceSummaries[0].dataSourceId" --output text)
aws bedrock-agent get-ingestion-job --knowledge-base-id ${KB_ID} --data-source-id ${DS_ID} --ingestion-job-id ${JOB_ID} \
  --query "ingestionJob.[status, statistics, failureReasons]"
```

Check a document's metadata file holds the use case's `knowledgeIndexName`. Replace the bucket, use case and file name in the quoted path:

```bash
aws s3 cp "s3://genai-accelerator-knowledge-{account}-{region}/documents/hr-assistant/my-document.pdf.metadata.json" -
```

Every upload syncs the whole `documents/` prefix, so one job's statistics count other documents too. Documents in `documents/` without a metadata file, such as those of use cases on another backend, are indexed but never returned.

---

## Embedding model changed

If `embeddingModelId` was changed in config since documents were last ingested, existing vectors are incompatible with new query embeddings — search quality will be zero even though the documents appear indexed. This requires full re-ingestion: copy the documents out, delete them, and upload them again.

```bash
aws s3 sync \
  s3://genai-accelerator-knowledge-{account}-{region}/documents/ \
  /tmp/knowledge-backup/

aws s3 rm \
  s3://genai-accelerator-knowledge-{account}-{region}/documents/ --recursive

aws s3 sync \
  /tmp/knowledge-backup/ \
  s3://genai-accelerator-knowledge-{account}-{region}/documents/
```

For the Knowledge Base the stack creates, a model with a different vector size also needs a new index, which means redeploying Foundation after updating `EMBEDDING_DIMENSIONS` in `foundation.ts`.

> **Warning:** do not change `embeddingModelId` in production without planning a full re-ingestion window. All retrieval will be degraded until it completes.

---

## Large-scale ingestion monitoring

For bulk uploads (> 50 documents), monitor progress with a count by status:

```bash
aws dynamodb scan \
  --table-name genai-accelerator-ingestion \
  --projection-expression "#s" \
  --expression-attribute-names '{"#s": "status"}' \
  | jq '[.Items[].status.S] | group_by(.) | map({status: .[0], count: length})'
```

The ingestion Lambda has a 10-minute timeout and 2GB memory. If documents are consistently timing out, split them into smaller files before upload. Bulk uploads to Knowledge Base use cases are synced one at a time, so expect some `WAITING_FOR_SYNC` retries.
