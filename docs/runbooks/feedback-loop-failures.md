# Runbook: Feedback Loop Failures

## What this is

The feedback loop indexes the approved answers that reviewers choose to add into the vector store (OpenSearch Serverless or S3 Vectors, per `vectorStoreBackend`), so later questions can use them ([how they're used](../api-reference.md#how-an-added-answer-is-used)). These runbook steps call them corrections, like the files they're saved in, even when the reviewer approved the draft unchanged. The flow is:

1. A HITL reviewer approves a review via `PUT /hitl/{reviewId}` (`hitl-review-api`), with a general version of the question as `knowledgeQuestion`. **Without it, nothing is added: the steps below don't happen, and the review stays `APPROVED`.** The HITL record is set to `APPROVED`
2. Once the approval has gone through, the general question, the approved answer, its sources, and the review and use case IDs are written to `s3://<appName>-feedback-{account}-{region}/corrections/{reviewId}.json`. While the review's workflow is waiting, its `SaveCorrection` step writes it (`<appName>-hitl-workflow`). After the review window, or for a review with no workflow, `hitl-review-api` writes it. A decision that fails writes nothing
3. S3 sends an event to the `<appName>-feedback-queue` SQS queue (Foundation stack), which triggers the `<appName>-feedback-loop` Lambda (Knowledge stack). Failed messages are retried 3 times, then moved to `<appName>-feedback-dlq`
4. The Lambda embeds `Q: … A: …`, writes it as document `correction-{reviewId}` into the use case's `knowledgeIndexName` (from the registry, falling back to an index named after the use case), and sets the HITL record to `RESOLVED`. First it reads the review: the answer is added only if the review is `APPROVED` (or already `RESOLVED`) with the same general question and answer, and hasn't been removed. Otherwise it's logged as `correction_skipped_review_not_approved` with the reason, counted as `CorrectionsSkipped`, and the review is left as it is. If the review changes between that check and setting `RESOLVED`, the answer is taken out again (`correction_review_changed_after_check`, `CorrectionReviewChanged`). A file without `knowledgeQuestion` can hold the user's own question, so it's never indexed, including when its use case moves to another index. It's logged as `correction_skipped_no_general_question` and counted as `CorrectionsSkipped`

If this pipeline breaks, corrections accumulate without being indexed — the model keeps giving wrong answers even after a human reviewed the query.

---

## Checking for failed corrections

**Approved corrections not yet processed:**

Set these once per terminal, from the repository root in the virtual environment. They give the commands below your deployment's Region and the names of its stacks and resources (`dev` is the environment; use yours):

```bash
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py dev --shell)"
```

```bash
aws dynamodb scan \
  --table-name ${APP}-hitl-queue \
  --filter-expression "#s = :approved AND attribute_exists(knowledgeQuestion)" \
  --expression-attribute-names '{"#s": "status"}' \
  --expression-attribute-values '{":approved": {"S": "APPROVED"}}' \
  | jq '.Items[] | {reviewId: .reviewId.S, useCaseId: .useCaseId.S, reviewedAt: .reviewedAt.S}'
```

The Lambda moves each record from `APPROVED` to `RESOLVED`, so an `APPROVED` record with a `reviewedAt` more than a few minutes old is stuck. A `RESOLVED` record can still have failed indexing: check the `CorrectionIndexErrors` metric and the `correction_index_error` log event.

**Lambda error rate:**

```bash
aws logs filter-log-events \
  --log-group-name /aws/lambda/${APP}-feedback-loop \
  --filter-pattern "ERROR" \
  --start-time $(( ($(date +%s) - 86400) * 1000 )) \
  | jq '.events[].message | fromjson | {time: .timestamp, error: .message}'
```

---

## Common failure causes

### Corrections stuck in the dead-letter queue

If the Lambda fails the same correction 3 times (for example it can't read the S3 object, the embedding call fails, or the HITL table update fails), SQS moves the message to `<appName>-feedback-dlq`, and the `<appName>-feedback-dlq-messages` alarm stays in `ALARM` until the queue is empty. Vector store write errors are logged (`correction_index_error`) and counted (`CorrectionIndexErrors`) but do not fail the message.

**Check:**

```bash
DLQ_URL=$(aws cloudformation list-exports \
  --query "Exports[?Name=='${APP}-feedback-dlq-url'].Value" --output text)
aws sqs get-queue-attributes --queue-url "$DLQ_URL" \
  --attribute-names ApproximateNumberOfMessages
```

**Fix:** once the cause is fixed, move the messages back to `<appName>-feedback-queue` with `aws sqs start-message-move-task --source-arn <dlq-arn>`, which redrives them to the original queue.

### S3 trigger not firing

If the `hitl-review-api` writes a correction record to DynamoDB but no S3 file is created, the Lambda is never triggered.

**Check:** if the `<appName>-hitl-workflow-failed` alarm fired with `CorrectionNotSaved`, the workflow's `SaveCorrection` step couldn't write the file ([A review workflow failed](hitl-queue-management.md#a-review-workflow-failed)). For a decision made after the review window, inspect `hitl-review-api` logs for S3 put errors:

```bash
aws logs filter-log-events \
  --log-group-name /aws/lambda/${APP}-hitl-review-api \
  --filter-pattern "s3" \
  --start-time $(( ($(date +%s) - 86400) * 1000 ))
```

**Fix:** if the S3 put is failing due to an IAM issue, check that the `<appName>-hitl-workflow` state machine's role and the `hitl-review-api` Lambda execution role have `s3:PutObject` on `<appName>-feedback-{account}-{region}/corrections/*`.

### Vector store write failure

The Lambda read and embedded the correction but failed to write it to the vector store (`correction_index_error` in the logs).

**Common causes:**

| Backend | Error | Cause | Fix |
|---|---|---|---|
| OpenSearch Serverless | `URLError` or a timeout | Collection unreachable | The collection accepts requests only through the `<appName>-kb-vpce` endpoint, which its `<appName>-net-policy` network policy names. Check the Lambda runs in the VPC's private subnets and the endpoint's security group accepts HTTPS from it |
| OpenSearch Serverless | `HTTP Error 403` | The Lambda's role isn't in the `<appName>-data-know` data access policy, or lacks `aoss:APIAccessAll` | Redeploy the Knowledge stack, which names `inbound-rag` and `feedback-loop` in that policy |
| S3 Vectors | `AccessDeniedException` | Lambda role missing the `S3Vectors` statement | Redeploy the Knowledge stack; the statement is added when `vectorStoreBackend` is `s3vectors` |
| S3 Vectors | `ValidationException` on dimension | The index was created with a different embedding model | Recreate the index, or set `embeddingModelId` back to the model that created it |

**Re-run the Lambda against a correction file:**

```bash
aws lambda invoke \
  --function-name ${APP}-feedback-loop \
  --payload '{
    "Records": [{
      "s3": {
        "bucket": {"name": "${APP}-feedback-${ACCOUNT}-${REGION}"},
        "object": {"key": "corrections/test-correction.json"}
      }
    }]
  }' \
  /tmp/feedback-result.json && cat /tmp/feedback-result.json
```

(First create a test correction file in S3.)

### Embedding model failure

`get_embedding` calls the embedding model (`embeddingModelId`) for the corrected answer. If the model is throttled or unavailable, the Lambda fails the message, SQS retries it, and after 3 failures it lands in `<appName>-feedback-dlq`. The HITL record stays `APPROVED`.

**Check logs for Bedrock errors:**

```bash
aws logs filter-log-events \
  --log-group-name /aws/lambda/${APP}-feedback-loop \
  --filter-pattern "ThrottlingException" \
  --start-time $(( ($(date +%s) - 86400) * 1000 ))
```

**Fix:** once the model is available, redrive the DLQ (see above) or re-trigger the correction manually (see below).

---

## Manually re-triggering a stuck correction

If a correction is stuck and the root cause is fixed, re-trigger it by re-uploading the correction file to S3:

```bash
REVIEW_ID="review-abc123"
BUCKET="${APP}-feedback-${ACCOUNT}-${REGION}"
```

Get the correction from DynamoDB:

```bash
aws dynamodb get-item \
  --table-name ${APP}-hitl-queue \
  --key "{\"reviewId\":{\"S\":\"${REVIEW_ID}\"}}" \
  | jq '.Item | {
      reviewId: .reviewId.S,
      useCaseId: .useCaseId.S,
      knowledgeQuestion: .knowledgeQuestion.S,
      correctedAnswer: .correctedAnswer.S
    }' > /tmp/correction.json
```

Re-upload to trigger Lambda:

```bash
aws s3 cp /tmp/correction.json \
  s3://${BUCKET}/corrections/${REVIEW_ID}.json
```

---

Only do this for a review with a `knowledgeQuestion`. Never put the user's own question there: other users could see it.

---

## Removing every copy of a correction

Use this when a correction holds personal details, or its file has no `knowledgeQuestion`, so it may hold the user's own question. To find those files, list the corrections and check each one:

```bash
BUCKET="${APP}-feedback-${ACCOUNT}-${REGION}"
aws s3api list-objects-v2 --bucket ${BUCKET} --prefix corrections/ --query "Contents[].Key" --output text
```

With `REVIEW_ID` set to the review's ID, this prints `true` if the file has a general question. It doesn't show the text:

```bash
aws s3 cp s3://${BUCKET}/corrections/${REVIEW_ID}.json - | jq 'has("knowledgeQuestion")'
```

1. **Review it.** If the answer is still useful, note it without personal details, so it can be added again as a document.
2. **Remove it:** use **Remove** on the use case's Documents page in the admin console, or `DELETE /registry/{useCaseId}/corrections/{reviewId}`. This takes it out of the knowledge base and deletes its saved copy. If it was already removed (`404`), its saved copy may still be there, and step 3 deletes it.
3. **Delete its old versions,** or leave them for S3 to delete 90 days after the file is. List them first, then delete each one by its version ID, including the delete marker. **This can't be undone:**

   ```bash
   aws s3api list-object-versions --bucket ${BUCKET} --prefix corrections/${REVIEW_ID}.json --query "[Versions[].VersionId, DeleteMarkers[].VersionId]"
   ```

   With `VERSION_ID` set to each one in turn:

   ```bash
   aws s3api delete-object --bucket ${BUCKET} --key corrections/${REVIEW_ID}.json --version-id ${VERSION_ID}
   ```

   With a Bedrock Knowledge Base, the correction was also saved in the knowledge bucket as `documents/<useCaseId>/corrections/correction-<reviewId>.txt`. Do the same there.
4. **Clear cached answers** that used it ([Semantic Cache Invalidation](semantic-cache-invalidation.md)), or wait for them to expire.

Copies also stay in the review, in audit records and conversations of answers that used it, and in point-in-time recovery, for the times in [what an erasure request deletes](managing-users.md#what-an-erasure-request-deletes).

---

## Verifying a correction was indexed

After the Lambda runs, the HITL record should be `RESOLVED` and the log should show `correction_indexed`. Each correction is stored with the key and `documentId` `correction-{reviewId}`, which ties it to its review, and a readable `source`, `Reviewed answer: <the general question>`, in the use case's `knowledgeIndexName`; that's the name answers list it under. With a Bedrock Knowledge Base, the correction is saved as `documents/<useCaseId>/corrections/correction-{reviewId}.txt` and listed as `Reviewed answer`.

**Corrections indexed before readable names** are listed as `human-correction/{reviewId}`. To rename them, write their files again, which runs the feedback loop on each and replaces the stored record (the reviews stay `RESOLVED`). `BUCKET` and `REGION` are set as in the steps above:

```bash
aws s3 cp s3://${BUCKET}/corrections/ s3://${BUCKET}/corrections/ --recursive --metadata-directive REPLACE --region ${REGION}
```

**S3 Vectors:**

```bash
aws s3vectors get-vectors \
  --vector-bucket-name "${APP}-vectors-${ACCOUNT}-${REGION}" \
  --index-name hr-policies \
  --keys "correction-${REVIEW_ID}" \
  --return-metadata
```

**OpenSearch Serverless** accepts requests only through its VPC endpoint, so check the feedback loop's log for the review instead:

```bash
aws logs filter-log-events \
  --log-group-name /aws/lambda/${APP}-feedback-loop \
  --filter-pattern "\"${REVIEW_ID}\"" \
  --start-time $(( ($(date +%s) - 86400) * 1000 )) \
  | jq -r '.events[].message | fromjson | .message'
```

`correction_indexed` means it was written; `correction_index_error` means it wasn't (see [vector store write failure](#vector-store-write-failure)).

---

## Correction quality issues

If corrections are being indexed but future queries still return incorrect answers, possible causes:

- **Low retrieval score** — the correction chunk isn't being retrieved for the relevant query. Check `ragTopK` and whether the correction's embedding similarity is above the retrieval threshold.
- **Cache not invalidated** — the old (incorrect) answer is still in the semantic cache for that query. See [semantic-cache-invalidation.md](semantic-cache-invalidation.md).
- **System prompt overrides correction** — the system prompt is steering the model to a different answer regardless of context. Review the use case system prompt.
