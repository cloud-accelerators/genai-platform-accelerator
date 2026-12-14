# Runbook: Document Ingestion Failures

## What this is

Document ingestion is triggered automatically when a file is uploaded to `s3://<appName>-knowledge-{account}-{region}/documents/{useCaseId}/`. The `<appName>-ingestion` Lambda uses the use case's backend: its `vectorStoreBackend` registry field, or else the deployment's.

- **S3 Vectors or OpenSearch Serverless:** the Lambda chunks the document, generates embeddings via Titan, and indexes the chunks into the use case's index.
- **Bedrock Knowledge Base:** the Lambda writes a `.metadata.json` file beside the document, starts a sync of the Knowledge Base's data source and waits for it; Bedrock chunks and embeds. See [Bedrock Knowledge Base use cases](#bedrock-knowledge-base-use-cases).

Deleting a file from `documents/{useCaseId}/` removes it too: the Lambda deletes the document's chunks from the index they were written to, or for the Knowledge Base deletes the metadata file and syncs again, and marks the record `DELETED`. See [Deleted document still returned](#deleted-document-still-returned).

A file uploaded straight into `documents/`, outside any use case's folder, isn't indexed: its record is `SKIPPED`, with an `errorMessage` saying to upload it to `documents/{useCaseId}/`. Move it into the use case's folder.

Status is recorded in the `<appName>-ingestion` DynamoDB table. Failures are silent from the user's perspective — documents simply don't appear in search results.

The commands below are for zsh or bash on macOS, with `export AWS_PAGER=""` set and the Region in `AWS_REGION` or your profile.

---

## Symptoms

