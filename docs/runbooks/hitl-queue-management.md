# Runbook: HITL Queue Management

## What this is

When LLM-as-Judge scores a response below `judgeConfidenceThreshold`, the response is held and a human review is requested via the `<appName>-hitl-workflow` Step Functions state machine. The workflow uses a `WAIT_FOR_TASK_TOKEN` pattern — it pauses (up to `hitlTimeoutHours`, 24 hours by default) waiting for a reviewer to approve or reject via the HITL Review API.

The user whose query triggered escalation does **not** receive the answer the judge scored below the confidence threshold. They receive a message indicating their query is under review.

Reviewers interact via the HITL Review API (authenticated with Cognito or the platform's configured auth mode). Email notifications are sent to `hitlNotificationEmail` in config.

---

## Viewing the pending review queue

Set these once per terminal, from the repository root in the virtual environment. They give the commands below your deployment's Region and the names of its stacks and resources (`dev` is the environment; use yours):

```bash
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py dev --shell)"
```

The API commands also need `API` and the `TOKEN` of a reviewer or administrator: sign in as in [step 6 of Getting started](../getting-started.md#6-register-your-first-use-case), which sets both. Replace `my-use-case` with the use case's ID.

```bash
aws dynamodb scan \
  --table-name ${APP}-hitl-queue \
  --filter-expression "#s = :pending" \
  --expression-attribute-names '{"#s": "status"}' \
  --expression-attribute-values '{":pending": {"S": "PENDING"}}' \
  --projection-expression "reviewId, useCaseId, query, judgeScore, createdAt"
```

Or via the API:

```bash
curl "${API}/hitl" \
  -H "Authorization: Bearer ${TOKEN}"
```

---

## Actioning a review

In the commands below, set `REVIEW_ID` to the review's `reviewId` from the list first.

**Approve** — send the user a verified answer. Leave out `correctedAnswer` to approve the draft as it is, or give the full corrected answer if the draft was wrong; whichever is approved is saved on the review as `correctedAnswer`.

To also add the answer to the knowledge base, so it can help answer other users, include `knowledgeQuestion`: the question as anyone might ask it, without personal details. Check the answer for names and other personal details first. Leave `knowledgeQuestion` out for an answer that's only for this user. If personal details are found, you get a `400` that names their types, and nothing is decided ([what's checked](../api-reference.md#adding-an-answer-to-the-knowledge-base)):

```bash
curl -X PUT "${API}/hitl/${REVIEW_ID}" \
  -H "Authorization: Bearer ${TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{
    "action": "approve",
    "correctedAnswer": "The correct answer is...",
    "knowledgeQuestion": "The question, in general terms",
    "reviewerNotes": "optional"
  }'
```

**Reject** — the query shouldn't be answered. Nothing is indexed:

```bash
curl -X PUT "${API}/hitl/${REVIEW_ID}" \
  -H "Authorization: Bearer ${TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{"action": "reject", "reviewerNotes": "optional"}'
```

Both actions send the Step Functions task token, which resumes the workflow and emails the original user if they're subscribed. The decision also shows in the user's conversation: the answer that waited for review becomes the approved answer, or says it couldn't be confirmed, with your notes, so write notes the user can read. If the conversation can't be updated (it expired or was erased), the decision still stands; `<appName>-hitl-review-api` logs `review_not_shown_in_conversation` only for an error.

### When to add an answer to the knowledge base

A reviewed answer is searched along with the documents, and doesn't take priority over them ([how it's used](../api-reference.md#how-an-added-answer-is-used)).

| The answer | What to do |
|---|---|
| Is a pipeline's | Approve it without adding it: none of the pipeline's steps search the index it would go into |
| Is about a lasting change, or something an official document should say | Approve it without adding it, and update the document |
| Is already in the documents, but wasn't found or was used wrongly | Approve it without adding it. Find out why, such as a document that wasn't indexed ([Document Ingestion Failures](document-ingestion-failures.md)) |
| Is correct, useful to other people and contains nothing personal, and the documents don't cover it | Add it |
| Is only for the person who asked, such as how much leave they have left | Approve it without adding it |

**Reviewed answers don't go out of date on their own.** When a policy changes, or the documents start to cover a topic, an administrator should remove the reviewed answers they replace: use **Remove** on the use case's Documents page, or `DELETE /registry/{useCaseId}/corrections/{reviewId}`. Then clear any cached answers that used them ([Semantic Cache Invalidation](semantic-cache-invalidation.md)), or wait for them to expire. If reviewers keep adding answers on one topic, update the documents.

---

## What happens at the 24-hour timeout

The review step waits up to `hitlTimeoutHours` (default 24). If no decision is submitted in that time:

- The workflow ends in its `HitlReviewTimeout` state (error `ReviewTimeout`), and the `<appName>-hitl-workflow-failed` alarm emails
- The review stays `PENDING` in `<appName>-hitl-queue`, and can still be decided. The admin console marks it **Window passed** in the queue, and says so above the decision
- The original user is **not emailed**; their conversation shows the answer as still in review

A decision made after the window still counts: the review is marked `APPROVED` or `REJECTED`, an approved answer can still be added to the knowledge base, and the user's conversation shows the decision. The API's response says `"userNotified": false`, and `<appName>-hitl-review-api` logs `hitl_review_window_expired`.

A decision made in the first seconds after an escalation, before the workflow has saved its task token, gets `409` ("isn't ready for a decision yet") and the review stays `PENDING`; try again.

Find reviews older than the window that are still pending. `HOURS` is your `hitlTimeoutHours`:

```bash
HOURS=24
CUTOFF=$(python3 -c "import datetime as d; print((d.datetime.now(d.timezone.utc) - d.timedelta(hours=${HOURS})).isoformat())")
aws dynamodb scan \
  --table-name ${APP}-hitl-queue \
  --filter-expression "#s = :pending AND createdAt < :cutoff" \
  --expression-attribute-names '{"#s": "status"}' \
  --expression-attribute-values "{\":pending\": {\"S\": \"PENDING\"}, \":cutoff\": {\"S\": \"${CUTOFF}\"}}" \
  --projection-expression "reviewId, useCaseId, createdAt"
```

For expired reviews where the user still needs an answer: decide the review so the correction is kept, and return the answer to the user by other means. There is no automated retry.

---

## A decision couldn't be put back

When a decision fails, the review goes back to `PENDING` so it can be decided again. If that fails too, the reviewer gets `500` saying no one can decide it now, `<appName>-hitl-review-api` logs `hitl_review_not_released`, and `HITLReleaseFailed` counts it. Nothing was sent to the review's workflow or added to the knowledge base, but the review shows as `APPROVED` or `REJECTED` and has left the queue. Put it back, with the review's ID from the log entry:

```bash
REVIEW_ID=the-review-id
aws dynamodb update-item --table-name ${APP}-hitl-queue \
  --key "{\"reviewId\": {\"S\": \"${REVIEW_ID}\"}}" \
  --update-expression "SET #s = :pending REMOVE reviewedBy, reviewedAt, reviewerNotes, correctedAnswer, knowledgeQuestion" \
  --condition-expression "#s IN (:approved, :rejected)" \
  --expression-attribute-names '{"#s": "status"}' \
  --expression-attribute-values '{":pending": {"S": "PENDING"}, ":approved": {"S": "APPROVED"}, ":rejected": {"S": "REJECTED"}}'
```

**Expect:** no output. The review is back in the queue and can be decided as usual, while its workflow is still waiting or after the window.

---

## A review workflow failed

The `<appName>-hitl-workflow-failed` alarm emails when a review's workflow ends without a decision. List the latest failed runs with their error:

```bash
SM_ARN=$(aws stepfunctions list-state-machines \
  --query "stateMachines[?name=='${APP}-hitl-workflow'].stateMachineArn" --output text)
for ARN in $(aws stepfunctions list-executions --state-machine-arn "$SM_ARN" --status-filter FAILED \
  --max-results 10 --query 'executions[].executionArn' --output text); do
  aws stepfunctions describe-execution --execution-arn "$ARN" --query '[stopDate,error,cause]' --output text
done
```

| Error | What happened | What to do |
|---|---|---|
| Another error, from `NotifyUserApproved` or `NotifyUserRejected` | The review was decided, but the user couldn't be emailed | Find the error in `/aws/lambda/<appName>-hitl-notifier`. The decision stands and shows in the user's conversation |
| Another error, from `WriteHitlRecord` | The review couldn't be saved, so nobody can review it | Find the error in `/aws/lambda/<appName>-quality-exception`. The user's conversation shows the answer as in review |
| `CorrectionNotSaved` | The review was approved and its user told, but the `SaveCorrection` step couldn't write the answer the reviewer added to the knowledge base, after retries | Find the error in the execution's `SaveCorrection` step. The answer wasn't added. Once the cause is fixed, write the file the step would have written, from the execution's input to `SaveCorrection` (`reviewDecision.correction`), to `corrections/{reviewId}.json` in the feedback bucket ([the flow](feedback-loop-failures.md)) |
| `ReviewFailed` | The review was saved, but the expert couldn't be notified, or its task token couldn't be saved | Find the error in `/aws/lambda/<appName>-hitl-notifier`. The review is still in the queue and can be decided, as after a timeout: the user isn't emailed. [Resend the notification](#resending-a-missed-notification) only once the cause is fixed |
| `ReviewTimeout` | No reviewer decided within `hitlTimeoutHours` | See [What happens at the 24-hour timeout](#what-happens-at-the-24-hour-timeout) |

---

## High HITL rate

If the `<appName>-high-hitl-rate` CloudWatch alarm fires, the judge is escalating too many responses. Causes and fixes:

| Cause | Fix |
|---|---|
| Judge model is under-performing | Check `judgeModelId` — Haiku is the default, ensure it has model access |
| `judgeConfidenceThreshold` is too high | Lower the threshold in config (3 is the recommended default) |
| Knowledge base is stale or incomplete | Re-ingest updated documents; see [document-ingestion-failures.md](document-ingestion-failures.md) |
| System prompt is ambiguous | Tighten the system prompt for the affected use case |

To check which use cases are triggering most escalations, count their reviews:

```bash
aws dynamodb scan \
  --table-name ${APP}-hitl-queue \
  --projection-expression "useCaseId, judgeScore" \
  | jq '[.Items[] | {uc: .useCaseId.S, score: .judgeScore.N}] | group_by(.uc) | map({useCase: .[0].uc, count: length, avgScore: (map(.score | tonumber) | add / length)})'
```

---

## Resending a missed notification

Expert notifications are SNS email to the `<appName>-hitl-expert` topic; there's no SES to set up. If the reviewer didn't get one, first check their subscription is confirmed:

```bash
export AWS_PAGER=""
EXPERT_TOPIC=$(aws cloudformation describe-stacks --stack-name ${STACK}Orchestration-${ENV} \
  --query "Stacks[0].Outputs[?OutputKey=='ExpertTopicArn'].OutputValue" --output text)
aws sns list-subscriptions-by-topic --topic-arn ${EXPERT_TOPIC} \
  --query 'Subscriptions[].[Endpoint,SubscriptionArn]' --output text
```

**Expect:** the reviewer's address with a subscription ARN. `PendingConfirmation` means they never clicked the link in AWS's confirmation email; ask them to, or subscribe them again with `aws sns subscribe --topic-arn ${EXPERT_TOPIC} --protocol email --notification-endpoint ADDRESS`. A new subscription only gets later notifications.

To send the notification for a review again, invoke the notifier as the workflow does, with the review's own record. The record holds the workflow's task token, so the review can still be decided as usual. This only works while the review is `PENDING` and its workflow is still waiting:

```bash
REVIEW_ID=the-review-id
aws dynamodb get-item --table-name ${APP}-hitl-queue \
  --key "{\"reviewId\": {\"S\": \"${REVIEW_ID}\"}}" --output json > /tmp/review.json
python3 -c 'import json; i=json.load(open("/tmp/review.json"))["Item"]; v=lambda k: str(list(i[k].values())[0]) if k in i else ""; print(json.dumps({"action": "notify_expert", **{k: v(k) for k in ("reviewId", "taskToken", "useCaseId", "query", "draftAnswer", "judgeScore", "judgeReasoning")}}))' > /tmp/notify.json
aws lambda invoke --function-name ${APP}-hitl-notifier \
  --cli-binary-format raw-in-base64-out --payload file:///tmp/notify.json /tmp/notifier-response.json
cat /tmp/notifier-response.json
```

**Expect:** `{"status": "notified", …}` and a new "Expert review needed" email. Pending reviews are also listed by `GET /hitl` and in the reviewer UI, whether or not the email arrived.

---

## Disabling HITL temporarily

Turning human review off doesn't hold answers back: answers the judge scores below a use case's confidence threshold are **delivered to users**, with their score, and aren't cached. For a use case where mistakes matter, such as one about legal or compliance matters, that means users get answers the judge couldn't verify. Turn it off for as little as you can, for as short a time as you can.

**For maintenance on one use case's documents** (judge scores will be low until it's finished), turn it off for that use case only, so every other use case keeps its review:

```bash
curl -X PUT "${API}/registry/my-use-case" \
  -H "Authorization: Bearer ${TOKEN}" -H "Content-Type: application/json" \
  -d '{"enableHitlEscalation": false}'
```

Set it back to `true` the same way when you've finished. For a use case defined in CDK, change its construct's `enableHitlEscalation` instead: the next deploy writes the construct's setting back over a change made through the API.

**In an emergency, for every use case at once** (for example a review backlog that can't be cleared), set `"enableHitlEscalation": false` in the `circuit-breakers` profile, following the steps in [emergency budget increase](cost-budget-exhaustion.md#immediate-relief--emergency-budget-increase) with this flag in place of the budgets. The circuit breaker Lambda picks up the change within 15 seconds. It's a master switch: it turns human review off in every use case, including those that set it on, and no use case can turn it back on until you do. Re-enable it as soon as you can. A deploy that changes any of the AppConfig settings in `env.<env>.json` writes all of them back to AppConfig, undoing this change ([changing settings without a deploy](../configuration.md#changing-settings-without-a-deploy-appconfig)), which here turns human review back on: check AppConfig after any deploy until you've re-enabled it.

