# Runbook: HITL Queue Management

## What this is

When LLM-as-Judge scores a response below `judgeConfidenceThreshold`, the response is held and a human review is requested via the `genai-accelerator-hitl-workflow` Step Functions state machine. The workflow uses a `WAIT_FOR_TASK_TOKEN` pattern — it pauses indefinitely (up to 24 hours) waiting for a reviewer to approve or reject via the HITL Review API.

The user whose query triggered escalation does **not** receive the low-confidence answer. They receive a message indicating their query is under review.

Reviewers interact via the HITL Review API (authenticated with Cognito or the platform's configured auth mode). Email notifications are sent to `hitlNotificationEmail` in config.

---

## Viewing the pending review queue

```bash
aws dynamodb scan \
  --table-name genai-accelerator-hitl-queue \
  --filter-expression "#s = :pending" \
  --expression-attribute-names '{"#s": "status"}' \
  --expression-attribute-values '{":pending": {"S": "PENDING"}}' \
  --projection-expression "reviewId, useCaseId, originalQuery, judgeScore, createdAt"
```

Or via the API:

```bash
curl https://{api}/hitl \
  -H "Authorization: Bearer {token}"
```

---

## Actioning a review

**Approve** — send the user a verified answer. Leave out `correctedAnswer` to approve the draft as it is, or give the full corrected answer if the draft was wrong; whichever is approved is saved on the review as `correctedAnswer`. The answer is indexed into the vector store (OpenSearch Serverless or S3 Vectors) by the feedback loop, so future queries can retrieve it:

```bash
curl -X PUT https://{api}/hitl/{reviewId} \
  -H "Authorization: Bearer {token}" \
  -H "Content-Type: application/json" \
  -d '{
    "action": "approve",
    "correctedAnswer": "The correct answer is...",
    "reviewerNotes": "optional"
  }'
```

**Reject** — the query shouldn't be answered. Nothing is indexed:

```bash
curl -X PUT https://{api}/hitl/{reviewId} \
  -H "Authorization: Bearer {token}" \
  -H "Content-Type: application/json" \
  -d '{"action": "reject", "reviewerNotes": "optional"}'
```

Both actions send the Step Functions task token, which resumes the workflow and notifies the original user.

---

## What happens at the 24-hour timeout

The review step waits up to `hitlTimeoutHours` (default 24). If no decision is submitted in that time:

- The workflow ends in its `HitlReviewTimeout` state (error `ReviewTimeout`)
- The review stays `PENDING` in `genai-accelerator-hitl-queue`, and can still be decided
- The original user is **not notified** — they remain waiting

A decision made after the window still counts: the review is marked `APPROVED` or `REJECTED` and an approved correction feeds the knowledge base. The API's response says `"userNotified": false`, and `genai-accelerator-hitl-review-api` logs `hitl_review_window_expired`.

A decision made in the first seconds after an escalation, before the workflow has saved its task token, gets `409` ("isn't ready for a decision yet") and the review stays `PENDING`; try again.

Find reviews older than the window that are still pending (replace the date with 24 hours ago):

```bash
aws dynamodb scan \
  --table-name genai-accelerator-hitl-queue \
  --filter-expression "#s = :pending AND createdAt < :cutoff" \
  --expression-attribute-names '{"#s": "status"}' \
  --expression-attribute-values '{":pending": {"S": "PENDING"}, ":cutoff": {"S": "2026-11-02T22:00:00"}}'
```

For expired reviews where the user still needs an answer: decide the review so the correction is kept, and return the answer to the user by other means. There is no automated retry.

---

## High HITL rate

If the `genai-accelerator-high-hitl-rate` CloudWatch alarm fires, the judge is escalating too many responses. Causes and fixes:

| Cause | Fix |
|---|---|
| `judgeConfidenceThreshold` is too high | Lower the threshold in config (3 is the recommended default) |
| Knowledge base is stale or incomplete | Re-ingest updated documents; see [document-ingestion-failures.md](document-ingestion-failures.md) |
| System prompt is ambiguous | Tighten the system prompt for the affected use case |
| Judge model is under-performing | Check `judgeModelId` — Haiku is the default, ensure it has model access |

To check which use cases are triggering most escalations, query the metrics table:

```bash
aws dynamodb scan \
  --table-name genai-accelerator-hitl-queue \
  --projection-expression "useCaseId, judgeScore" \
  | jq '[.Items[] | {uc: .useCaseId.S, score: .judgeScore.N}] | group_by(.uc) | map({useCase: .[0].uc, count: length, avgScore: (map(.score | tonumber) | add / length)})'
```

---

## Resending a missed notification

If the reviewer didn't receive the email notification:

1. Check SES sending status — the `hitlNotificationEmail` domain must be verified in SES
2. Manually invoke the notifier Lambda with the review record:

```bash
aws dynamodb get-item \
  --table-name genai-accelerator-hitl-queue \
  --key '{"reviewId": {"S": "REVIEW_ID_HERE"}}' \
  > /tmp/review.json

aws lambda invoke \
  --function-name genai-accelerator-hitl-notifier \
  --payload file:///tmp/review.json \
  /tmp/notifier-response.json
```

---

## Disabling HITL temporarily

To suspend HITL escalation without a CDK deploy (e.g. during knowledge base maintenance when judge scores will be temporarily low):

Update the AppConfig feature flags to set `enableHitlEscalation: false`. The circuit breaker Lambda picks up the change within 15 seconds. Re-enable immediately after maintenance is complete.
