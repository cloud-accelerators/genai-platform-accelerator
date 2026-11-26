# Runbook: Cost Budget Exhaustion

## What this is

The platform enforces three daily token budgets via `CostEnforcer` in `utils.py`, checked on every request before any Bedrock call is made:

- **Per-user** (`perUserDailyTokenBudget`) — tokens consumed by one user across all use cases today
- **Global** (`globalDailyTokenBudget`) — tokens consumed by all users across all use cases today
- **Per-use-case** (`dailyTokenBudget` in use case config) — optional, per-use-case ceiling

When any budget is exhausted, the request is rejected with an HTTP 429 and the message *"Your user daily token budget has been reached. Try again tomorrow."*, *"Your global daily token budget has been reached. Try again tomorrow."* or *"The '{useCaseId}' daily token budget has been reached. Try again tomorrow."* Only the budget's own scope is refused: one user, one use case, or, for the global budget, everyone. All budgets reset at UTC midnight. With `api-key`, or a backend calling for many people with one IAM role, everyone behind the key or role is one user ([who counts as a user](../configuration.md#cost-controls)).

---

## How to tell which budget was exhausted

Set these once per terminal, from the repository root in the virtual environment. They give the commands below your deployment's Region and the names of its stacks and resources (`dev` is the environment; use yours):

```bash
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py dev --shell)"
```

Check CloudWatch Logs on the runtime router:

```bash
aws logs filter-log-events \
  --log-group-name /aws/lambda/${APP}-runtime-router \
  --filter-pattern "budget_exceeded" \
  --start-time $(( ($(date +%s) - 3600) * 1000 ))
```

The log entry includes `key`, `used`, and `budget` fields. The key format tells you which budget was hit:

| Key pattern | Budget type |
|---|---|
| `user:{userId}:{date}` | Per-user |
| `global:{date}` | Global |
| `usecase:{useCaseId}:{date}` | Per-use-case |

To check current usage directly:

Per user, with `USER_ID` set to the caller's ID (their `sub`, or as in [who counts as one caller](../security.md#who-counts-as-one-caller)), for today:

```bash
aws dynamodb get-item --region ${REGION} \
  --table-name ${APP}-cost-budgets \
  --key "{\"budgetKey\":{\"S\":\"user:${USER_ID}:$(date -u +%Y-%m-%d)\"}}"
```

Global:

```bash
aws dynamodb get-item \
  --table-name ${APP}-cost-budgets \
  --key "{\"budgetKey\":{\"S\":\"global:$(date -u +%Y-%m-%d)\"}}"
```

---

## Immediate relief — emergency budget increase

If the global or per-user budget is exhausted and legitimate users are being blocked, raise it in AppConfig. No CDK deploy is needed: the router checks the budgets in the circuit-breaker flags, and falls back to the deploy-time values only when the flags don't have them. A deploy that changes any of the AppConfig settings in `env.<env>.json` writes all of them back to AppConfig, undoing this change ([changing settings without a deploy](../configuration.md#changing-settings-without-a-deploy-appconfig)), so if the higher budget should last, set it in `env.<env>.json` too.

1. Go to **AWS AppConfig → Applications → your `appName` → Environments → your environment, such as dev → Configuration profiles → circuit-breakers**
2. Create a new hosted configuration version with a higher `globalDailyTokenBudget` or `perUserDailyTokenBudget` (whole numbers of tokens), leaving the other flags as they are
3. Start a deployment of that version to the environment with the `<appName>-all-at-once` strategy. The circuit breaker picks it up within 15 seconds (its poll interval)

Or from the CLI. First save the deployed flags to `flags.json`:

```bash
PROFILE_NAME=circuit-breakers
APP_ID=$(aws appconfig list-applications --query "Items[?Name=='${APP}'].Id" --output text)
ENV_ID=$(aws appconfig list-environments --application-id $APP_ID --query "Items[?Name=='${ENV}'].Id" --output text)
PROFILE=$(aws appconfig list-configuration-profiles --application-id $APP_ID --query "Items[?Name=='$PROFILE_NAME'].Id" --output text)
STRATEGY=$(aws appconfig list-deployment-strategies --query "Items[?Name=='${APP}-all-at-once'].Id" --output text)
DEPLOYED=$(aws appconfig list-deployments --application-id $APP_ID --environment-id $ENV_ID \
  --query "max_by(Items[?ConfigurationName=='$PROFILE_NAME'], &DeploymentNumber).ConfigurationVersion" --output text)
aws appconfig get-hosted-configuration-version --application-id $APP_ID --configuration-profile-id $PROFILE \
  --version-number $DEPLOYED flags.json
```

Edit the budgets in `flags.json`, then create a version from it and deploy it:

```bash
VERSION=$(aws appconfig create-hosted-configuration-version --application-id $APP_ID --configuration-profile-id $PROFILE \
  --content-type application/json --content fileb://flags.json new-version.json --query VersionNumber --output text)
aws appconfig start-deployment --application-id $APP --environment-id $ENV_ID --configuration-profile-id $PROFILE \
  --configuration-version $VERSION --deployment-strategy-id $STRATEGY
```

A version deployed this way stays in place until a CDK deploy changes the flags (for example a new model ID or budget in `env.dev.json`), which deploys the stack's version over it. Make the change permanent in config too (below).

Alternatively, directly update the DynamoDB counter to a lower value than the budget limit, giving users headroom until midnight:

Reduce global consumed tokens (use with caution — this is an audit record):

```bash
aws dynamodb update-item \
  --table-name ${APP}-cost-budgets \
  --key "{\"budgetKey\":{\"S\":\"global:$(date -u +%Y-%m-%d)\"}}" \
  --update-expression "SET tokensUsed = :new" \
  --expression-attribute-values "{\":new\":{\"N\":\"0\"}}"
```

> **Caution:** resetting the counter loses the audit record of tokens consumed. Only do this for a genuine emergency.

---

## Permanent fix — raise the budget in config

Update `env.dev.json` and redeploy the Orchestration stack, which deploys the new budgets in the flags:

```json
"globalDailyTokenBudget": 10000000,
"perUserDailyTokenBudget": 200000
```

```bash
cd src/infra && npx cdk deploy ${STACK}Orchestration-${ENV} --context env=${ENV}
```

For a specific use case hitting its per-use-case limit, update the registry:

```bash
curl -X PUT https://{API_ENDPOINT}/registry/{useCaseId} \
  -H "Authorization: Bearer {TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{"dailyTokenBudget": 1000000}'
```

---

## Identifying heavy users

To find which users are consuming the most tokens today:

```bash
aws dynamodb scan \
  --table-name ${APP}-cost-budgets \
  --filter-expression "begins_with(budgetKey, :prefix)" \
  --expression-attribute-values "{\":prefix\":{\"S\":\"user:\"}}" \
  --projection-expression "budgetKey, tokensUsed" \
  | jq '.Items | sort_by(.tokensUsed.N | tonumber) | reverse | .[0:10]'
```

---

## CloudWatch alarm

The `<appName>-budget-blocked-high` alarm fires when the rate of budget-blocked requests is elevated. Subscribe to this alarm proactively — by the time users complain, many requests have already been rejected.

To check alarm state:

```bash
aws cloudwatch describe-alarms \
  --alarm-names ${APP}-budget-blocked-high \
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
