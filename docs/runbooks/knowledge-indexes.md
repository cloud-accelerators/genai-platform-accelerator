# Runbook: Knowledge Indexes

## What this is

Each use case's documents are kept in a knowledge index, in S3 Vectors or OpenSearch Serverless (a Bedrock Knowledge Base use case's "index" is a label on its documents instead). Two use cases can share one. The `<appName>-knowledge-index` Lambda (Orchestration stack) looks after them in these ways:

- **It moves a use case's documents** when its index name (`knowledgeIndexName`) or vector store (`vectorStoreBackend`) changes. The registry starts the move in the background; the Lambda clears the old index, sends the use case's own documents back to ingestion and writes its reviewed answers to the new index.
- **It ingests everything again after a deployment change** to `vectorStoreBackend` or `embeddingModelId`, when `src/scripts/reingest_knowledge.py` starts it: it moves each use case that follows the deployment's store, or rebuilds each index at the new embedding model's vector size.
- **It checks daily, at 07:30 UTC, for use cases whose index settings could show documents to the wrong people**: active ones sharing an index with one that other groups may ask. It emails the alert topic every day while any is left, saying what to do. There's no alarm for this. `{"checkOrphans": true}` returns them as `accessProblems`.
- **At the same time, it checks for orphaned indexes**: indexes no registered use case uses. It emails the alert topic about them, every day while any is left, and publishes `OrphanedIndexes`.

