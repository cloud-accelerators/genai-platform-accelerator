---
name: deploy
description: Guide a safe CDK deployment of Accelerator changes — verification gate, cdk diff, stack order, system tests and rollback. Use when deploying to dev or prod.
---

Guide a safe deployment of Accelerator changes.

Deploys are manual and run from the maintainer's machine (see "Deploying" in `docs/guides/maintaining.md`). `cdk deploy` and `npm run deploy` are denied in `.claude/settings.json`, so give the user the commands to run rather than running them.

## Pre-flight checklist

Before generating any deploy commands, verify:

1. **Verification gate passes** — the full list is in `CONTRIBUTING.md`. At minimum: `cd src/services && pytest . -q --tb=short` and `cd src/infra && npx tsc --noEmit && npm test`
2. **CDK diff** — `(cd src/infra && npx cdk diff --all --context env=${ENV})` and review what will change
3. **Account settings** — first deploy into an account or Region only: `aws apigateway get-account --region ${REGION} --query cloudwatchRoleArn` must not be `null` (see Getting Started step 4 in `README.md`), or Orchestration fails creating the API stage
4. **Config exists** — confirm `src/infra/config/env.${ENV}.json` exists (never committed, must be present locally), and check its `deploymentType`: `dev` for a dev account, `prod` for production and for a test environment that mirrors it. Missing counts as `prod`; the environment's name doesn't matter
5. **No secrets in code** — remind the user that `env.${ENV}.json` must NOT be committed
6. **Models still Active** — if model IDs changed or it's been a while, check the Model lifecycle section of `docs/runbooks/bedrock-model-access.md`
7. **Prod only** — deploy from a release tag (`git switch --detach vX.Y.Z`), never from a branch
8. **Docker running** — `docker info` must succeed: CDK bundles several Lambdas in Docker and builds the Strands container image (ARM64) during the Orchestration deploy

## Stack deploy order (mandatory — stacks have explicit dependencies)

Set these once per terminal, from the repository root in the virtual environment. They give the commands below your deployment's Region and the names of its stacks and resources (`dev` is the environment; use yours):

```bash
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py dev --shell)"
```

Give each command as its own block, with no `#` comments inside (they don't paste into an interactive zsh). In order:

1. **Foundation** — tables, buckets, queues, vector store
   ```bash
   (cd src/infra && npx cdk deploy ${STACK}Foundation-${ENV} --context env=${ENV} --require-approval never)
   ```
2. **ExampleTools** (dev and test only, never in prod) — example Gateway and mock MCP server. Before Orchestration, put its `ExampleGatewayId` output in `agentcoreGatewayId` and its `ExampleMcpServerConfig` output in `mcpServers` in `env.${ENV}.json`
   ```bash
   (cd src/infra && npx cdk deploy ${STACK}ExampleTools-${ENV} --context env=${ENV} --require-approval never)
   ```
3. **Security** — WAF, Cognito, Guardrails, AgentCore Identity
   ```bash
   (cd src/infra && npx cdk deploy ${STACK}Security-${ENV} --context env=${ENV} --require-approval never)
   ```
4. **ExampleFrontends** (dev and test only, never in prod; cognito auth mode) — the example frontends' Cognito app client, for `src/scripts/frontend_config.py`
   ```bash
   (cd src/infra && npx cdk deploy ${STACK}ExampleFrontends-${ENV} --context env=${ENV} --require-approval never)
   ```
5. **Knowledge** — RAG pipeline, LLM-as-Judge, quality exceptions, feedback loop
   ```bash
   (cd src/infra && npx cdk deploy ${STACK}Knowledge-${ENV} --context env=${ENV} --require-approval never)
   ```
6. **Orchestration** — API, router, runtimes, registry, ingestion, Step Functions; builds and pushes the Strands container image (Docker must be running)
   ```bash
   (cd src/infra && npx cdk deploy ${STACK}Orchestration-${ENV} --context env=${ENV} --require-approval never)
   ```
7. **Observability** — dashboards, alarms, eval schedule
   ```bash
   (cd src/infra && npx cdk deploy ${STACK}Observability-${ENV} --context env=${ENV} --require-approval never)
   ```
8. **UseCases** (dev and test only, never in prod) — example use cases, one per runtime
   ```bash
   (cd src/infra && npx cdk deploy ${STACK}UseCases-${ENV} --context env=${ENV} --require-approval never)
   ```

The five platform stacks can also go in one command, as in the README's Getting started:

```bash
(cd src/infra && npx cdk deploy ${STACK}Foundation-${ENV} ${STACK}Security-${ENV} ${STACK}Knowledge-${ENV} ${STACK}Orchestration-${ENV} ${STACK}Observability-${ENV} --context env=${ENV} --require-approval never)
```

Never use `cdk deploy --all` for prod: it deploys every stack the app defines, ExampleTools, ExampleFrontends and UseCases included.

For a change that only touches one stack, deploy only that stack and its dependents. A first deploy into an account also needs the one-off steps in "Getting started" in `README.md` (bootstrap, model access).

## Post-deploy verification

The checks below only prove the Lambdas run. After a first deploy, or changes to the API, runtimes, shared utilities or permissions, also run the system tests (`pytest src/tests/system --env <env> -v -rs`, see `docs/guides/testing.md`; they refuse to run without `--allow-prod` unless `deploymentType` is `dev`, so ask the user before adding it), which go through sign-in, WAF, every runtime, ingestion, guardrails and human review.

Confirm the router Lambda is updated:

```bash
aws lambda get-function-configuration --function-name ${APP}-runtime-router --query LastModified
```

Quick check through the API, signed in as the test user (README step 6 sets `API` and `TOKEN`); never invoke the router directly with a made-up `requestContext`, which skips sign-in and WAF. Expect a `400` with `query is required`, not a `500`:

```bash
curl -s -X POST "${API}/query?useCaseId=policy-assistant" -H "Authorization: Bearer ${TOKEN}" -H "Content-Type: application/json" -d '{}'
```

Errors in the router's log in the last 5 minutes (macOS `date`; on Linux use `date -d '5 minutes ago' +%s000`):

```bash
aws logs filter-log-events --log-group-name /aws/lambda/${APP}-runtime-router --start-time $(date -v-5M +%s000) --filter-pattern ERROR
```

## If a deploy fails

Follow `docs/runbooks/cdk-deploy-failures.md`: the first `FAILED` stack event is the cause (the rest are cancellations), check the stack state, and look for kept fixed-name resources before retrying. It also lists the errors already seen on first deploys.

## Rollback

CDK doesn't have a one-command rollback. Options:
1. Prod: redeploy the previous release tag (`git switch --detach vPREVIOUS` then the deploy commands above)
2. Dev: revert the change on a branch and redeploy
3. For Lambda-only changes, as a stopgap: deploy the previous zip via `aws lambda update-function-code`. The stack no longer matches, and the next deploy puts its own code back
4. For AppConfig flags: change them in the `<appName>` AppConfig application in the console, with no deploy
