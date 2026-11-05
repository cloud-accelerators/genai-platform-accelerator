# Runbook: Cost Budget Exhaustion

## What this is

The platform enforces two daily token budgets via `CostEnforcer` in `utils.py`, checked on every request before any Bedrock call is made:

- **Per-user** (`perUserDailyTokenBudget`) — tokens consumed by one user across all use cases today
- **Global** (`globalDailyTokenBudget`) — tokens consumed by all users across all use cases today
- **Per-use-case** (`dailyTokenBudget` in use case config) — optional, per-use-case ceiling

When any budget is exhausted, the request is rejected with an HTTP 429 and the message: *"Your [user daily / global daily] token budget has been reached. Try again tomorrow."* All budgets reset at UTC midnight.

---

## How to tell which budget was exhausted

Check CloudWatch Logs on the runtime router:

```bash
aws logs filter-log-events \
  --log-group-name /aws/lambda/accelerator-runtime-router \
  --filter-pattern "budget_exceeded" \
  --start-time $(date -u -d '1 hour ago' +%s000)
```

The log entry includes `key`, `used`, and `budget` fields. The key format tells you which budget was hit:

| Key pattern | Budget type |
|---|---|
| `user:{userId}:{date}` | Per-user |
| `global:{date}` | Global |
| `usecase:{useCaseId}:{date}` | Per-use-case |

To check current usage directly:

```bash
# Per-user (replace USER_ID and DATE)
aws dynamodb get-item \
  --table-name accelerator-cost-budgets \
  --key "{\"budgetKey\":{\"S\":\"user:USER_ID:$(date -u +%Y-%m-%d)\"}}"

# Global
aws dynamodb get-item \
  --table-name accelerator-cost-budgets \
  --key "{\"budgetKey\":{\"S\":\"global:$(date -u +%Y-%m-%d)\"}}"
```

---

## Immediate relief — emergency budget increase

If the global budget is exhausted and legitimate users are being blocked, update the AppConfig flags to temporarily raise limits without a CDK deploy:

1. Go to **AWS AppConfig → Applications → genai-accelerator (or your `appConfigApplicationName`) → Environments → dev → Configuration profiles → circuit-breakers**
2. Edit the hosted configuration and add or update `globalDailyTokenBudget`
3. Deploy the new version — the circuit breaker Lambda picks it up within 15 seconds (its poll interval)

Alternatively, directly update the DynamoDB counter to a lower value than the budget limit, giving users headroom until midnight:

```bash
# Reduce global consumed tokens (use with caution — this is an audit record)
aws dynamodb update-item \
  --table-name accelerator-cost-budgets \
  --key "{\"budgetKey\":{\"S\":\"global:$(date -u +%Y-%m-%d)\"}}" \
  --update-expression "SET tokenCount = :new" \
  --expression-attribute-values "{\":new\":{\"N\":\"0\"}}"
```

> **Caution:** resetting the counter loses the audit record of tokens consumed. Only do this for a genuine emergency.

---

## Permanent fix — raise the budget in config

Update `env.dev.json` and redeploy the orchestration stack:

```json
"globalDailyTokenBudget": 10000000,
"perUserDailyTokenBudget": 200000
```

```bash
cd infra && cdk deploy AcceleratorOrchestration-dev --context env=dev
```

For a specific use case hitting its per-use-case limit, update the registry:

```bash
curl -X PATCH https://{api}/registry/{useCaseId} \
  -H "Authorization: Bearer {token}" \
  -H "Content-Type: application/json" \
  -d '{"dailyTokenBudget": 1000000}'
```

---

## Identifying heavy users

To find which users are consuming the most tokens today:

```bash
aws dynamodb scan \
  --table-name accelerator-cost-budgets \
  --filter-expression "begins_with(budgetKey, :prefix)" \
  --expression-attribute-values "{\":prefix\":{\"S\":\"user:\"}}" \
  --projection-expression "budgetKey, tokenCount" \
  | jq '.Items | sort_by(.tokenCount.N | tonumber) | reverse | .[0:10]'
```

---

## CloudWatch alarm

The `accelerator-budget-blocked-high` alarm fires when the rate of budget-blocked requests is elevated. Subscribe to this alarm proactively — by the time users complain, many requests have already been rejected.

To check alarm state:

```bash
aws cloudwatch describe-alarms \
  --alarm-names accelerator-budget-blocked-high \
  --query 'MetricAlarms[0].StateValue'
```

---

## Setting appropriate budgets

| Scenario | Suggested global budget | Suggested per-user |
|---|---|---|
| Dev / learning | 500,000 | 50,000 |
| Small team pilot (< 50 users) | 5,000,000 | 100,000 |
| Production (hundreds of users) | 50,000,000+ | 200,000 |

Tokens consumed depend heavily on `maxTokens`, model choice, and whether streaming is enabled. Monitor actual usage for one week before setting production limits.
