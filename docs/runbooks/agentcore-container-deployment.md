# Runbook: AgentCore Container Deployment

## What this is

The Strands runtime runs a use case in one of two places. A use case registered with `strandsAgentFunctionName` runs in that agent Lambda, through the `genai-accelerator-runtime-strands` adapter. One registered without it runs in the shared AgentCore Runtime container (`genai_accelerator_strands_agent`), whose ARN the Orchestration stack passes to the router and dispatcher as `RUNTIME_STRANDS_RUNTIME_ARN`.

This runbook covers building, pushing, and verifying the container image. You need it:

- **On a first deploy**, between the Foundation stack (which creates the ECR repository) and the Orchestration stack (whose AgentCore Runtime pulls the image). Steps 1 and 2 only; Orchestration then picks up the image when it's created
- **Whenever `agentcore_handler.py`, `requirements.txt`, or any dependency changes.** All steps

---

## Prerequisites

- Docker Desktop running (`docker info` should succeed)
- AWS CLI authenticated for your target account
- ECR repository `genai-accelerator-strands-runtime` exists (created by the Foundation stack)

Run everything from the repository root. The Region comes from your environment config:

```bash
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
REGION=$(node -p "require('./src/infra/config/env.dev.json').region")
ECR_URI="${ACCOUNT}.dkr.ecr.${REGION}.amazonaws.com/genai-accelerator-strands-runtime"
```

These are shell variables and only last for the current terminal. Set them again in a new one.

---

## Step 1 — Build the image

```bash
docker build -t ${ECR_URI}:latest ./src/services/runtimes/strands
```

AgentCore runs arm64 images. On an Apple silicon Mac that's the default; on an x86 machine add `--platform linux/arm64`.

Optionally, check the image starts and the health check passes:

```bash
docker run --rm -d \
  -p 8080:8080 \
  -e BEDROCK_MODEL_ID=eu.anthropic.claude-sonnet-4-6 \
  -e MCP_SERVERS=[] \
  -e INBOUND_RAG_FN=genai-accelerator-inbound-rag \
  --name strands-test \
  ${ECR_URI}:latest

# Wait a few seconds then check health
curl http://localhost:8080/ping

docker stop strands-test
```

Expected response: `{"status": "healthy"}`

---

## Step 2 — Authenticate to ECR and push

```bash
aws ecr get-login-password --region ${REGION} \
  | docker login --username AWS --password-stdin ${ECR_URI}

docker push ${ECR_URI}:latest
```

On a first deploy, stop here and carry on with the stack deploy order. If the image isn't in the repository, the Orchestration deploy fails early at `StrandsImageCheck` with `ImageNotFoundException`; push it and deploy again. The rest of this runbook is for updating an image that's already running.

---

## Step 3 — Update the AgentCore Runtime

The CDK stack points the Runtime at the `latest` tag, so pushing a new image doesn't change the template, and `cdk deploy` reports no changes. Update the Runtime directly instead. An update creates a new Runtime version, which pulls the image again.

`update-agent-runtime` replaces the Runtime's settings, so copy the current ones and send them back unchanged:

```bash
RUNTIME_ARN=$(aws lambda get-function-configuration \
  --function-name genai-accelerator-runtime-router \
  --query 'Environment.Variables.RUNTIME_STRANDS_RUNTIME_ARN' --output text)
RUNTIME_ID=${RUNTIME_ARN##*/}

aws bedrock-agentcore-control get-agent-runtime --agent-runtime-id ${RUNTIME_ID} \
  | jq '{agentRuntimeId, agentRuntimeArtifact, roleArn, networkConfiguration,
         protocolConfiguration, environmentVariables, description}
        | with_entries(select(.value != null))' > /tmp/strands-runtime.json

aws bedrock-agentcore-control update-agent-runtime \
  --cli-input-json file:///tmp/strands-runtime.json
```

**Existing sessions keep the old image for a while.** AgentCore runs each session in its own microVM, and the router and dispatcher give a user the same session ID for each use case every time. A user who used the Runtime shortly before the update is sent back to their running session, on the previous image, until it has been idle for 15 minutes; a session in steady use can last up to 8 hours (the Runtime's `idleRuntimeSessionTimeout` and `maxLifetime`). New users get the new image straight away. To check an update straight after it, test as a user who hasn't used the Runtime recently, or wait 15 minutes.

The Orchestration stack still owns the Runtime, so its next deploy of a real change (environment variables, role, network) applies its own settings again. Keep those changes in CDK, not in this JSON.

---

## Step 4 — Verify the deployment

Send a test request through the router to a `strands` use case registered **without** `strandsAgentFunctionName`; a use case with one, such as the UseCases stack's `research-assistant`, runs in its own Lambda and never reaches the container. Register one first if you have none, for example `{"useCaseId": "agentcore-check", "runtime": "strands"}`. The Strands runtime is asynchronous, so expect `202` with a `requestId`, not an answer:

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
  --key '{"requestId": {"S": "<requestId from the response>"}}' \
  --query 'Item.status.S' --output text
```

Find the AgentCore Runtime's log group and check its recent logs:

```bash
aws logs describe-log-groups --log-group-name-prefix /aws/bedrock-agentcore/runtimes/ \
  --query 'logGroups[].logGroupName' --output text

aws logs filter-log-events \
  --log-group-name <log group from above> \
  --start-time $(date -v-10M +%s000)   # macOS; on Linux: $(date -d '10 minutes ago' +%s000)
```

---

## Rollback

AgentCore Runtime does not support instant image rollback. To revert to the previous image:

1. Identify the previous image digest in ECR:
   ```bash
   aws ecr describe-images \
     --repository-name genai-accelerator-strands-runtime \
     --query 'sort_by(imageDetails, &imagePushedAt) | [-2].imageDigest' \
     --output text
   ```

2. Re-tag the previous digest as `latest` and push:
   ```bash
   docker pull ${ECR_URI}@{PREVIOUS_DIGEST}
   docker tag ${ECR_URI}@{PREVIOUS_DIGEST} ${ECR_URI}:latest
   docker push ${ECR_URI}:latest
   ```

3. Update the Runtime as in Step 3.

Use cases registered with `strandsAgentFunctionName` run in their own Lambda, so they aren't affected while the container is unavailable or being updated.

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
