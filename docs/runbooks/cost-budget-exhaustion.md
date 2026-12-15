# Runbook: Cost Budget Exhaustion

## What this is

The platform enforces three daily token budgets via `CostEnforcer` in `utils.py`, checked on every request before any Bedrock call is made:

- **Per-user** (`perUserDailyTokenBudget`) — tokens consumed by one user across all use cases today
- **Global** (`globalDailyTokenBudget`) — tokens consumed by all users across all use cases today
- **Per-use-case** (`dailyTokenBudget` in use case config) — optional, per-use-case ceiling

When any budget is exhausted, the request is rejected with an HTTP 429 and the message *"Your user daily token budget has been reached. Try again tomorrow."*, *"Your global daily token budget has been reached. Try again tomorrow."* or *"The '{useCaseId}' daily token budget has been reached. Try again tomorrow."* Only the budget's own scope is refused: one user, one use case, or, for the global budget, everyone. A budget that can't be checked gives a `503` instead ([below](#budgets-cant-be-checked)). All budgets reset at UTC midnight. With `api-key`, or a backend calling for many people with one IAM role, everyone behind the key or role is one user ([who counts as a user](../guides/cost-budgets.md#who-counts-as-a-user)).

---

## How to tell which budget was exhausted

Set these once per terminal, from the repository root in the virtual environment. They give the commands below your deployment's Region and the names of its stacks and resources (`dev` is the environment; use yours):

```bash
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py dev --shell)"
```

The API commands also need `API` and an administrator's `TOKEN`: sign in as in [step 6 of Getting started](../getting-started.md#6-register-your-first-use-case), which sets both. Replace `my-use-case` with the use case's ID.

Check CloudWatch Logs on the runtime router:

```bash
aws logs filter-log-events \
  --log-group-name /aws/lambda/${APP}-runtime-router \
  --filter-pattern "?budget_exceeded ?use_case_budget_exceeded" \
  --start-time $(( ($(date +%s) - 3600) * 1000 ))
```

Each entry includes `used` and `budget`. A per-use-case budget logs `use_case_budget_exceeded`, with `use_case_id`. The others log `budget_exceeded`, with a `key` that tells you which budget was hit:

| Key pattern | Budget type |
|---|---|
| `global:{date}` | Global |
| `user:{userId}:{date}` | Per-user |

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

Or from the CLI. First save the deployed flags to `flags.json` in a temporary folder, `${WORK}`, so neither file it writes ends up in the repository:

```bash
WORK=$(mktemp -d)
PROFILE_NAME=circuit-breakers
APP_ID=$(aws appconfig list-applications --query "Items[?Name=='${APP}'].Id" --output text)
ENV_ID=$(aws appconfig list-environments --application-id $APP_ID --query "Items[?Name=='${ENV}'].Id" --output text)
PROFILE=$(aws appconfig list-configuration-profiles --application-id $APP_ID --query "Items[?Name=='$PROFILE_NAME'].Id" --output text)
STRATEGY=$(aws appconfig list-deployment-strategies --query "Items[?Name=='${APP}-all-at-once'].Id" --output text)
DEPLOYED=$(aws appconfig list-deployments --application-id $APP_ID --environment-id $ENV_ID \
  --query "max_by(Items[?ConfigurationName=='$PROFILE_NAME'], &DeploymentNumber).ConfigurationVersion" --output text)
aws appconfig get-hosted-configuration-version --application-id $APP_ID --configuration-profile-id $PROFILE \
  --version-number $DEPLOYED ${WORK}/flags.json
```

Edit the budgets in `${WORK}/flags.json`, then create a version from it and deploy it:

```bash
VERSION=$(aws appconfig create-hosted-configuration-version --application-id $APP_ID --configuration-profile-id $PROFILE \
  --content-type application/json --content fileb://${WORK}/flags.json ${WORK}/new-version.json --query VersionNumber --output text)
aws appconfig start-deployment --application-id $APP_ID --environment-id $ENV_ID --configuration-profile-id $PROFILE \
  --configuration-version $VERSION --deployment-strategy-id $STRATEGY
```

A version deployed this way stays in place until a CDK deploy changes the flags (for example a new model ID or budget in `env.<env>.json`), which deploys the stack's version over it. Make the change permanent in config too (below).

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

Update `env.<env>.json` and redeploy the Orchestration stack, which deploys the new budgets in the flags:

```json
"globalDailyTokenBudget": 10000000,
"perUserDailyTokenBudget": 200000
```

```bash
cd src/infra && npx cdk deploy ${STACK}Orchestration-${ENV} --context env=${ENV}
```

For a specific use case hitting its per-use-case limit, update the registry:

```bash
curl -X PUT "${API}/registry/my-use-case" \
  -H "Authorization: Bearer ${TOKEN}" \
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

## Budgets can't be checked

The `<appName>-budget-table-errors` alarm fires when the platform can't read or update the `<appName>-cost-budgets` table:

- **A budget can't be read:** the question is refused with a `503`, because the budget might be used up.
- **Tokens can't be recorded:** the answer is still returned, but the counters are too low, so budgets refuse questions later than they should.

**1. Find out which it is.** The router and `async-postprocessor` log `cost_enforcer_check_error`, `cost_enforcer_use_case_check_error` or `cost_enforcer_record_error`, with the DynamoDB error:

```bash
for FN in runtime-router async-postprocessor; do
  aws logs filter-log-events \
    --log-group-name /aws/lambda/${APP}-${FN} \
    --filter-pattern "cost_enforcer" \
    --start-time $(( ($(date +%s) - 3600) * 1000 ))
done
```

**2. Fix the cause.** Check for throttling, the Lambdas' permissions on the table and its encryption key, the network path to DynamoDB, and the AWS Health Dashboard for a DynamoDB problem in the Region.

**3. If answering matters more than the budgets until it's fixed, turn on the override.** Follow the [AppConfig steps above](#immediate-relief--emergency-budget-increase) with `PROFILE_NAME=incident-switches`. Add `"allowUncheckedBudgets": true`, and keep the other switches as they are. While it's on:

- **Budgets that can't be checked don't limit anyone.** Watch the Bedrock usage metrics.
- **Budgets that can be read still refuse questions once they're used up.**
- **It only helps if the rest of the platform works.** The router also needs DynamoDB for the use case registry, so this doesn't help if all of DynamoDB is down.

**4. Turn it off once the table works again.** Follow the same steps and remove `allowUncheckedBudgets`, as no deploy does this for you. Tokens that couldn't be recorded aren't added later.

---

## Setting appropriate budgets

| Scenario | Suggested global budget | Suggested per-user |
|---|---|---|
| Dev / learning | 500,000 | 50,000 |
| Small team pilot (< 50 users) | 5,000,000 | 100,000 |
| Production (hundreds of users) | 50,000,000+ | 200,000 |

Tokens consumed depend heavily on `maxTokens`, the model, and how many passages each prompt carries (`ragTopK`). Monitor actual usage for one week before setting production limits.
