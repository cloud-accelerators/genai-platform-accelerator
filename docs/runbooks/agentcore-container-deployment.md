# Runbook: AgentCore Container Deployment

## What this is

The Strands runtime runs in two modes: a Lambda fallback (`accelerator-runtime-strands`) and the preferred AgentCore Runtime container (`accelerator-strands-agent`). The router uses the AgentCore Runtime when `RUNTIME_STRANDS_RUNTIME_ID` is set and the container image exists in ECR.

This runbook covers building, pushing, and verifying a new container image — required whenever `agentcore_handler.py`, `requirements.txt`, or any dependency changes.

---

## Prerequisites

- Docker Desktop running (`docker info` should succeed)
- AWS CLI authenticated for your target account
- ECR repository `accelerator-strands-runtime` exists (created by the foundation CDK stack)

---

## Step 1 — Build the image

```bash
cd /path/to/aws-genai-accelerator

docker build \
  -t accelerator-strands-runtime:latest \
  ./services/runtimes/strands
```

Verify the image starts and the health check passes:

```bash
docker run --rm -d \
  -p 8080:8080 \
  -e BEDROCK_MODEL_ID=eu.anthropic.claude-sonnet-4-6 \
  -e MCP_SERVERS=[] \
  -e INBOUND_RAG_FN=accelerator-inbound-rag \
  --name strands-test \
  accelerator-strands-runtime:latest

# Wait a few seconds then check health
curl http://localhost:8080/ping

docker stop strands-test
```

Expected response: `{"status": "healthy"}`

---

## Step 2 — Authenticate to ECR and push

```bash
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
REGION=$(aws configure get region)
ECR_URI="${ACCOUNT}.dkr.ecr.${REGION}.amazonaws.com/accelerator-strands-runtime"

# Authenticate Docker to ECR
aws ecr get-login-password --region ${REGION} \
  | docker login --username AWS --password-stdin ${ECR_URI}

# Tag and push
docker tag accelerator-strands-runtime:latest ${ECR_URI}:latest
docker push ${ECR_URI}:latest

echo "Pushed: ${ECR_URI}:latest"
```

---

## Step 3 — Update the AgentCore Runtime

The AgentCore Runtime must be updated to pull the new image. This is done via the CDK stack — the Runtime construct references the ECR repository by tag, so a redeploy picks up the new image:

```bash
cd infra
cdk deploy AcceleratorOrchestration-dev --context env=dev
```

If you want to force a runtime refresh without a full stack update:

```bash
aws bedrock-agentcore update-agent-runtime \
  --agent-runtime-id {RUNTIME_ID} \
  --agent-runtime-artifact '{"containerConfiguration": {"containerUri": "ECR_URI:latest"}}'
```

The runtime ID is in the CDK stack outputs or in the `RUNTIME_STRANDS_RUNTIME_ID` environment variable of `accelerator-runtime-router`.

---

## Step 4 — Verify the deployment

Send a test request through the router to a `strands` use case:

```bash
aws lambda invoke \
  --function-name accelerator-runtime-router \
  --payload '{
    "body": "{\"query\": \"test query\", \"useCaseId\": \"research-assistant\"}",
    "requestContext": {"authorizer": {"claims": {"sub": "test-user"}}}
  }' \
  /tmp/router-response.json && cat /tmp/router-response.json
```

Check that the response contains `answer` and `sources` fields, and that no `error` field is present.

Check the AgentCore Runtime invocation logs:

```bash
aws logs filter-log-events \
  --log-group-name /aws/bedrock-agentcore/accelerator-strands-agent \
  --filter-pattern "strands_agentcore_invocation" \
  --start-time $(date -u -d '10 minutes ago' +%s000)
```

---

## Rollback

AgentCore Runtime does not support instant image rollback. To revert to the previous image:

1. Identify the previous image digest in ECR:
   ```bash
   aws ecr describe-images \
     --repository-name accelerator-strands-runtime \
     --query 'sort_by(imageDetails, &imagePushedAt) | [-2].imageDigest' \
     --output text
   ```

2. Re-tag the previous digest as `latest` and push:
   ```bash
   docker pull ${ECR_URI}@{PREVIOUS_DIGEST}
   docker tag ${ECR_URI}@{PREVIOUS_DIGEST} ${ECR_URI}:latest
   docker push ${ECR_URI}:latest
   ```

3. Redeploy or update the Runtime as in Step 3.

The Lambda fallback (`accelerator-runtime-strands`) continues to handle requests via `strandsAgentFunctionName` in the use case registry while the container is unavailable or being updated.

---

## MCP server secrets

If `MCP_SERVERS` in config includes servers with `${ENV_VAR}` header references, add the corresponding secret environment variables to the AgentCore Runtime in `infra/lib/stacks/orchestration.ts` before deploying:

```typescript
environmentVariables: {
  ...sharedEnv,
  INBOUND_RAG_FN: "accelerator-inbound-rag",
  MCP_SERVERS: JSON.stringify(props.config.mcpServers ?? []),
  MY_MCP_API_KEY: "arn:aws:secretsmanager:...",  // or direct value for non-secrets
},
```

For actual secrets, use AWS Secrets Manager and inject via the AgentCore Runtime's secrets configuration rather than plain environment variables.
