# Runbook: Restoring Data

## What this is

How to get data back after it's deleted, overwritten or changed by mistake, and the service working again. Start with what was lost:

| What was lost | How it comes back | Go to |
|---|---|---|
| A document, a golden dataset or a reviewed answer's file | S3 keeps the old version for 90 days | [Files](#files) |
| A use case's settings | Every change is kept for good, with the settings before it | [A use case's settings](#a-use-cases-settings) |
| A whole table | DynamoDB keeps a backup for 35 days after the table is deleted | [A whole table](#a-whole-table) |
| A whole use case, deleted for good | From all of these, in order | [A use case deleted for good](#a-use-case-deleted-for-good) |
| Conversations, reviews, audit records or registry entries | Point-in-time recovery, to any second in the last 35 days | [Items in a table](#items-in-a-table) |
| Passages in the vector store | Its documents are ingested again | [A vector index](#a-vector-index) |

Some data has nothing to restore from, by design. Cached answers, token counters, WebSocket connections and agent results expire within days and are made again as people use the service. An ingestion record is made again when its document is ingested. AgentCore Memory, the preferences taken from users' conversations, has no backup: it builds up again from new conversations.

**Before you start:**

1. **Stop the cause.** If something is still deleting or changing data, such as a script or a wrong setting, stop it first.
2. **Note the time it went wrong, in UTC.** You restore to just before it. CloudTrail shows when a table was deleted, and an S3 version or a use case's history shows its own time.
3. **Act within the limits:** 35 days for tables, 90 days for files.

The commands need permission to restore, write to and delete DynamoDB tables, and to read and write the deployment's buckets. Set these once per terminal, from the repository root in the virtual environment. They give the commands below your deployment's Region and the names of its stacks and resources (`dev` is the environment; use yours):

```bash
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py dev --shell)"
KNOWLEDGE=${APP}-knowledge-${ACCOUNT}-${REGION}
FEEDBACK=${APP}-feedback-${ACCOUNT}-${REGION}
```

---

## Files

**Copy the old version over the file. Don't delete the delete marker**, though S3's own instructions suggest it. The file would come back, but S3 reports that as a removal, not an upload, so ingestion wouldn't index it and no question would find it.

### One file

List its versions, newest first. A deleted file has a delete marker as its latest:

```bash
KEY="documents/my-use-case/my-document.pdf"
aws s3api list-object-versions --bucket ${KNOWLEDGE} --prefix "${KEY}" \
  --query '{Versions: Versions[].[Key, VersionId, LastModified, Size, IsLatest], Deleted: DeleteMarkers[].[Key, VersionId, LastModified, IsLatest]}'
```

Set `VERSION` to the one you want and copy it over the file:

```bash
VERSION=the-version-id
aws s3api copy-object --bucket ${KNOWLEDGE} --key "${KEY}" --copy-source "${KNOWLEDGE}/${KEY}?versionId=${VERSION}"
```

A document is then ingested as if it had just been uploaded. To restore a reviewed answer's file, use `${FEEDBACK}` as the bucket and `corrections/<reviewId>.json` as the key. The feedback loop adds the answer again only if its review still approves it, and never one a person has removed.

### Every file deleted from a folder

This restores the files deleted **after** a time you give, so files people removed on purpose before then stay removed. List them first, and check the list:

```bash
FOLDER=documents/my-use-case/
SINCE=2026-12-29T14:00:00
aws s3api list-object-versions --bucket ${KNOWLEDGE} --prefix ${FOLDER} --output json \
  | jq -r --arg since ${SINCE} '(.Versions // []) as $versions
      | (.DeleteMarkers // [])[] | select(.IsLatest and .LastModified >= $since)
      | .Key as $key | select($key | endswith(".metadata.json") | not)
      | ([$versions[] | select(.Key == $key)] | max_by(.LastModified)) // empty
      | [.VersionId, .Key] | @tsv' > restore.tsv
cat restore.tsv
```

Then copy each one back, and delete the list:

```bash
while IFS=$'\t' read -r VERSION KEY; do
  aws s3api copy-object --bucket ${KNOWLEDGE} --key "${KEY}" \
    --copy-source "${KNOWLEDGE}/${KEY}?versionId=${VERSION}" --query CopyObjectResult.LastModified --output text
done < restore.tsv
rm restore.tsv
```

The list leaves out `.metadata.json` files, which ingestion writes again for a Knowledge Base use case.

### Check

The use case's Documents page in the admin console shows each document as Indexed, usually within a few minutes. If one fails, see [Document Ingestion Failures](document-ingestion-failures.md).

---

## A use case's settings

You don't need a table restore: the platform keeps [every change](../api-reference.md#use-case-registry) with the settings before and after it. Use the API rather than writing to the table, because the API checks the settings and moves the use case's documents if its index changes.

The commands need `API` and an administrator's `TOKEN`: sign in as in [step 6 of Getting started](../getting-started.md#6-register-your-first-use-case), which sets both.

**If it was only deregistered,** nothing was deleted. Choose **Re-register** in the admin console, or `PUT /registry/{useCaseId}` with `{"active": true}`.

**To undo a change,** list the use case's changes, newest first:

```bash
USE_CASE=my-use-case
curl -s "${API}/registry/${USE_CASE}/changes" -H "Authorization: Bearer ${TOKEN}" > changes.json
jq -r '.changes[] | [.changeId, .kind, (.changedByName // .changedVia), (.changedFields | join(","))] | @tsv' changes.json
```

Set `CHANGE` to the change's ID. This builds a request that puts back only the settings that change altered, and removes any it added, so later changes to other settings stay. Read it before you send it:

```bash
CHANGE="the-change-id"
jq --arg id "${CHANGE}" '.changes[] | select(.changeId == $id) | .before as $before
  | .changedFields | map({(.): $before[.]}) | add' changes.json > undo.json
cat undo.json
curl -s -X PUT "${API}/registry/${USE_CASE}" -H "Authorization: Bearer ${TOKEN}" \
  -H "Content-Type: application/json" -d @undo.json
rm changes.json undo.json
```

To undo several changes, start with the newest. The undo is recorded as a change too. If the use case answered with the wrong settings meanwhile, [clear its cached answers](semantic-cache-invalidation.md).

---

## Items in a table

DynamoDB restores into a new table, never the one you have. So you restore a temporary copy, copy the lost items from it into the live table, and delete the copy. The stacks and Lambdas aren't touched, and the service keeps running.

This works for the `conversations`, `hitl-queue`, `metrics` (audit records), `use-case-history` and `use-case-registry` tables.

**1. Restore a copy** from just before the loss. The copy has no indexes, which makes it quicker and cheaper:

```bash
KIND=conversations
COPY=${APP}-${KIND}-restored
aws dynamodb restore-table-to-point-in-time --source-table-name ${APP}-${KIND} --target-table-name ${COPY} \
  --restore-date-time 2026-12-29T14:00:00Z --global-secondary-index-override '[]' \
  --query TableDescription.TableStatus
```

`InvalidRestoreTimeException` means the time is outside what can be restored; the latest is usually five minutes ago. This prints the range:

```bash
aws dynamodb describe-continuous-backups --table-name ${APP}-${KIND} \
  --query ContinuousBackupsDescription.PointInTimeRecoveryDescription
```

**2. Wait** until this prints `ACTIVE`. A small table took about four minutes when this was tried; a large one takes longer:

```bash
aws dynamodb describe-table --table-name ${COPY} --query Table.TableStatus --output text
```

**3. See what's missing.** Without `--copy`, this changes nothing. It prints the items' keys, never what they hold:

```bash
python src/scripts/restore_items.py ${ENV} ${KIND} --from ${COPY}
```

**4. Check the list before copying it.** Everything deleted since the restore time is on it, including what was deleted on purpose:

- **Conversations their users erased.** Don't bring these back. This Logs Insights query on `/aws/lambda/<appName>-sessions` lists them, for as long as the logs are kept:

  ```
  filter message = "session_deleted"
  | fields @timestamp, session_id
  ```

- **Use cases deleted for good,** and their conversations.

If the list holds any, name the items you want with `--key`, which takes a partition key (a session, review or use case ID, or `REQUEST#<requestId>` for an audit record) and can be repeated.

**5. Copy them.** Items the live table already has are left as they are:

```bash
python src/scripts/restore_items.py ${ENV} ${KIND} --from ${COPY} --copy
```

To replace an item that was changed rather than deleted, name it and add `--overwrite`:

```bash
python src/scripts/restore_items.py ${ENV} ${KIND} --from ${COPY} --key the-session-id --overwrite --copy
```

For a use case's settings, [use its history](#a-use-cases-settings) instead: overwriting its registry entry doesn't move its documents if its index is different.

**6. Check, then delete the copy.** Run step 3 again: nothing you wanted should be missing. The copy holds the same personal data as the original and is charged for until it's deleted:

```bash
aws dynamodb delete-table --table-name ${COPY} --query TableDescription.TableStatus
```

A review brought back as waiting may be older than its 24-hour review window. A reviewer can still decide it, but the user isn't told the outcome.

---

## A vector index

The vector store has no backup and doesn't need one: every passage comes from a document or a reviewed answer, which are kept elsewhere.

**One index** (S3 Vectors or OpenSearch Serverless). This deletes what's left of the index and ingests the documents and reviewed answers of every use case on it again. **Those use cases find few or no documents until it finishes:**

```bash
INDEX=my-index
BACKEND=s3vectors
aws lambda invoke --function-name ${APP}-knowledge-index --invocation-type Event --cli-binary-format raw-in-base64-out \
  --payload "{\"reindex\": {\"index\": \"${INDEX}\", \"backend\": \"${BACKEND}\"}}" response.json
```

`BACKEND` is `s3vectors` or `opensearch`. The index is the use case's `knowledgeIndexName`.

**Every index.** The script for a change of embedding model does the same for each index, whether or not the model changed. The first command lists them and the second starts them:

```bash
python src/scripts/reingest_knowledge.py ${ENV} embedding-model
python src/scripts/reingest_knowledge.py ${ENV} embedding-model --queue
```

**The S3 Vectors bucket itself.** Create it again under the same name, then rebuild every index as above. With `kmsEncryptionKey` set, add `--encryption-configuration sseType=aws:kms,kmsKeyArn=<the key's ARN>`:

```bash
aws s3vectors create-vector-bucket --vector-bucket-name ${APP}-vectors-${ACCOUNT}-${REGION}
```

**A Bedrock Knowledge Base use case.** Copy its documents over themselves. Each then counts as changed, so the next sync embeds it again:

```bash
aws s3 cp s3://${KNOWLEDGE}/documents/my-use-case/ s3://${KNOWLEDGE}/documents/my-use-case/ \
  --recursive --exclude "*.metadata.json" --metadata-directive REPLACE
```

**Check** as in [see how far it got](knowledge-indexes.md#2-see-how-far-it-got), then ask the use case a question its documents answer.

---

## A whole table

When a table with point-in-time recovery is deleted, DynamoDB makes a backup of it as it was just before, and keeps it for 35 days. It can't be restored to an earlier time. Restoring it under its original name brings it back for the Lambdas, which find their tables by name. Until then, requests that need the table fail.

**1. Find the backup:**

```bash
KIND=conversations
TABLE=${APP}-${KIND}
aws dynamodb list-backups --table-name ${TABLE} --backup-type SYSTEM \
  --query 'BackupSummaries[].[BackupArn, BackupCreationDateTime, BackupStatus]' --output text
```

**2. Restore it,** with `BACKUP` set to its ARN, and wait until the second command prints `ACTIVE`. Its indexes and encryption come back with it:

```bash
BACKUP=the-backup-arn
aws dynamodb restore-table-from-backup --target-table-name ${TABLE} --backup-arn ${BACKUP} \
  --query TableDescription.TableStatus
aws dynamodb describe-table --table-name ${TABLE} --query Table.TableStatus --output text
```

**3. Turn point-in-time recovery back on.** A restored table doesn't have it, so a second loss couldn't be undone:

```bash
aws dynamodb update-continuous-backups --table-name ${TABLE} \
  --point-in-time-recovery-specification PointInTimeRecoveryEnabled=true
```

**4. Turn expiry back on,** for `conversations`, `metrics` and `semantic-cache` only. Without it, personal data is kept past its time:

```bash
aws dynamodb update-time-to-live --table-name ${TABLE} \
  --time-to-live-specification Enabled=true,AttributeName=ttl
```

**5. For `use-case-registry` only, [reconnect its history](#reconnect-the-registrys-history).**

**6. Check** that the service works: ask a question, and open the admin console.

The stacks don't notice the change, because the name is the same. The table's tags aren't restored, so add them again if you report costs by tag.

A table without point-in-time recovery (`cost-budgets`, `ingestion`, `ws-connections` and `async-results`) has no backup, and CloudFormation doesn't replace one deleted outside it. Create it again by hand with the keys, indexes and `ttl` setting in the stack's template. All but `ingestion` can start empty; to fill that one, copy the documents over themselves, as for [a Knowledge Base use case](#a-vector-index).

### Reconnect the registry's history

The registry table has a stream, which records each change to a use case. A restored table gets a new stream, which the history Lambda isn't allowed to read and isn't connected to. Use cases work without it, but changes aren't recorded.

Turn the stream on and let the Lambda's role read it:

```bash
aws dynamodb update-table --table-name ${APP}-use-case-registry \
  --stream-specification StreamEnabled=true,StreamViewType=NEW_AND_OLD_IMAGES --query TableDescription.LatestStreamArn
STREAM=$(aws dynamodb describe-table --table-name ${APP}-use-case-registry --query Table.LatestStreamArn --output text)
FUNCTION=${APP}-use-case-history
ROLE=$(aws lambda get-function-configuration --function-name ${FUNCTION} --query Role --output text)
aws iam put-role-policy --role-name ${ROLE##*/} --policy-name restored-registry-stream --policy-document "{
  \"Version\": \"2012-10-17\", \"Statement\": [{\"Effect\": \"Allow\", \"Resource\": \"${STREAM}\",
  \"Action\": [\"dynamodb:DescribeStream\", \"dynamodb:GetRecords\", \"dynamodb:GetShardIterator\"]}]}"
```

Then connect it, with the same settings as before:

```bash
DLQ=$(aws sqs get-queue-attributes --attribute-names QueueArn --query Attributes.QueueArn --output text \
  --queue-url "$(aws sqs get-queue-url --queue-name ${FUNCTION}-dlq --query QueueUrl --output text)")
aws lambda create-event-source-mapping --function-name ${FUNCTION} --event-source-arn ${STREAM} \
  --starting-position TRIM_HORIZON --batch-size 10 --maximum-retry-attempts 10 --bisect-batch-on-function-error \
  --function-response-types ReportBatchItemFailures \
  --destination-config "{\"OnFailure\": {\"Destination\": \"${DLQ}\"}}" --query State
```

To check, change a use case's description in the admin console: its history shows the change within a minute.

The new connection and the `restored-registry-stream` policy aren't part of the Orchestration stack, which still has the old ones. Leave both in place, and delete the policy before you delete the stack, or the stack can't delete the role.

---

## A use case deleted for good

[Deleting a use case](../guides/building-use-cases.md#removing-a-use-case) removes its settings, files, index and conversations. Most of it can be brought back, in this order, once the deletion has finished:

1. **Its settings.** Its history is kept, and the `deleted` change holds them. This registers it again with them, active and open to the same groups. It needs `API` and `TOKEN` as [above](#a-use-cases-settings):

   ```bash
   USE_CASE=my-use-case
   curl -s "${API}/registry/${USE_CASE}/changes" -H "Authorization: Bearer ${TOKEN}" \
     | jq '[.changes[] | select(.kind == "deleted")][0].before | del(.active)' > use-case.json
   curl -s -X POST "${API}/registry" -H "Authorization: Bearer ${TOKEN}" \
     -H "Content-Type: application/json" -d @use-case.json
   rm use-case.json
   ```

2. **Its reviewed answers.** Restore their files in the feedback bucket [one at a time](#one-file). Its reviews were kept, so the feedback loop adds each approved answer again.
3. **Its documents and golden dataset.** [Restore the folders](#every-file-deleted-from-a-folder) `documents/<useCaseId>/` and `eval/<useCaseId>/`, with `SINCE` just before the deletion. Restoring the documents rebuilds its index.
4. **Its conversations.** Copy them back [from a restored copy](#items-in-a-table) of the `conversations` table, with a `--key` for each session. Conversations expire after 7 days, so there may be few left.

---

## What has been tried

These steps were followed on a deployment on 29 Dec 2026, on test data: restoring a deleted document, undoing a settings change, copying deleted conversation items back, rebuilding an S3 Vectors index, and bringing back the settings, document and index of a use case deleted for good. Restoring a whole table (steps 1 to 4) was tried on a spare table with no indexes.

These haven't been tried, so take more care with them: reconnecting the registry's history, restoring a reviewed answer's file or a table with indexes, creating the S3 Vectors bucket again, and anything on OpenSearch Serverless or a Bedrock Knowledge Base.

---

## Afterwards

- **Repeat any erasures.** If a restore brought back something a user had asked to be erased, erase it again: [what an erasure request deletes](managing-users.md#what-an-erasure-request-deletes).
- **Clear cached answers** if the wrong documents or settings were in use meanwhile: [Semantic Cache Invalidation](semantic-cache-invalidation.md).
- **Check the alarms.** Failures during the loss can leave messages in the dead-letter queues, which keep their alarms on until they're dealt with: [Alarm Triage](alarm-triage.md).
