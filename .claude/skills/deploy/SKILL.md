---
name: deploy
description: Guide a safe CDK deployment of Accelerator changes — verification gate, cdk diff, stack order, smoke tests and rollback. Use when deploying to dev or prod.
---

Guide a safe deployment of Accelerator changes.

Deploys are manual and run from the maintainer's machine (see "Deploying" in `CONTRIBUTING.md`). `cdk deploy` is denied in `.claude/settings.json`, so give the user the commands to run rather than running them.

## Pre-flight checklist

Before generating any deploy commands, verify:

1. **Verification gate passes** — the full list is in `CONTRIBUTING.md`. At minimum: `cd src/services && pytest . -q --tb=short` and `cd src/infra && npx tsc --noEmit && npm test`
2. **CDK diff** — `cd src/infra && npx cdk diff --all --context env={env}` and review what will change
3. **Account settings** — first deploy into an account or Region only: `aws apigateway get-account --region {region} --query cloudwatchRoleArn` must not be `null` (see Getting Started step 4 in `README.md`), or Orchestration fails creating the API stage
4. **Config exists** — confirm `src/infra/config/env.{env}.json` exists (never committed, must be present locally)
5. **No secrets in code** — remind the user that `env.{env}.json` must NOT be committed
6. **Models still Active** — if model IDs changed or it's been a while, check the Model lifecycle section of `docs/runbooks/bedrock-model-access.md`
7. **Prod only** — deploy from a release tag (`git switch --detach vX.Y.Z`), never from a branch

## Stack deploy order (mandatory — stacks have explicit dependencies)

```bash
cd src/infra

# 1. Foundation first — tables, buckets, queues, vector store
npx cdk deploy GenaiAcceleratorFoundation-{env} --context env={env}

# 1b. Strands container — Orchestration's AgentCore Runtime pulls it from the ECR
#     repository Foundation creates. Needed on a first deploy, and after any change
#     to src/services/runtimes/strands (then follow Step 3 of the runbook too).
#     Steps: docs/runbooks/agentcore-container-deployment.md
cd ../..
ECR_URI={account}.dkr.ecr.{region}.amazonaws.com/genai-accelerator-strands-runtime
aws ecr get-login-password --region {region} | docker login --username AWS --password-stdin $ECR_URI
docker build -t ${ECR_URI}:latest ./src/services/runtimes/strands
docker push ${ECR_URI}:latest
cd src/infra

# 2. Security — WAF, Cognito, Guardrails, AgentCore Identity
npx cdk deploy GenaiAcceleratorSecurity-{env} --context env={env}

# 3. Knowledge — RAG pipeline, LLM-as-Judge, HITL queue, feedback loop
npx cdk deploy GenaiAcceleratorKnowledge-{env} --context env={env}

# 4. Orchestration — API, router, runtimes, registry, ingestion, Step Functions
npx cdk deploy GenaiAcceleratorOrchestration-{env} --context env={env}

# 5. Observability — dashboards, alarms, eval schedule
npx cdk deploy GenaiAcceleratorObservability-{env} --context env={env}

# 6. Optional, never in prod — example use cases, one per runtime
npx cdk deploy GenaiAcceleratorUseCases-{env} --context env={env}
```

For a change that only touches one stack, deploy only that stack and its dependents. A first deploy into an account also needs the one-off steps in "Getting started" in `README.md` (bootstrap, model access).

## Post-deploy verification

The checks below only prove the Lambdas run. After a first deploy, or changes to the API, runtimes, shared utilities or permissions, also run `docs/guides/smoke-test.md`, which goes through sign-in, WAF, a real query and human review.

```bash
# Confirm router Lambda is updated
aws lambda get-function-configuration \
  --function-name genai-accelerator-runtime-router \
  --query 'LastModified'

# Smoke test — should get a 400 (no query) not a 500
aws lambda invoke \
  --function-name genai-accelerator-runtime-router \
  --payload '{"body":"{}","requestContext":{"authorizer":{"claims":{"sub":"smoke-test"}}}}' \
  --cli-binary-format raw-in-base64-out \
  smoke.json && cat smoke.json && rm smoke.json
# Expect a statusCode of 400 and "query is required" in the body

# Check CloudWatch for errors in the last 5 minutes (macOS date syntax; on Linux use: date -d '5 minutes ago' +%s000)
aws logs filter-log-events \
  --log-group-name /aws/lambda/genai-accelerator-runtime-router \
  --start-time $(date -v-5M +%s000) \
  --filter-pattern "ERROR"
```

## If a deploy fails

Follow `docs/runbooks/cdk-deploy-failures.md`: the first `FAILED` stack event is the cause (the rest are cancellations), check the stack state, and look for kept fixed-name resources before retrying. It also lists the errors already seen on first deploys.

## Rollback

CDK doesn't have a one-command rollback. Options:
1. Prod: redeploy the previous release tag (`git switch --detach vPREVIOUS` then the deploy commands above)
2. Dev: revert the change on a branch and redeploy
3. For Lambda-only changes: deploy the previous zip via `aws lambda update-function-code`
4. For AppConfig flags: toggle via the AWS console immediately without deploy
