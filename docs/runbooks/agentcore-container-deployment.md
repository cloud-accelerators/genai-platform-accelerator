# Runbook: AgentCore Container Deployment

## What this is

The Strands runtime runs a use case in one of two places. A use case registered with `strandsAgentFunctionName` runs in that agent Lambda, through the `<appName>-runtime-strands` adapter. One registered without it runs in the shared AgentCore Runtime container (`<appName>_strands_agent`), whose ARN the Orchestration stack passes to the router and dispatcher as `RUNTIME_STRANDS_RUNTIME_ARN`.

`cdk deploy` builds the container image from `src/services/runtimes/strands` as part of the Orchestration stack. It tags the image with a hash of its contents and pushes it to the CDK bootstrap repository, `cdk-hnb659fds-container-assets-ACCOUNT-REGION`. A change to any file in that folder, such as the agent's code, the `Dockerfile` or the pinned packages, gives a new tag, so the next Orchestration deploy rolls it out. There's no separate build or push. Deploying the platform as a whole, including the other stacks, is in the [deployment guide](../guides/deployment.md).

This runbook covers testing the image locally, rolling out a change, checking it, rolling back, clearing old images, and scanning the image for vulnerabilities.

---

## Prerequisites

- Docker running (`docker info` should succeed). AgentCore runs ARM64 images: native on an Apple silicon Mac; an x86 machine needs Docker's ARM64 emulation, which Docker Desktop includes.
- AWS CLI authenticated for your target account.
- The project's Python environment active (`source .venv/bin/activate`), for the system tests in Step 3. Setting it up is in the deployment guide's [Installing dependencies](../guides/deployment.md#installing-dependencies).

Run everything from the repository root.

---

## Step 1 — Test the image locally (optional)

Set these once per terminal, from the repository root in the virtual environment. They give the commands below your deployment's Region and the names of its stacks and resources (`dev` is the environment; use yours):

```bash
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py dev --shell)"
```

Build the image and check it starts and its health check passes:

```bash
docker build -t strands-test ./src/services/runtimes/strands
docker run --rm -d -p 8080:8080 \
  -e BEDROCK_MODEL_ID=eu.anthropic.claude-sonnet-4-6 \
  -e 'MCP_SERVERS=[]' \
  -e INBOUND_RAG_FN=${APP}-inbound-rag \
  -e AWS_DEFAULT_REGION=${REGION} \
  --name strands-test strands-test
sleep 5
curl http://localhost:8080/ping
docker stop strands-test
```

Expected response: `{"status": "healthy"}`. The container needs a Region to start, which AgentCore sets in production; without `AWS_DEFAULT_REGION` it exits with `NoRegionError`.

---

## Step 2 — Roll out a change

Deploy the Orchestration stack. CDK builds the image, pushes it if its tag is new, and updates the AgentCore Runtime to it, which creates a new Runtime version:

```bash
cd src/infra
npx cdk deploy ${STACK}Orchestration-${ENV} --context env=${ENV}
```

If nothing in `src/services/runtimes/strands` changed, apart from its tests and Python caches, which aren't part of the image, the tag is the same and the Runtime isn't touched.

### Sessions after an update

**Existing sessions keep the old image for a while.** AgentCore runs each session in its own microVM, and the router and dispatcher give a user the same session ID for each use case every time. A user who used the Runtime shortly before the update is sent back to their running session, on the previous image, until it has been idle for 15 minutes; a session in steady use can last up to 8 hours (the Runtime's `idleRuntimeSessionTimeout` and `maxLifetime`). New users get the new image straight away. To check an update straight after it, test as a user who hasn't used the Runtime recently, or wait 15 minutes.

---

## Step 3 — Verify the deployment

The `agentcore` system tests ask the container a question end to end:

```bash
pytest src/tests/system/runtimes/test_agents.py --env ${ENV} -v -rs
```

To check by hand, send a request through the router to a `strands` use case registered **without** `strandsAgentFunctionName`; a use case with one, such as the UseCases stack's `research-assistant`, runs in its own Lambda and never reaches the container. Register one first if you have none, for example `{"useCaseId": "agentcore-check", "runtime": "strands", "allowedGroups": ["*"], "allowedTools": []}`. The Strands runtime is asynchronous, so expect `202` with a `requestId`, not an answer:

```bash
aws lambda invoke \
  --function-name ${APP}-runtime-router \
  --cli-binary-format raw-in-base64-out \
  --payload '{
    "body": "{\"query\": \"test query\", \"useCaseId\": \"agentcore-check\"}",
    "requestContext": {"authorizer": {"claims": {"sub": "test-user"}}}
  }' \
  /tmp/router-response.json && cat /tmp/router-response.json
```

Then check the result in `<appName>-async-results` (or poll `GET /query/{requestId}`). Its `status` moves from `RUNNING` to `COMPLETED`, with `answer` and `sources`. `FAILED` includes an `error`:

```bash
aws dynamodb get-item --table-name ${APP}-async-results \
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
npx cdk gc aws://${ACCOUNT}/${REGION} --unstable=gc --type=ecr --rollback-buffer-days=30
```

It lists what it will delete and asks before deleting. It never deletes anything a deployed stack uses, so other CDK apps' images are safe.

- `--unstable=gc` is required: CDK still marks `gc` as an unstable feature and refuses to run it without this opt-in.
- `--rollback-buffer-days` keeps an unused image for that many days after it's first found unused, so a recent rollback still finds it.
- By default, `gc` also keeps anything created in the last day (`--created-buffer-days`, default 1), so an image built today isn't deleted until tomorrow.
- `--type` picks what to clear: `ecr` for images, `s3` for the Lambda packages and templates in the bootstrap bucket, or `all`.

**After removing a deployment,** nothing uses its images or packages, and no rollback is needed, so clear everything at once, including what was built today:

```bash
cd src/infra
npx cdk gc aws://${ACCOUNT}/${REGION} --unstable=gc --type=all --created-buffer-days=0
```

---

## Image scanning

The container image holds operating system packages from its base image (`python:3.12-slim`) and the agent's Python packages. The verification gate checks the Python packages against known vulnerabilities with `pip-audit`; nothing checks the image as a whole until you turn on scanning in Amazon ECR. The bootstrap repository the image is pushed to doesn't scan on its own.

ECR offers two kinds of scanning. Both are account-wide settings, so they belong with the rest of your Landing Zone configuration rather than in this project's stacks:

| | Basic scanning | Enhanced scanning |
|---|---|---|
| What it checks | Operating system packages | Operating system and programming-language packages |
| When | When an image is pushed, or when you start a scan | When pushed, then continuously as new vulnerabilities are published |
| Provided by | Amazon ECR | Amazon Inspector, which must be turned on in the account |
| Cost | Free | Charged per image scanned and rescanned; see Amazon Inspector pricing |

Basic scanning is enough to catch known vulnerabilities in the base image at each deploy. Enhanced scanning also finds new vulnerabilities in images that are already running, without a redeploy; if your organisation uses Amazon Inspector, it's usually turned on centrally.

### Turn on basic scanning on push

For every repository in the account and Region, including the bootstrap repository:

```bash
aws ecr put-registry-scanning-configuration --region ${REGION} --scan-type BASIC \
  --rules '[{"scanFrequency":"SCAN_ON_PUSH","repositoryFilters":[{"filter":"*","filterType":"WILDCARD"}]}]'
```

Or in the console: Amazon ECR, then Private registry, then Settings, then Scanning. To turn on enhanced scanning instead, turn on Amazon Inspector for ECR in the account and choose Enhanced in the same place.

### Scan the running image and read the findings

Scanning on push only covers images pushed after it's turned on. To scan the image the Runtime runs now, find its tag, then start a scan (basic scanning allows one manual scan per image a day):

```bash
REPO=cdk-hnb659fds-container-assets-${ACCOUNT}-${REGION}
RUNTIME_ID=$(aws bedrock-agentcore-control list-agent-runtimes --region ${REGION} \
  --query "agentRuntimes[?agentRuntimeName=='${APP//-/_}_strands_agent'].agentRuntimeId" --output text)
TAG=$(aws bedrock-agentcore-control get-agent-runtime --region ${REGION} --agent-runtime-id ${RUNTIME_ID} \
  --query 'agentRuntimeArtifact.containerConfiguration.containerUri' --output text | cut -d: -f2)
aws ecr start-image-scan --region ${REGION} --repository-name ${REPO} --image-id imageTag=${TAG}
aws ecr wait image-scan-complete --region ${REGION} --repository-name ${REPO} --image-id imageTag=${TAG}
aws ecr describe-image-scan-findings --region ${REGION} --repository-name ${REPO} --image-id imageTag=${TAG} \
  --query 'imageScanFindings.findingSeverityCounts'
```

Drop the `--query` line to see each finding, with its CVE, package and severity. With enhanced scanning, findings are in Amazon Inspector too.

### Fix a finding

- **In a Python package:** regenerate the pinned package list with a fixed version, as in [Updating packages and the base image](#updating-packages-and-the-base-image), and deploy the Orchestration stack.
- **In the base image:** move the `Dockerfile` to a newer base image, as in the same section, and deploy the Orchestration stack. A fixed base image is never picked up on its own: the `FROM` line pins an exact version and digest, and the image's tag is a hash of the agent's folder, so only a change to that line rebuilds it.

---

## Updating packages and the base image

The image's inputs are pinned, so it only changes when you change them:

| File | Holds | Changed by |
|---|---|---|
| `Dockerfile`, `FROM` line | The base image: an exact Python version and image digest | Hand |
| `requirements.in` | The agent's direct packages, with the version ranges it accepts | Hand |
| `requirements.txt` | Every package in the image, at exact versions | Generated from `requirements.in`; don't edit by hand |

The verification gate audits `requirements.txt` with `pip-audit`, so it checks exactly what the image installs. `requirements-dev.txt` also takes it as a constraint (`-c`), so the development environment has the image's versions, and the container's unit tests and type check run against what it deploys.

**To move to a newer base image,** look up the latest patch release of Python 3.12 and its digest:

```bash
docker run --rm python:3.12-slim python --version
docker buildx imagetools inspect python:3.12-slim
```

Put both in the `Dockerfile`'s `FROM` line, as `python:3.12.N-slim@sha256:DIGEST`, using the top-level `Digest`, which covers every platform. Then regenerate `requirements.txt`, below, since a new Python version can change which package versions install.

**To update packages,** change `requirements.in` if needed, then regenerate `requirements.txt` inside the pinned base image, keeping its header:

```bash
cd src/services/runtimes/strands
BASE=$(sed -n 's/^FROM //p' Dockerfile)
{ sed -n '1,4p' requirements.txt; docker run --rm --platform linux/arm64 -v "$PWD":/w -w /w "$BASE" sh -c 'pip install -q -r requirements.in && pip freeze'; } > requirements.new
mv requirements.new requirements.txt
git diff requirements.txt
```

`pip` installs the newest versions `requirements.in` allows. To change only one package, edit its line in `requirements.txt` instead and check the result builds. Either way, run `pip install -r requirements-dev.txt` from the repository root to bring the development environment to the new versions, run the Strands unit tests, the type check (`python src/scripts/type_check.py strands`) and the gate's `pip-audit`, test the image locally (Step 1), and deploy the Orchestration stack: the changed files give the image a new tag, so it's rebuilt and rolled out.

---

## The old image repository

Deployments created before CDK built the image have an ECR repository, `<appName>-strands-runtime`, that held the image pushed by hand. The Foundation stack no longer manages it, but CloudFormation kept it, with its images, when the stack stopped creating it. Nothing uses it, so delete it:

```bash
aws ecr delete-repository --region ${REGION} --repository-name ${APP}-strands-runtime --force
```

The teardown script deletes it too, when it removes a deployment.

---

## MCP server secrets

**Prefer an AgentCore Gateway** for tools that need credentials. The Gateway holds them, and the container signs in to it with its runtime role, so no secret goes in the container ([AgentCore Gateway](../architecture/agentcore.md#agentcore-gateway)).

For an MCP server connected directly through `mcpServers`, keep its key in AWS Secrets Manager and name the secret in the header: `{ "x-api-key": { "secret": "<name or ARN>" } }` ([MCP servers](../configuration.md#mcp-servers)). Orchestration lets the runtime role read the secrets named there, and nothing else, and the container reads them each time it connects to the server.

**After rotating a key,** the container uses the new value the next time it connects. Every conversation starts from the container as it was at the last deploy, already connected with the key it read then. So the new key is only read once the server refuses the old one, when the container next re-reads the server's tools (at most every 5 minutes) and then reconnects, about 30 seconds later. Until then the agent's calls to that server fail, so keep the old key working for a few minutes after rotating, or, to switch straight away, deploy Orchestration, which starts the container again with the new key.

**If the server's tools are missing,** search the Runtime's logs for `mcp_server_connection_failed server=<name>`: an `AccessDeniedException` means the secret isn't the one named (or is encrypted with a KMS key the role can't use), and a `401` from the server means the value is wrong.
