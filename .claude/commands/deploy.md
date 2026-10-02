Guide a safe deployment of Accelerator changes.

## Pre-flight checklist

Before generating any deploy commands, verify:

1. **Tests pass** — run `pytest tests/unit -v` and confirm all green
2. **CDK diff** — run `cd infra && cdk diff --all --context env={env}` and review what will change
3. **Config exists** — confirm `infra/config/env.{env}.json` exists (never committed, must be present locally)
4. **No secrets in code** — remind user that env.{env}.json must NOT be committed

## Stack deploy order (mandatory — stacks have explicit dependencies)

```bash
cd infra

# 1. Foundation first — tables, buckets, roles
cdk deploy AcceleratorFoundation-{env} --context env={env}

# 2. Security — WAF, Cognito, API Gateway
cdk deploy AcceleratorSecurity-{env} --context env={env}

# 3. Knowledge — RAG pipeline, HITL queue
cdk deploy AcceleratorKnowledge-{env} --context env={env}

# 4. Orchestration — router, runtimes, registry, ingestion
cdk deploy AcceleratorOrchestration-{env} --context env={env}

# 5. Observability — dashboards, alarms, eval schedule
cdk deploy AcceleratorObservability-{env} --context env={env}
```

For a change that only touches one stack, deploy only that stack and its dependents.

## Post-deploy verification

```bash
# Confirm router Lambda is updated
aws lambda get-function-configuration \
  --function-name accelerator-runtime-router \
  --query 'LastModified'

# Smoke test — should get a 400 (no query) not a 500
aws lambda invoke \
  --function-name accelerator-runtime-router \
  --payload '{"body":"{}","requestContext":{"authorizer":{"claims":{"sub":"smoke-test"}}}}' \
  /tmp/smoke.json && cat /tmp/smoke.json
# Expect: {"statusCode":400,"body":"{\"error\":\"query is required\"}"}

# Check CloudWatch for errors in last 5 minutes
aws logs filter-log-events \
  --log-group-name /aws/lambda/accelerator-runtime-router \
  --start-time $(date -d '5 minutes ago' +%s000) \
  --filter-pattern "ERROR"
```

## Rollback

CDK doesn't have a one-command rollback. Options:
1. `git revert` the change and redeploy
2. For Lambda-only changes: deploy previous zip via `aws lambda update-function-code`
3. For AppConfig flags: toggle via AWS console immediately without deploy
