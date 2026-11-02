# End-to-end smoke test

A step-by-step check that a deployment works from sign-in to answer, and through human review. Run it after a first deploy, and after changes to the API, the runtimes, the shared utilities or permissions. It takes about 15 minutes and costs a few cents in Bedrock calls.

It uses a dedicated test user and two test use cases, `smoke-test` and `smoke-test-hitl`, and cleans them up at the end. Commands assume the `dev` environment and a zsh or bash shell, run from the repository root.

---

## Before you start

- All stacks are deployed (Foundation, Security, Knowledge, Orchestration, Observability).
- The Lambdas can reach AWS: a NAT or the equivalent egress is running.
- The Claude models are enabled in the account ([Bedrock Model Access](../runbooks/bedrock-model-access.md#first-time-model-access)).
- To check the email steps, the subscriptions for `alarmEmailAddress` and `hitlNotificationEmail` are confirmed (README, Getting Started step 5).
- Python dev dependencies are installed: `pip install -r requirements-dev.txt`.

Set these once per terminal. They come from the stack outputs:

```bash
ENV=dev
REGION=$(node -p "require('./src/infra/config/env.${ENV}.json').region")
out() { aws cloudformation describe-stacks --region ${REGION} --stack-name $1 \
          --query "Stacks[0].Outputs[?OutputKey=='$2'].OutputValue" --output text; }
API=$(out AcceleratorOrchestration-${ENV} ApiEndpoint); API=${API%/}
POOL=$(out AcceleratorSecurity-${ENV} UserPoolId)
CLIENT=$(out AcceleratorSecurity-${ENV} UserPoolClientId)
BUCKET=$(out AcceleratorFoundation-${ENV} KnowledgeBucketName)
SECRETS=~/.accelerator; mkdir -p ${SECRETS} && chmod 700 ${SECRETS}
```

---

## 1. Create a test user (once)

Sign-up is admin-only, so create the user directly. Use an address you control but not a real person's account.

```bash
TEST_USER=smoke-test@example.com
printf '%s' "T$(openssl rand -hex 12)!a9" > ${SECRETS}/smoke-test-password && chmod 600 ${SECRETS}/smoke-test-password
aws cognito-idp admin-create-user --region ${REGION} --user-pool-id ${POOL} \
  --username ${TEST_USER} --message-action SUPPRESS \
  --user-attributes Name=email,Value=${TEST_USER} Name=email_verified,Value=true
aws cognito-idp admin-set-user-password --region ${REGION} --user-pool-id ${POOL} \
  --username ${TEST_USER} --password "$(cat ${SECRETS}/smoke-test-password)" --permanent
```

**Expect:** `admin-get-user` shows `UserStatus: CONFIRMED`.

## 2. Get a sign-in token

The pool requires MFA with an authenticator app and SRP sign-in, which the AWS CLI can't do on its own. `src/scripts/get_test_token.py` does both. On the first run it sets up MFA and saves the secret; afterwards it uses that secret.

```bash
python src/scripts/get_test_token.py --region ${REGION} --user-pool-id ${POOL} --client-id ${CLIENT} \
  --username ${TEST_USER} --password-file ${SECRETS}/smoke-test-password \
  --totp-secret-file ${SECRETS}/smoke-test-totp > ${SECRETS}/id-token
TOKEN=$(cat ${SECRETS}/id-token)
```

**Expect:** a token of about 1,100 characters. It lasts an hour; rerun the command to get a new one.

## 3. Register the test use cases

`smoke-test` is a normal `simple-rag` use case. `smoke-test-hitl` uses the same documents but sets `judgeConfidenceThreshold` to 6. Judge scores go up to 5, so every answer escalates to human review, which makes step 6 repeatable.

```bash
for body in \
  '{"useCaseId":"smoke-test","displayName":"Smoke test","runtime":"simple-rag","knowledgeIndexName":"smoke-test","systemPrompt":"Answer only from the provided documents. If the answer is not in them, say so."}' \
  '{"useCaseId":"smoke-test-hitl","displayName":"Smoke test (always escalates)","runtime":"simple-rag","knowledgeIndexName":"smoke-test","judgeConfidenceThreshold":6,"enableSemanticCache":false,"systemPrompt":"Answer only from the provided documents. If the answer is not in them, say so."}'
do
  curl -sS -w "  HTTP %{http_code}\n" -X POST "${API}/registry" \
    -H "Authorization: Bearer ${TOKEN}" -H "Content-Type: application/json" -d "${body}"
done
```

**Expect:** `HTTP 201` twice, each echoing the stored use case.

## 4. Upload a document and check ingestion

Use made-up facts, so an answer can only come from the document:

```bash
cat > /tmp/smoke-test-policy.txt <<'EOF'
Harbourline Logistics remote working policy (test document).
Staff who have completed a 90-day probation may work remotely up to three days a week.
Each remote worker receives a one-off home office allowance of 340 pounds, claimed through
the Copperfield expenses portal within 60 days of approval.
Remote staff must be on the team chat between 10:00 and 15:30 UK time, Monday to Thursday.
EOF
aws s3 cp /tmp/smoke-test-policy.txt s3://${BUCKET}/documents/smoke-test/remote-working-policy.txt --region ${REGION}
sleep 60
aws dynamodb scan --region ${REGION} --table-name accelerator-ingestion \
  --query "Items[?contains(s3Key.S,'smoke-test')].[s3Key.S,status.S,errorMessage.S]" --output text
```

**Expect:** status `COMPLETE`. On the `s3vectors` backend, `aws s3vectors list-indexes --vector-bucket-name accelerator-vectors-<account>-${REGION}` now includes `smoke-test`; the index is created with the first document.

## 5. Ask a question

```bash
curl -sS -X POST "${API}/query?useCaseId=smoke-test" \
  -H "Authorization: Bearer ${TOKEN}" -H "Content-Type: application/json" \
  -d '{"query":"How much is the home office allowance, and how do I claim it?"}' | python3 -m json.tool
```

**Expect:** `200` in about 10 seconds, with:

- `answer` giving 340 pounds, the Copperfield portal and the 60-day deadline
- `sources` listing `documents/smoke-test/remote-working-policy.txt`
- `judgeScore` of 3 or more, and no `escalated` field

Then check the side effects:

- **Audit record:** `aws dynamodb query --table-name accelerator-metrics --key-condition-expression "pk = :p" --expression-attribute-values '{":p":{"S":"REQUEST#<requestId>"}}'` returns the request with its token counts and judge score.
- **Trace:** the request appears in CloudWatch → X-Ray traces with no errors or faults.

A repeat of the same question from the same user continues the same session, so it skips the semantic cache by design (`cached: false`).

## 6. Human review

Ask `smoke-test-hitl` a question; it always escalates:

```bash
curl -sS -X POST "${API}/query?useCaseId=smoke-test-hitl" \
  -H "Authorization: Bearer ${TOKEN}" -H "Content-Type: application/json" \
  -d '{"query":"What are the core hours for remote staff?"}' | python3 -m json.tool
```

**Expect:** `200` with `"escalated": true`, and an "Expert review needed" email to `hitlNotificationEmail`.

List the pending reviews and approve the new one with a corrected answer:

```bash
curl -sS "${API}/hitl" -H "Authorization: Bearer ${TOKEN}" | python3 -m json.tool
REVIEW_ID=<reviewId from the list>
curl -sS -w "  HTTP %{http_code}\n" -X PUT "${API}/hitl/${REVIEW_ID}" \
  -H "Authorization: Bearer ${TOKEN}" -H "Content-Type: application/json" \
  -d '{"action":"approve","correctedAnswer":"Core hours are 10:00 to 15:30 UK time, Monday to Thursday.","reviewerNotes":"Smoke test"}'
```

**Expect:** `HTTP 200` with `"status": "APPROVED"`, then within a minute:

- `aws s3 ls s3://accelerator-feedback-<account>-${REGION}/corrections/` lists `${REVIEW_ID}.json`
- the `accelerator-feedback-loop` log shows `correction_indexed`
- the review's status in `accelerator-hitl-queue` is `RESOLVED`
- the `accelerator-hitl-workflow` execution for it is `SUCCEEDED`
- the `accelerator-hitl-notifier` log shows `user_notified … approved`, and anyone subscribed to the user topic gets the outcome email

To test a rejection, escalate another question and send `{"action":"reject","reviewerNotes":"Smoke test"}`. Expect `"status": "REJECTED"` and the workflow `SUCCEEDED`, with no correction file.

---

## If a step fails

| Symptom | Likely cause | Where to look |
|---|---|---|
| `403 {"message":"Forbidden"}` and nothing in `/accelerator/api-access` | WAF blocked the request | WAF sampled requests ([CDK Deploy Failures](../runbooks/cdk-deploy-failures.md#the-api-returns-403-messageforbidden)) |
| `403` that is in the access log | API resource policy or a missing route | Same runbook section |
| `401 Unauthorized` | Token expired or for another pool | Rerun step 2 |
| Ingestion `FAILED` | See `errorMessage` | `accelerator-ingestion` log; [Document Ingestion Failures](../runbooks/document-ingestion-failures.md) |
| `500 "Simple RAG runtime failed"` | Usually a Bedrock permission or model access | `accelerator-runtime-simple-rag` log; [Bedrock Model Access](../runbooks/bedrock-model-access.md) for Marketplace errors |
| `500 "An internal error occurred."` | The router failed | `accelerator-runtime-router` log, `router_unhandled_error` |
| `escalated: true` on `smoke-test` | The judge scored below the threshold or failed | `accelerator-llm-judge` log; the review's `judgeReasoning` says which |
| Review approval returns `500` | A step after claiming the review failed; the review is back to `PENDING` | `accelerator-hitl-review-api` log, `hitl_review_not_applied` |

## Clean up

```bash
for uc in smoke-test smoke-test-hitl; do
  curl -sS -w "  HTTP %{http_code}\n" -X DELETE "${API}/registry/${uc}" -H "Authorization: Bearer ${TOKEN}"
done
aws s3 rm s3://${BUCKET}/documents/smoke-test/ --recursive --region ${REGION}
aws cognito-idp admin-delete-user --region ${REGION} --user-pool-id ${POOL} --username ${TEST_USER}
rm -f ${SECRETS}/smoke-test-password ${SECRETS}/smoke-test-totp ${SECRETS}/id-token
```

Deleting a use case doesn't delete its vector index; on `s3vectors`, remove it with `aws s3vectors delete-index --vector-bucket-name accelerator-vectors-<account>-${REGION} --index-name smoke-test`. Resolved reviews stay in `accelerator-hitl-queue` as a record. Keep the test user and use cases instead if you run this often; skip step 1 next time.