If an index has been deleted by mistake, see [Restoring Data](restoring-data.md#a-vector-index).

How indexes, sharing and moves work is in [Knowledge indexes](../guides/documents-and-knowledge-indexes.md#knowledge-indexes). This runbook is for when something needs doing.

Set these once per terminal, from the repository root in the virtual environment. They give the commands below your deployment's Region and the names of its stacks and resources (`dev` is the environment; use yours):

```bash
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py dev --shell)"
VECTORS=${APP}-vectors-${ACCOUNT}-${REGION}
BUCKET=${APP}-knowledge-${ACCOUNT}-${REGION}
```

`VECTORS` is the S3 Vectors bucket: check its name with `aws s3vectors list-vector-buckets`.

---

## Alarms

| Alarm | Means | Section |
|---|---|---|
| `<appName>-knowledge-index-errors` | A move, a rebuild or the daily check failed | [A move failed or didn't finish](#a-move-failed-or-didnt-finish) |
| `<appName>-orphaned-indexes` | The daily check found an index no registered use case uses | [Orphaned indexes](#orphaned-indexes) |

Both return to OK on a day with nothing to report.

---

## Orphaned indexes

The email names each orphaned index, its vector store, and the command to delete it. It never reports the Knowledge Base's own index (`<appName>-bedrock-kb`), or the index of a use case being deleted for good.

### 1. See what's in it

The first passages tell you whose documents they are:

```bash
INDEX=the-orphaned-index
aws s3vectors list-vectors --vector-bucket-name ${VECTORS} --index-name ${INDEX} \
  --return-metadata --max-items 5 \
  --query 'vectors[].metadata.{source: source, useCase: useCaseId}' --output table
```

`source` is each document's S3 key, such as `documents/hr-faq/leave.pdf`, so it also names the folder the documents came from.

An OpenSearch Serverless collection accepts requests only through its VPC endpoint, so you can't look inside one of its indexes from your machine. List the folder of the same name instead: `aws s3 ls s3://${BUCKET}/documents/${INDEX}/`.

### 2. Work out why it's there, and act

| Where it came from | How to tell | What to do |
|---|---|---|
| A use case deletion that failed | The use case is still in the admin console's Deregistered list, and **Delete permanently** says the last deletion stopped | Delete it again from there, which finishes the job, or delete the index |
| A move that failed | The passages' `useCase` is a registered use case that now uses another index | Make sure that use case's documents are in its current index (its Documents page in the admin console shows each as Indexed), then delete the index |
| An index someone should use | You know which use case it belongs to | Set it as that use case's index name through the API (the console only offers indexes a use case already uses): `PUT /registry/{useCaseId}` with `{"knowledgeIndexName": "<index>"}`. That use case's own documents move into it too |
| Documents uploaded to a folder no use case is registered for, such as a typo in `documents/<name>/` | `aws s3 ls s3://${BUCKET}/documents/${INDEX}/` lists files, and no use case has that ID | Register the use case with that ID, which then uses the index; or delete the folder (`aws s3 rm s3://${BUCKET}/documents/${INDEX}/ --recursive`), which removes the passages, then delete the index (step 3) |

An orphaned index's passages stay searchable by any use case set to that name later, so don't leave one that holds documents people shouldn't see.

### 3. Delete it

**S3 Vectors:**

```bash
aws s3vectors delete-index --vector-bucket-name ${VECTORS} --index-name ${INDEX}
```

**OpenSearch Serverless** accepts requests only through its VPC endpoint, so the `<appName>-knowledge-index` Lambda deletes the index from inside the VPC. It refuses an index a registered use case uses:

```bash
aws lambda invoke --function-name ${APP}-knowledge-index --cli-binary-format raw-in-base64-out \
  --payload "{\"deleteIndex\": {\"index\": \"${INDEX}\", \"backend\": \"opensearch\"}}" deleted.json
jq . deleted.json
```

`"deleted": false` means the index was already gone.

The daily check's listing of OpenSearch Serverless indexes hasn't yet been tried on a real collection. If the check fails on an OpenSearch Serverless deployment, the `knowledge-index-errors` alarm fires; its log (below) says why.

### 4. Check, without emailing

```bash
aws lambda invoke --function-name ${APP}-knowledge-index \
  --payload '{"checkOrphans": true, "notify": false}' --cli-binary-format raw-in-base64-out orphans.json
jq '.orphans' orphans.json
```

An empty list means nothing is left. The alarm returns to OK after the next daily check. `jq '.indexes' orphans.json` lists every index the check found in each store, which is the way to see an OpenSearch Serverless collection's indexes from outside the VPC.

---

## Re-ingesting after a deployment change

Changing the deployment's `vectorStoreBackend` or `embeddingModelId` leaves the use cases affected finding nothing until their documents are ingested again. After the deploy, run `src/scripts/reingest_knowledge.py`: [after the switch](../guides/choosing-a-vector-store.md#after-the-switch) for a store, [changing the embedding model](bedrock-model-access.md#changing-the-embedding-model) for a model. The script asks the Lambda which jobs are needed, lists them and, with `--queue`, starts each in the background:

- **A store change** starts a move for each use case with no `vectorStoreBackend` of its own, from the old store to the new one under the same index name. An old store the switch removed, as one to or from OpenSearch Serverless does, is skipped (`oldIndex` is `store removed`).
- **A model change** starts a rebuild for each index in S3 Vectors or OpenSearch Serverless, once however many use cases share it. A rebuild logs `reindex_start`, deletes the index (on OpenSearch Serverless it then waits 90 seconds, logging `opensearch_index_delete_settling`, because the collection finishes a delete in the background), then logs `reindex_queued` with `useCaseIds`, `documentsQueued` and `reviewedAnswersQueued`.

Follow the documents as in [see how far it got](#2-see-how-far-it-got). Running the script again is safe: documents are indexed again in place of themselves, and reviewed answers are written over themselves. A rebuild run again deletes the index again, so its use cases find nothing until ingestion finishes once more.

---

## A move failed or didn't finish

A move starts when a registered use case's index name or vector store is saved with a new value. Saving the same value again doesn't start another: the registry only moves documents when the index or vector store actually changes. A move that fails is retried twice by Lambda, then trips `<appName>-knowledge-index-errors`.

### 1. Find the error

In CloudWatch Logs Insights, on the `/aws/lambda/<appName>-knowledge-index` log group:

```
fields @timestamp, level, message, use_case_id, error
| filter message like /move|reindex/ or level = "ERROR"
| sort @timestamp desc
| limit 50
```

A move logs `move_start` with the old and new index, then `move_queued` with what it did: `oldIndex` (`deleted`, `kept` for a shared one, `relabelled` within a Knowledge Base, or `left Knowledge Base`), `documentsQueued` and `reviewedAnswersQueued`. Missing `move_queued` means it stopped part-way; the error says where.

### 2. See how far it got

- **The old index**: gone if no other use case uses it (`aws s3vectors list-indexes --vector-bucket-name ${VECTORS}`).
- **The documents**: the use case's Documents page in the admin console shows each one Indexing, then Indexed. Or check the ingestion records, which name the index each document is in:

  ```bash
  USE_CASE=my-use-case
  aws dynamodb scan --table-name ${APP}-ingestion \
    --filter-expression "begins_with(s3Key, :p)" --expression-attribute-values "{\":p\": {\"S\": \"documents/${USE_CASE}/\"}}" \
    --query 'Items[].{key: s3Key.S, index: indexName.S, status: status.S}' --output table
  ```

  Every document should be in the new index, `COMPLETE`. A document stuck or `FAILED` is an ingestion problem: see [Document Ingestion Failures](document-ingestion-failures.md).

### 3. Run it again

Moving again is safe: an old index that's already gone is skipped, documents are indexed again in place of themselves, and reviewed answers are written over themselves. Take the move's details from the registry's log, on `/aws/lambda/<appName>-use-case-registry`:

```
fields @timestamp, useCaseId, fromIndex, fromBackend, toIndex, toBackend
| filter message = "index_move_started"
| sort @timestamp desc
| limit 10
```

Then start it, in the background as the registry does:

```bash
aws lambda invoke --function-name ${APP}-knowledge-index --invocation-type Event \
  --cli-binary-format raw-in-base64-out response.json --payload '{"move": {"useCaseId": "quick-answers",
  "fromIndex": "policy-assistant", "fromBackend": "s3vectors", "toIndex": "quick-answers", "toBackend": "s3vectors"}}'
```

Then check again as in step 2.

### A move out of a Bedrock Knowledge Base

Leaving the Knowledge Base deletes the use case's metadata files and starts a sync, so its documents stop being found there. If a sync was already running, the new one isn't started (`move_kb_sync_not_started` in the log) and the next sync finishes the job, which any upload starts. To start one now, use the Knowledge Base's data source in the Bedrock console (**Sync**).
