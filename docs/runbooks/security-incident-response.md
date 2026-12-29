# Runbook: Security Incident Response

## Scope

This runbook covers the most likely security events for this platform: API key or token compromise, unauthorized access detected via CloudTrail, and WAF abuse. It does not cover AWS account-level incidents — those follow your organisation's existing IR process.

---

## Before you start

Set these once per terminal, from the repository root in the virtual environment. They give the commands below your deployment's Region and the names of its stacks and resources (`dev` is the environment; use yours):

```bash
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py dev --shell)"
```

The audit log is the `${APP}-metrics` table. Each record has the caller's ID as `userId`, and the table's `byDate` index finds a day's records. `DAY` is the UTC day to look at; set it again for each earlier day you need:

```bash
DAY=$(date -u +%Y-%m-%d)
```

---

## API key compromised (authMode: api-key)

**Immediate actions — in this order:**

**1. Revoke the key.** `KEY_ID` is the compromised key's ID, the Orchestration stack's `ApiKeyId` output for the deployment's own key. Deleting it stops every caller using it at once:

```bash
KEY_ID=$(aws cloudformation describe-stacks --region ${REGION} --stack-name ${STACK}Orchestration-${ENV} --query "Stacks[0].Outputs[?OutputKey=='ApiKeyId'].OutputValue" --output text)
aws apigateway delete-api-key --region ${REGION} --api-key ${KEY_ID}
```

**2. Check what the key was used for.** Everyone holding the key is one caller, `api-key:<key ID>`, so its questions are the audit records with that `userId`:

```bash
aws dynamodb query --region ${REGION} \
  --table-name ${APP}-metrics --index-name byDate \
  --key-condition-expression "#d = :day" \
  --filter-expression "userId = :uid" \
  --expression-attribute-names '{"#d": "date"}' \
  --expression-attribute-values "{\":day\": {\"S\": \"${DAY}\"}, \":uid\": {\"S\": \"api-key:${KEY_ID}\"}}" \
  | jq '.Items[] | {time: .timestamp.S, useCase: .useCaseId.S, query: .query.S}'
```

**3. Issue a new key to the legitimate holder,** and add it to the deployment's usage plan. Add the new key's ID to `principalGroups` as `api-key:<new key ID>`, in place of the old one, and deploy Orchestration, so it gets the same groups:

```bash
USAGE_PLAN_ID=$(aws apigateway get-usage-plans --region ${REGION} --query "items[?name=='${APP}-usage-plan'].id" --output text)
NEW_KEY_ID=$(aws apigateway create-api-key --region ${REGION} --name "${APP}-api-key-replacement" --enabled --query id --output text)
aws apigateway create-usage-plan-key --region ${REGION} \
  --usage-plan-id ${USAGE_PLAN_ID} \
  --key-id ${NEW_KEY_ID} \
  --key-type API_KEY
aws apigateway get-api-key --region ${REGION} --api-key ${NEW_KEY_ID} --include-value --query value --output text
```

The last command prints the new key's value to send to its holder.

---

## Cognito token / session compromise (authMode: cognito)

With `oidc`, users live in your identity provider: sign them out and disable them there. Step 3 works the same way, with their `sub` from the provider.

Set `USER_EMAIL` to the user's sign-in name, their email address, first:

```bash
USER_POOL_ID=$(aws cloudformation describe-stacks --region ${REGION} --stack-name ${STACK}Security-${ENV} --query "Stacks[0].Outputs[?OutputKey=='UserPoolId'].OutputValue" --output text)
```

**1. Invalidate all sessions for the affected user.** Their refresh tokens stop working at once; ID tokens already issued last until they expire, within an hour:
```bash
aws cognito-idp admin-user-global-sign-out --region ${REGION} \
  --user-pool-id ${USER_POOL_ID} \
  --username ${USER_EMAIL}
```

**2. Disable the account temporarily:**
```bash
aws cognito-idp admin-disable-user --region ${REGION} \
  --user-pool-id ${USER_POOL_ID} \
  --username ${USER_EMAIL}
```

**3. Check the audit log for requests made as them.** Their caller ID is their `sub`:
```bash
USER_SUB=$(aws cognito-idp admin-get-user --region ${REGION} --user-pool-id ${USER_POOL_ID} --username ${USER_EMAIL} --query "UserAttributes[?Name=='sub'].Value" --output text)
aws dynamodb query --region ${REGION} \
  --table-name ${APP}-metrics --index-name byDate \
  --key-condition-expression "#d = :day" \
  --filter-expression "userId = :uid" \
  --expression-attribute-names '{"#d": "date"}' \
  --expression-attribute-values "{\":day\": {\"S\": \"${DAY}\"}, \":uid\": {\"S\": \"${USER_SUB}\"}}" \
  | jq '.Items[] | {time: .timestamp.S, useCase: .useCaseId.S, query: .query.S}'
```

