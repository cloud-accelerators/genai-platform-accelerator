# Runbook: Security Incident Response

## Scope

This runbook covers the most likely security events for this platform: API key or token compromise, unauthorized access detected via CloudTrail, and WAF abuse. It does not cover AWS account-level incidents — those follow your organisation's existing IR process.

---

## API key compromised (authMode: api-key)

**Immediate actions — in this order:**

**1. Revoke the key:**
List usage plan keys to find the key ID:

```bash
aws apigateway get-usage-plan-keys \
  --usage-plan-id {USAGE_PLAN_ID}
```

Delete the compromised key:

```bash
aws apigateway delete-api-key --api-key {KEY_ID}
```

**2. Check what the key was used for:**
Set these once per terminal, from the repository root in the virtual environment. They give the commands below your deployment's Region and the names of its stacks and resources (`dev` is the environment; use yours):

```bash
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py dev --shell)"
```

```bash
aws logs filter-log-events \
  --log-group-name /aws/lambda/${APP}-runtime-router \
  --filter-pattern "{$.apiKeyId = \"KEY_ID\"}" \
  --start-time $(( ($(date +%s) - 604800) * 1000 )) \
  | jq '.events[].message | fromjson | {time: .timestamp, query: .query, userId: .userId}'
```

**3. Issue a new key to the legitimate holder:**
```bash
aws apigateway create-api-key \
  --name "partner-key-replacement" \
  --enabled

aws apigateway create-usage-plan-key \
  --usage-plan-id {USAGE_PLAN_ID} \
  --key-id {NEW_KEY_ID} \
  --key-type API_KEY
```

---

## Cognito token / session compromise (authMode: cognito or oidc)

**1. Invalidate all sessions for the affected user:**
```bash
aws cognito-idp admin-user-global-sign-out \
  --user-pool-id {USER_POOL_ID} \
  --username {USERNAME}
```

**2. Disable the account temporarily:**
```bash
aws cognito-idp admin-disable-user \
  --user-pool-id {USER_POOL_ID} \
  --username {USERNAME}
```

**3. Check audit log for requests made under the compromised session:**
```bash
aws dynamodb query \
  --table-name ${APP}-metrics \
  --index-name userId-index \
  --key-condition-expression "userId = :uid" \
  --expression-attribute-values '{":uid": {"S": "AFFECTED_USER_ID"}}' \
  --scan-index-forward false \
  --limit 100
```

**4. Re-enable the account once the user confirms their credentials are secured:**
```bash
aws cognito-idp admin-enable-user \
  --user-pool-id {USER_POOL_ID} \
  --username {USERNAME}
```

---

## Unusual query volume / suspected abuse

**1. Check for anomalous users in the audit log:**
```bash
aws dynamodb scan \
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

**3. For sustained abuse, add a WAF rule to block the source IP:**

Go to **AWS WAF → Web ACLs → <appName>-waf → Rules → Add rule → IP set rule**.

---

## WAF alert — request rate spike

The WAF rate-based rule blocks IPs exceeding the configured threshold. Check what's being blocked:

```bash
aws wafv2 get-sampled-requests \
  --web-acl-arn {WAF_ACL_ARN} \
  --rule-metric-name RateLimit \
  --scope REGIONAL \
  --time-window Start=$(( $(date +%s) - 3600 )),End=$(date +%s) \
  --max-items 100
```

If the blocked traffic is legitimate (e.g. a batch integration), temporarily raise the rate limit in WAF or whitelist the source IP.

---

## Suspected prompt injection

**Signs:** responses contain instructions that appear to come from injected content rather than the knowledge base; guardrail `content_filtered` events spike.

**1. Check guardrail logs for prompt injection blocks:**
```bash
aws logs filter-log-events \
  --log-group-name /aws/lambda/${APP}-runtime-router \
  --filter-pattern "prompt_attack" \
  --start-time $(( ($(date +%s) - 86400) * 1000 ))
```

**2. Review affected queries in the audit log** — look for queries containing unusual instruction patterns.

**3. If a knowledge base document has been poisoned** (injected content in an uploaded document):
- Remove the document from S3
- Delete the affected use case's index in its vector store (S3 Vectors or OpenSearch Serverless), which ingestion re-creates; for a Knowledge Base use case, start a sync after removing the document
- Re-ingest clean documents

**4. Tighten guardrails** if injection attempts are ongoing — ensure `enableGrounding: true` in guardrail config, which provides some protection against instruction injection via retrieved context.

---

## After any incident

1. Document what happened, when it was detected, and what actions were taken
2. Review CloudTrail for the same period — check for IAM or config changes that coincide with the incident
3. Rotate any credentials that were or may have been exposed (Jira tokens, Slack webhooks, API keys)
4. Review the `<appName>-metrics` audit log for the affected time window to understand the full scope
