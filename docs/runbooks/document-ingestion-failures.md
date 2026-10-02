# Runbook: Document Ingestion Failures

## What this is

Document ingestion is triggered automatically when a file is uploaded to `s3://accelerator-knowledge-{account}-{region}/documents/{useCaseId}/`. The `accelerator-ingestion` Lambda chunks the document, generates embeddings via Titan, and indexes the chunks into OpenSearch Serverless (or S3 Vectors). Status is recorded in the `accelerator-ingestion` DynamoDB table.

Failures are silent from the user's perspective — documents simply don't appear in search results.

---

## Symptoms

- Users report that recently uploaded documents aren't being found
- RAG responses reference outdated information despite new documents being uploaded
- Context recall drops in RAGAS evaluation (see [ragas-evaluation.md](ragas-evaluation.md))

---

## Step 1 — Check ingestion status

```bash
# Find failed documents
aws dynamodb scan \
  --table-name accelerator-ingestion \
  --filter-expression "#s = :failed" \
  --expression-attribute-names '{"#s": "status"}' \
  --expression-attribute-values '{":failed": {"S": "FAILED"}}' \
  --projection-expression "documentId, s3Key, errorMessage, updatedAt"

# Find documents stuck in PROCESSING (> 15 min old suggests Lambda timeout)
aws dynamodb scan \
  --table-name accelerator-ingestion \
  --filter-expression "#s = :processing" \
  --expression-attribute-names '{"#s": "status"}' \
  --expression-attribute-values '{":processing": {"S": "PROCESSING"}}'
```

---

## Step 2 — Check Lambda logs for the error

```bash
aws logs filter-log-events \
  --log-group-name /aws/lambda/accelerator-ingestion \
  --filter-pattern "ERROR" \
  --start-time $(date -u -d '24 hours ago' +%s000) \
  | jq '.events[].message' | head -20
```

Common errors and what they mean:

| Error | Cause | Fix |
|---|---|---|
| `UnsupportedDocumentException` | File format not supported | Convert to PDF or plain text before uploading |
| `EmbeddingError` | Titan embedding model unavailable | Check model access; see [bedrock-model-access.md](bedrock-model-access.md) |
| `OpenSearch connection refused` | OpenSearch collection not active | Check collection status in AWS console |
| `Lambda timeout` | Document too large | Split into smaller files (< 50 pages recommended) |
| `AccessDeniedException` | Lambda role missing OpenSearch permissions | Check IAM role `accelerator-lambda-role` has `aoss:APIAccessAll` |

---

## Step 3 — Re-trigger ingestion

Re-uploading the file to S3 triggers the Lambda again via the S3 event notification:

```bash
# Re-upload a single document
aws s3 cp ./my-document.pdf \
  s3://accelerator-knowledge-{account}-{region}/documents/hr-assistant/my-document.pdf

# Re-upload an entire directory
aws s3 sync ./documents/ \
  s3://accelerator-knowledge-{account}-{region}/documents/hr-assistant/ \
  --exclude "*.DS_Store"
```

Or invoke the ingestion Lambda directly with a synthetic S3 event:

```bash
aws lambda invoke \
  --function-name accelerator-ingestion \
  --payload '{
    "Records": [{
      "s3": {
        "bucket": {"name": "accelerator-knowledge-{account}-{region}"},
        "object": {"key": "documents/hr-assistant/my-document.pdf"}
      }
    }]
  }' \
  /tmp/ingestion-result.json && cat /tmp/ingestion-result.json
```

---

## Step 4 — Verify the document is indexed

After re-ingestion, confirm chunks appear in OpenSearch:

```bash
# Query inbound-rag Lambda directly
aws lambda invoke \
  --function-name accelerator-inbound-rag \
  --payload '{
    "query": "a phrase from the document",
    "topK": 3,
    "indexName": "hr-knowledge"
  }' \
  /tmp/rag-result.json && cat /tmp/rag-result.json
```

If chunks are returned with the expected source, ingestion succeeded.

---

## Embedding model changed

If `embeddingModelId` was changed in config since documents were last ingested, existing vectors are incompatible with new query embeddings — search quality will be zero even though the documents appear indexed. This requires full re-ingestion:

```bash
# Re-upload all documents to trigger re-ingestion with the new model
aws s3 sync \
  s3://accelerator-knowledge-{account}-{region}/documents/ \
  /tmp/knowledge-backup/

aws s3 rm \
  s3://accelerator-knowledge-{account}-{region}/documents/ --recursive

aws s3 sync \
  /tmp/knowledge-backup/ \
  s3://accelerator-knowledge-{account}-{region}/documents/
```

> **Warning:** do not change `embeddingModelId` in production without planning a full re-ingestion window. All retrieval will be degraded until it completes.

---

## Large-scale ingestion monitoring

For bulk uploads (> 50 documents), monitor progress:

```bash
# Count by status
aws dynamodb scan \
  --table-name accelerator-ingestion \
  --projection-expression "#s" \
  --expression-attribute-names '{"#s": "status"}' \
  | jq '[.Items[].status.S] | group_by(.) | map({status: .[0], count: length})'
```

The ingestion Lambda has a 10-minute timeout and 2GB memory. If documents are consistently timing out, split them into smaller files before upload.