**4. Re-enable the account once the user confirms their credentials are secured:**
```bash
aws cognito-idp admin-enable-user --region ${REGION} \
  --user-pool-id ${USER_POOL_ID} \
  --username ${USER_EMAIL}
```

---

## Unusual query volume / suspected abuse

**1. Find the callers using the most tokens.** The budget counters in `${APP}-cost-budgets` hold each caller's tokens for each UTC day:
```bash
aws dynamodb scan --region ${REGION} \
  --table-name ${APP}-cost-budgets \
  --filter-expression "begins_with(budgetKey, :prefix)" \
  --expression-attribute-values "{\":prefix\":{\"S\":\"user:\"}}" \
  | jq '.Items | sort_by(.tokensUsed.N | tonumber) | reverse | .[0:10]'
```

**2. Temporarily block a specific user by exhausting their budget:**
Set their token count above the per-user budget, which blocks them at once, with `USER_ID` set to their caller ID:

```bash
aws dynamodb update-item --region ${REGION} \
  --table-name ${APP}-cost-budgets \
  --key "{\"budgetKey\":{\"S\":\"user:${USER_ID}:$(date -u +%Y-%m-%d)\"}}" \
  --update-expression "SET tokensUsed = :max" \
  --expression-attribute-values "{\":max\":{\"N\":\"999999999\"}}"
```

The block lasts until midnight UTC, when a new day's counter starts.

**3. For sustained abuse, add a WAF rule to block the source IP:**

Go to **AWS WAF → Web ACLs → <appName>-waf → Rules → Add rule → IP set rule**.

---

## WAF alert — request rate spike

The WAF rate-based rule blocks IPs exceeding the configured threshold. Check what's being blocked:

```bash
WAF_ACL_ARN=$(aws wafv2 list-web-acls --region ${REGION} --scope REGIONAL --query "WebACLs[?Name=='${APP}-waf'].ARN" --output text)
aws wafv2 get-sampled-requests --region ${REGION} \
  --web-acl-arn ${WAF_ACL_ARN} \
  --rule-metric-name RateLimit \
  --scope REGIONAL \
  --time-window Start=$(( $(date +%s) - 3600 )),End=$(date +%s) \
  --max-items 100
```

If the blocked traffic is legitimate (e.g. a batch integration), temporarily raise the rate limit in WAF or allow the source IP.

---

## Suspected prompt injection

**Signs:** responses contain instructions that appear to come from injected content rather than the knowledge base; the `<appName>-guardrail-interventions-high` alarm fires. It counts every guardrail policy, not only prompt attacks.

**1. Find requests the guardrail blocked.** The **Guardrail Interventions by Caller** table on the `<appName>-platform-health` dashboard shows who they came from; each log entry's `user_id` is the same ID. The entries don't say which policy blocked them, so look up each `request_id` in the audit log. The router logs blocks for `simple-rag`. For `strands`, `pipeline` and `managed-agent`, run the command again with `${APP}-async-postprocessor` in place of `${APP}-runtime-router`. An attack the guardrail missed isn't in these logs:
```bash
aws logs filter-log-events \
  --log-group-name /aws/lambda/${APP}-runtime-router \
  --filter-pattern "guardrail_intervened" \
  --start-time $(( ($(date +%s) - 86400) * 1000 ))
```

**2. Review affected queries in the audit log** — look for queries containing unusual instruction patterns.

**3. If a knowledge base document has been poisoned** (injected content in an uploaded document):
- Remove the document from S3
- Delete the affected use case's index in its vector store (S3 Vectors or OpenSearch Serverless), which ingestion re-creates; for a Knowledge Base use case, start a sync after removing the document
- Re-ingest clean documents

**4. If attempts continue, don't rely on the guardrail alone.** Its prompt-attack filter is already at its highest strength, but it checks users' messages, not retrieved documents. The platform marks documents and agents' tool results as information for the model, not instructions, which makes an attack hidden in them harder but not impossible.
- **In users' messages:** disable the accounts involved ([managing users](managing-users.md))
- **In a document or a tool's result:** turn on the use case's [content check](../guides/documents-and-knowledge-indexes.md#checking-for-hidden-instructions), which leaves out text the guardrail takes for an attack. It misses some, so it doesn't replace the next step
- **In a document:** deregister the affected use case until its documents are clean (step 3), and check who uploaded them. Anyone in an administrator group can upload documents, and so can anyone with write access to the knowledge bucket

---

## After any incident

1. Document what happened, when it was detected, and what actions were taken
2. Review CloudTrail for the same period — check for IAM or config changes that coincide with the incident
3. Rotate any credentials that were or may have been exposed: API keys, and MCP server keys in Secrets Manager
4. Review the `<appName>-metrics` audit log for the affected time window to understand the full scope