- Users report that recently uploaded documents aren't being found
- RAG responses reference outdated information despite new documents being uploaded
- Answers still quote a document that was deleted from the bucket
- The `<appName>-ingestion-dlq-messages` alarm emailed: see [Documents in the dead-letter queue](#documents-in-the-dead-letter-queue)

---

## Step 1 — Check ingestion status

Set these once per terminal, from the repository root in the virtual environment. They give the commands below your deployment's Region and the names of its stacks and resources (`dev` is the environment; use yours):

```bash
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py dev --shell)"
```

Find failed documents:

```bash
aws dynamodb scan \
  --table-name ${APP}-ingestion \
  --filter-expression "#s = :failed" \
  --expression-attribute-names '{"#s": "status"}' \
  --expression-attribute-values '{":failed": {"S": "FAILED"}}' \
  --projection-expression "documentId, s3Key, errorMessage, updatedAt"
```

Find documents still in progress. `PROCESSING` older than 15 minutes suggests a Lambda timeout; `SYNCING` and `WAITING_FOR_SYNC` are Knowledge Base statuses (see below):

```bash
aws dynamodb scan \
  --table-name ${APP}-ingestion \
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
  --log-group-name /aws/lambda/${APP}-ingestion \
  --filter-pattern "ERROR" \
  --start-time $(( ($(date +%s) - 86400) * 1000 )) \
  | jq '.events[].message' | head -20
```

Common errors and what they mean:

| Error | Cause | Fix |
|---|---|---|
| `AccessDeniedException` | The ingestion Lambda's role is missing a permission for the backend | Each Lambda has its own role. Check the `<appName>-ingestion` role has `s3vectors:*` on the vector bucket, `aoss:APIAccessAll` on the collection (and is named in the `<appName>-data-orch` data access policy), or `bedrock:StartIngestionJob` on the Knowledge Base, as the backend needs; redeploy Orchestration if not |
| `EmbeddingError` | Titan embedding model unavailable | Check model access; see [bedrock-model-access.md](bedrock-model-access.md) |
| `InvalidJobIdException` from `GetDocumentTextDetection` | Textract didn't recognise the job it had just started, even after up to a minute of retries (`textract_job_not_recognised_yet` in the logs), or it stopped recognising the job later | Nothing to do at first: SQS retries the document, and Textract normally returns the same job. If it goes to the dead-letter queue, upload the file again |
| `Knowledge Base sync <jobId> FAILED: <reasons>` | Bedrock's sync of the data source failed | See [Bedrock Knowledge Base use cases](#bedrock-knowledge-base-use-cases) |
| `Lambda timeout` | Document too large | Split into smaller files (< 50 pages recommended) |
| `OpenSearch connection refused` | OpenSearch Serverless collection not active | Check collection status in AWS console |
| `Textract couldn't read <key>: <reason>` | Textract failed on a scanned PDF, for example a corrupt or password-protected file | Fix the PDF and upload it again |
| `textract_still_running` (warning) | Textract was still reading a long scanned PDF when the Lambda's time ran out. The document stays `PROCESSING` | Nothing to do: SQS retries it and the retry picks up the same Textract job. After three tries it goes to the dead-letter queue; split the PDF and upload the parts |
| `Unsupported file type: .<ext>` | The ingestion Lambda doesn't read this type | Convert to a type it reads (PDF, Word `.docx`, HTML, CSV, text or Markdown; see [document types](../guides/documents-and-knowledge-indexes.md#document-types)) and upload again |

---

## Step 3 — Re-trigger ingestion

Re-uploading the file to S3 triggers the Lambda again via the S3 event notification. In the commands, replace `my-use-case` with the use case's ID and `my-document.pdf` with the document. To re-upload a single document:

```bash
aws s3 cp ./my-document.pdf \
  s3://${APP}-knowledge-${ACCOUNT}-${REGION}/documents/my-use-case/my-document.pdf
```

Or an entire directory:

```bash
aws s3 sync ./documents/ \
  s3://${APP}-knowledge-${ACCOUNT}-${REGION}/documents/my-use-case/ \
  --exclude "*.DS_Store"
```

Or invoke the ingestion Lambda directly with a synthetic S3 event:

```bash
PAYLOAD=$(printf '{"Records": [{"s3": {"bucket": {"name": "%s"}, "object": {"key": "%s"}}}]}' \
  "${APP}-knowledge-${ACCOUNT}-${REGION}" "documents/my-use-case/my-document.pdf")
aws lambda invoke \
  --function-name ${APP}-ingestion \
  --cli-binary-format raw-in-base64-out \
  --payload "${PAYLOAD}" \
  ingestion-result.json && cat ingestion-result.json
```

---

## Step 4 — Verify the document is indexed

After re-ingestion, confirm the use case's retrieval returns chunks from the document. Set `vectorStoreBackend` to the use case's backend, or leave it out for the deployment's:

```bash
aws lambda invoke \
  --function-name ${APP}-inbound-rag \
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

## Documents in the dead-letter queue

When the Lambda fails the same upload or deletion 3 times, SQS moves its S3 event to `<appName>-ingestion-dlq`, which keeps it for 14 days. The `<appName>-ingestion-dlq-messages` alarm stays in `ALARM` while the queue holds any.

List the documents the queue holds (this hides them from other readers for 30 seconds, and doesn't delete them):

```bash
DLQ_URL=$(aws sqs get-queue-url --queue-name ${APP}-ingestion-dlq --query QueueUrl --output text)
aws sqs receive-message --queue-url "$DLQ_URL" --max-number-of-messages 10 --visibility-timeout 30 \
  --query 'Messages[].Body' --output json \
  | python3 -c 'import json,sys; [print(r["eventName"], r["s3"]["object"]["key"]) for b in json.load(sys.stdin) or [] for r in json.loads(b).get("Records", [])]'
```

Find each document's error in the Lambda's log ([Step 2](#step-2--check-lambda-logs-for-the-error)). Once the cause is fixed, move the messages back to `<appName>-ingestion-queue`, which tries each one again:

```bash
DLQ_ARN=$(aws sqs get-queue-attributes --queue-url "$DLQ_URL" --attribute-names QueueArn --query Attributes.QueueArn --output text)
aws sqs start-message-move-task --source-arn "$DLQ_ARN"
```

Or upload the documents again ([Step 3](#step-3--re-trigger-ingestion)) and empty the queue with `aws sqs purge-queue --queue-url "$DLQ_URL"`. The alarm goes back to `OK` within a few minutes of the queue emptying.

---

## Bedrock Knowledge Base use cases

For a use case on the Knowledge Base, the ingestion record goes `PROCESSING` → `SYNCING` (with `bkbJobId`) → `COMPLETE` or `FAILED`. It has no `chunksIndexed`, and `chunksDeleted` is 0 after a delete, because Bedrock splits the document and removes its passages itself.

| Symptom | Cause | Fix |
|---|---|---|
| `COMPLETE` but the document is never returned | Its `.metadata.json` is missing or has a different `indexName`, so retrieval's filter excludes it | Check the metadata file, below; upload the document again under `documents/<useCaseId>/` |
| `COMPLETE` but what's on a scanned page is never found | The Knowledge Base uses Bedrock's default parser, which reads only text | Set `knowledgeBaseParsingModelId` and deploy Foundation ([configuration](../configuration.md#vector-store-retrieval-backend)); for a Knowledge Base of your own, choose a foundation model as its data source's parser |
| `FAILED` with `Knowledge Base sync … FAILED` | Bedrock couldn't sync, for example the Knowledge Base role can't read the bucket | Check the job's `failureReasons`, below |
| Stays `SYNCING` | The sync outlasted the Lambda (about 9 minutes) | Check the job, below. When it completes, the document is searchable even though the record still says `SYNCING` |
| `WAITING_FOR_SYNC` | Bedrock runs one sync per data source at a time, and another sync ran for the Lambda's whole run | Nothing; SQS retries the document. If it ends in the dead-letter queue, upload the file again |

Check a sync job. The Knowledge Base ID is the Foundation stack's `KnowledgeBaseId` output (use your configured `bedrockKnowledgeBaseId` instead if the stack didn't create one). Set `JOB_ID` to the record's `bkbJobId` from step 1, and `ENV` to your environment:

```bash
eval "$(python src/scripts/accelerator_config.py dev --shell)"
JOB_ID=N4YLRJDMBN
KB_ID=$(aws cloudformation describe-stacks --stack-name ${STACK}Foundation-${ENV} \
          --query "Stacks[0].Outputs[?OutputKey=='KnowledgeBaseId'].OutputValue" --output text)
DS_ID=$(aws ssm get-parameter --name /${APP}-knowledge-base-data-source --query Parameter.Value --output text)
aws bedrock-agent get-ingestion-job --knowledge-base-id ${KB_ID} --data-source-id ${DS_ID} --ingestion-job-id ${JOB_ID} \
  --query "ingestionJob.[status, statistics, failureReasons]"
```

Check a document's metadata file holds the use case's `knowledgeIndexName`. Replace the bucket, use case and file name in the quoted path:

```bash
aws s3 cp "s3://${APP}-knowledge-${ACCOUNT}-${REGION}/documents/my-use-case/my-document.pdf.metadata.json" -
```

Every upload syncs the whole `documents/` prefix, so one job's statistics count other documents too. Documents in `documents/` without a metadata file, such as those of use cases on another backend, are indexed but never returned.

---

## Deleted document still returned

S3 sends a removal event for every delete under `documents/`, including the delete marker this versioned bucket adds. The ingestion record then goes to `DELETED` (with `deletedAt` and `chunksDeleted`), or for a Knowledge Base use case `DELETING` (with `bkbJobId`) and then `DELETED`. Find the record by the document's key:

```bash
aws dynamodb scan \
  --table-name ${APP}-ingestion \
  --filter-expression "s3Key = :key" \
  --expression-attribute-values '{":key": {"S": "documents/my-use-case/my-document.pdf"}}' \
  --projection-expression "documentId, #s, vectorBackend, indexName, chunksDeleted, deletedAt, bkbJobId" \
  --expression-attribute-names '{"#s": "status"}'
```

| Record shows | Cause | Fix |
|---|---|---|
| `DELETED` with `chunksDeleted` 0, for a use case not on the Knowledge Base | The chunks weren't in the index the record names, for example the index was deleted, or the document was indexed before ingestion recorded `indexName` | Find the chunks by `documentId` (step 4) and delete them, or upload and delete the file again |
| No change, and the log shows `removal_skipped_document_exists` | The file exists again: it was uploaded again after the delete, or only an old version was deleted | Nothing; delete the current version to remove the document |
| Stays `DELETING` | The Knowledge Base sync outlasted the Lambda | Check the sync job, as in [Bedrock Knowledge Base use cases](#bedrock-knowledge-base-use-cases). When it completes, the document is gone even though the record still says `DELETING` |
| Still `COMPLETE` | The removal event failed and is being retried, or it ended in the dead-letter queue (`IngestionDlqUrl`) | Check the Lambda logs for `removal_start` and the error after it (step 2). Once the cause is fixed, upload the file again and delete it again |

Removal events and uploads go through the same queue and can be handled out of order. A delete whose file has been uploaded again is skipped, and an upload whose file has been deleted since is skipped, so the bucket decides.

---

## Embedding model changed

If `embeddingModelId` was changed in config since documents were last ingested, searches don't find them: each vector records the model that made it, and searches only compare with the current model's, so a document's old chunks are skipped until it's re-ingested. Writes to an index can also fail with a dimension error when the new model's vectors are a different size. Follow [Changing the embedding model](bedrock-model-access.md#changing-the-embedding-model): the re-ingestion script rebuilds the indexes and ingests the documents and reviewed answers again.

> **Warning:** do not change `embeddingModelId` in production without planning a full re-ingestion window. All retrieval will be degraded until it completes.

---

## Large-scale ingestion monitoring

For bulk uploads (> 50 documents), monitor progress with a count by status:

```bash
aws dynamodb scan \
  --table-name ${APP}-ingestion \
  --projection-expression "#s" \
  --expression-attribute-names '{"#s": "status"}' \
  | jq '[.Items[].status.S] | group_by(.) | map({status: .[0], count: length})'
```

The ingestion Lambda has a 10-minute timeout and 2GB memory. If documents are consistently timing out, split them into smaller files before upload. Bulk uploads to Knowledge Base use cases are synced one at a time, so expect some `WAITING_FOR_SYNC` retries.
