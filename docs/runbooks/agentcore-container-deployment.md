# Runbook: AgentCore Container Deployment

## What this is

The Strands runtime runs a use case in one of two places. A use case registered with `strandsAgentFunctionName` runs in that agent Lambda, through the `genai-accelerator-runtime-strands` adapter. One registered without it runs in the shared AgentCore Runtime container (`genai_accelerator_strands_agent`), whose ARN the Orchestration stack passes to the router and dispatcher as `RUNTIME_STRANDS_RUNTIME_ARN`.

`cdk deploy` builds the container image from `src/services/runtimes/strands` as part of the Orchestration stack. It tags the image with a hash of its contents and pushes it to the CDK bootstrap repository, `cdk-hnb659fds-container-assets-ACCOUNT-REGION`. A change to the agent's code or `requirements.txt` gives a new tag, so the next Orchestration deploy rolls it out. There's no separate build or push.

This runbook covers testing the image locally, rolling out a change, checking it, rolling back, and clearing old images.

---

## Prerequisites

- Docker running (`docker info` should succeed). AgentCore runs ARM64 images: native on an Apple silicon Mac; an x86 machine needs Docker's ARM64 emulation, which Docker Desktop includes.
- AWS CLI authenticated for your target account.

Run everything from the repository root.

---

## Step 1 — Test the image locally (optional)

Build the image and check it starts and its health check passes:

```bash
docker build -t strands-test ./src/services/runtimes/strands
docker run --rm -d -p 8080:8080 \
  -e BEDROCK_MODEL_ID=eu.anthropic.claude-sonnet-4-6 \
  -e MCP_SERVERS=[] \
  -e INBOUND_RAG_FN=genai-accelerator-inbound-rag \
  --name strands-test strands-test
sleep 5
curl http://localhost:8080/ping
docker stop strands-test
```

Expected response: `{"status": "healthy"}`

---

## Step 2 — Roll out a change

Deploy the Orchestration stack. CDK builds the image, pushes it if its tag is new, and updates the AgentCore Runtime to it, which creates a new Runtime version:

```bash
cd src/infra
npx cdk deploy GenaiAcceleratorOrchestration-dev --context env=dev
```

If nothing in `src/services/runtimes/strands` changed, apart from its tests and Python caches, which aren't part of the image, the tag is the same and the Runtime isn't touched.

### Sessions after an update

**Existing sessions keep the old image for a while.** AgentCore runs each session in its own microVM, and the router and dispatcher give a user the same session ID for each use case every time. A user who used the Runtime shortly before the update is sent back to their running session, on the previous image, until it has been idle for 15 minutes; a session in steady use can last up to 8 hours (the Runtime's `idleRuntimeSessionTimeout` and `maxLifetime`). New users get the new image straight away. To check an update straight after it, test as a user who hasn't used the Runtime recently, or wait 15 minutes.

---

## Step 3 — Verify the deployment

The `agentcore` system tests ask the container a question end to end:

```bash
pytest src/tests/system/smoke/test_agents.py --env dev -v -rs
```

To check by hand, send a request through the router to a `strands` use case registered **without** `strandsAgentFunctionName`; a use case with one, such as the UseCases stack's `research-assistant`, runs in its own Lambda and never reaches the container. Register one first if you have none, for example `{"useCaseId": "agentcore-check", "runtime": "strands"}`. The Strands runtime is asynchronous, so expect `202` with a `requestId`, not an answer:

```bash
aws lambda invoke \
  --function-name genai-accelerator-runtime-router \
  --cli-binary-format raw-in-base64-out \
  --payload '{
    "body": "{\"query\": \"test query\", \"useCaseId\": \"agentcore-check\"}",
    "requestContext": {"authorizer": {"claims": {"sub": "test-user"}}}
  }' \
  /tmp/router-response.json && cat /tmp/router-response.json
```

Then check the result in `genai-accelerator-async-results` (or poll `GET /query/{requestId}`). Its `status` moves from `RUNNING` to `COMPLETED`, with `answer` and `sources`. `FAILED` includes an `error`:

```bash
aws dynamodb get-item --table-name genai-accelerator-async-results \
  --key '{"requestId": {"S": "REQUEST_ID"}}' \
  --query 'Item.status.S' --output text
```

Find the AgentCore Runtime's log group and check its recent logs:

```bash
aws logs describe-log-groups --log-group-name-prefix /aws/bedrock-agentcore/runtimes/ \
  --query 'logGroups[].logGroupName' --output text
aws logs filter-log-events --log-group-name LOG_GROUP --start-time $(date -v-10M +%s000)
```

(`date -v-10M` is macOS; on Linux use `date -d '10 minutes ago' +%s000`.)

---

## Rollback

Deploy the previous version of the code. Check out the commit before the change, or revert it, and deploy the Orchestration stack as in Step 2. The image's tag is the hash of that code, so CDK points the Runtime back at it, reusing the old image if it's still in the bootstrap repository or building it again if not.

Use cases registered with `strandsAgentFunctionName` run in their own Lambda, so they aren't affected while the container is unavailable or being updated.

---

## Clearing old images

Every change to the agent's code leaves its previous image in the bootstrap repository, which ECR charges for by storage (a few pence a month per image). The bootstrap repository is shared by every CDK app in the account and Region. To delete images that no deployed stack uses any more, keeping recent ones in case of a rollback:

```bash
cd src/infra
npx cdk gc aws://ACCOUNT_ID/REGION --unstable=gc --type=ecr --rollback-buffer-days=30
```

It lists what it will delete and asks before deleting. `--rollback-buffer-days` keeps an unused image for that many days after it's first found unused, so a recent rollback still finds it.

---

## Image scanning

The bootstrap repository doesn't scan images when they're pushed. To scan every image pushed in the account, turn on scanning in the ECR registry settings (Amazon ECR, then Private registry, then Scanning): basic scanning on push is free. It's an account-wide setting, so it belongs with the rest of your Landing Zone configuration.

---

## The old image repository

Deployments created before CDK built the image have an ECR repository, `genai-accelerator-strands-runtime`, that held the image pushed by hand. The Foundation stack no longer manages it, but CloudFormation kept it, with its images, when the stack stopped creating it. Nothing uses it, so delete it:

```bash
aws ecr delete-repository --region REGION --repository-name genai-accelerator-strands-runtime --force
```

The teardown script deletes it too, when it removes a deployment.

---

## MCP server secrets

If `MCP_SERVERS` in config includes servers with `${ENV_VAR}` header references, add the corresponding secret environment variables to the AgentCore Runtime in `src/infra/lib/stacks/orchestration.ts` before deploying:

```typescript
environmentVariables: {
  ...sharedEnv,
  INBOUND_RAG_FN: "genai-accelerator-inbound-rag",
  MCP_SERVERS: JSON.stringify(props.config.mcpServers ?? []),
  MY_MCP_API_KEY: "arn:aws:secretsmanager:...",  // or direct value for non-secrets
},
```

For actual secrets, use AWS Secrets Manager and inject via the AgentCore Runtime's secrets configuration rather than plain environment variables.
