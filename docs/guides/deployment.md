# Deploying the Accelerator

How to deploy the platform for the first time, what the deploy does for you, what's left to do afterwards, how to update a deployment, and how to clean up or remove one. The README's [Getting started](../../README.md#-getting-started) is the short version.

If a stack fails or rolls back, see [CDK Deploy Failures](../runbooks/cdk-deploy-failures.md) before retrying. If you use Claude Code, the `/deploy` skill walks through a deploy with pre-flight checks.

Commands run from the repository root unless they start with `cd`. They take your deployment's names from its config through the `ENV`, `REGION`, `APP` and `STACK` variables, set as in [Set up the variables](#set-up-the-variables); in the text, `<appName>` stands for your `appName`.

---

## Before you start

### On your machine

| Need | Why | Check |
|---|---|---|
| Node.js 20.11+ | Runs the CDK app | `node --version` |
| Python 3.12+ in a virtual environment | The scripts (teardown, test sign-in) and the system tests | `python3 --version` |
| Docker, running | CDK builds some Lambda packages and the Strands agent's container image in Docker | `docker info` |
| AWS CLI with credentials for the target account | The deploy and the scripts act as you | `aws sts get-caller-identity` |

Docker builds ARM64 images for the Strands agent, which is native on an Apple silicon Mac. On an x86 machine, Docker needs ARM64 emulation, which Docker Desktop includes.

### Installing dependencies

```bash
npm ci
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
```

The repository is one npm workspace: `npm ci` at the root installs the CDK app, including the pinned CDK command-line tool, and both example UIs into a shared `node_modules` at the root. Always install from the root. `npm ci` inside `src/infra` or a frontend folder reinstalls only that folder's packages and removes the rest, so `cdk` then fails with `Cannot find module 'aws-cdk-lib'`. Run CDK as `npx cdk`, which uses the repository's pinned version rather than any you've installed globally.

### Your configuration

Copy `src/infra/config/env.example.json` to `env.dev.json` and fill it in (README, Getting started step 2). Every field is in the [configuration reference](../configuration.md). The file is in `.gitignore`; don't commit it.

### Set up the variables

Stack and resource names start with your `appName`, and stack names end with the environment, so the commands in this guide and the runbooks use shell variables for them. Set them once per terminal, from the repository root in the virtual environment (`dev` is the environment; use yours):

```bash
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py dev --shell)"
```

It reads your config and sets `ENV`, `REGION` (the config's `region`, or your AWS setup's), `APP` (your `appName`, so `${APP}-metrics` is the metrics table) and `STACK` (the start of every stack name, so `${STACK}Orchestration-${ENV}` is the Orchestration stack).

### Once per account and Region

**CDK bootstrap.** CDK keeps what it uploads, the Lambda packages, the templates and the Strands image, in a bucket and an image repository it creates once per account and Region:

```bash
cd src/infra
npx cdk bootstrap aws://${ACCOUNT}/${REGION}
```

#### API Gateway CloudWatch Logs role

The REST API writes access and execution logs, which API Gateway only allows once the account has a CloudWatch Logs role registered for the Region. It's an account-wide setting, so the stacks don't set it themselves (that's why `cdk.json` sets `@aws-cdk/aws-apigateway:disableCloudWatchRole`). Landing Zones often set it already. Check it:

```bash
aws apigateway get-account --region ${REGION} --query cloudwatchRoleArn
```

If that prints `null`, set it once. Otherwise the Orchestration deploy fails with "CloudWatch Logs role ARN must be set in account settings to enable logging":

```bash
aws iam create-role --role-name APIGatewayCloudWatchLogsRole \
  --assume-role-policy-document '{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"Service":"apigateway.amazonaws.com"},"Action":"sts:AssumeRole"}]}'
aws iam attach-role-policy --role-name APIGatewayCloudWatchLogsRole \
  --policy-arn arn:aws:iam::aws:policy/service-role/AmazonAPIGatewayPushToCloudWatchLogs
aws apigateway update-account --region ${REGION} \
  --patch-operations op=replace,path=/cloudwatchRoleArn,value=arn:aws:iam::${ACCOUNT}:role/APIGatewayCloudWatchLogsRole
```

The role is global, but the setting is per Region, so run `update-account` for each Region you deploy to.

#### Bedrock model access

Claude models need Anthropic's one-time use-case form, and an admin with AWS Marketplace permissions must make the first call. See [Bedrock Model Access](../runbooks/bedrock-model-access.md#first-time-model-access).

---

## What `cdk deploy` does for you

Each `npx cdk deploy` runs these steps itself:

1. **Reads your configuration** from `env.dev.json`, and checks it (for example, that the network settings fit together). With `serviceNetwork` `vpc`, the VPC comes from these settings; nothing is looked up in your account.
2. **Builds the stacks' templates**, one per stack, describing every resource.
3. **Packages the code.** Each Lambda's code becomes a zip; those with extra Python packages are built in Docker, so the packages match Lambda's environment. The Strands agent becomes a container image, built in Docker for ARM64 and tagged with a hash of its contents.
4. **Uploads the packages** to the CDK bootstrap bucket and image repository, skipping any that are already there.
5. **Asks CloudFormation to create or update each stack**, in dependency order, and waits for it. Resources that need code to set up, such as the example use cases' registry entries, run during this step.

Things you change through the deploy: infrastructure, Lambda and agent code, and the settings in `env.dev.json`. Things you change without a deploy: use cases (registered through the `/registry` API), their documents (uploaded to S3), and the daily budgets and feature flags in AppConfig. A deploy that changes any of those AppConfig settings in `env.dev.json` writes them all back to AppConfig, undoing changes made there ([changing settings without a deploy](../configuration.md#changing-settings-without-a-deploy-appconfig)).

You still do by hand: the "Before you start" steps, and the steps in [After the first deploy](#after-the-first-deploy).

---

## First deploy

### Stack order

The platform is five stacks, each depending on the one before it: Foundation, Security, Knowledge, Orchestration, Observability. Deploying a stack also deploys any it depends on that have changed. `npx cdk ls --context env=dev` lists the stack names for your `appName`.

Three more stacks are examples, for dev and test only:

- **ExampleTools** creates an example AgentCore Gateway and a mock MCP server, which is also one of the Gateway's targets ([the example Gateway](../configuration.md#the-example-gateway-dev-and-test), [the example MCP server](../configuration.md#the-example-mcp-server-dev-and-test)).
- **ExampleFrontends** gives the [example frontends](example-frontends.md) their own Cognito app client on the platform's user pool, with their local addresses as its callback URLs. It's only part of the app in the `cognito` auth mode.
- **UseCases** registers the example use cases ([example use cases](../examples/README.md)).

> **Production: deploy only the five platform stacks, by name.** Never deploy ExampleTools, ExampleFrontends or UseCases there, and never use `cdk deploy --all`, which deploys every stack the app defines, the examples included. ExampleTools would put a public mock MCP server and an example Gateway in your account, ExampleFrontends an app client that lets `localhost` pages sign users in, and UseCases would register demo assistants that every signed-in user can ask. Production uses your own Gateway and MCP servers through `agentcoreGatewayId` and `mcpServers`, your own UIs' app clients, and your own use cases.

| | Production | Dev and test, with the examples |
|---|---|---|
| 1 | Foundation | Foundation and ExampleTools |
| 2 | Security | Put ExampleTools' outputs in `env.<env>.json`: `ExampleGatewayId` as `agentcoreGatewayId`, `ExampleMcpServerConfig` as an `mcpServers` entry |
| 3 | Knowledge | Security, Knowledge, Orchestration, Observability |
| 4 | Orchestration | ExampleFrontends, if you run the example frontends; UseCases, last |
| 5 | Observability | |

**Why ExampleTools comes first in dev:** Orchestration and UseCases read the Gateway's ID and the MCP server's address from `env.<env>.json`, not from the ExampleTools stack, the same way production reads its own. Those values only exist once ExampleTools is deployed. Deploying the rest without them doesn't fail: agents simply have no example tools, `it-service-desk` answers without the desk's opening hours, `expenses-assistant` isn't registered, and the system tests that need them are skipped. Add the values later and deploy Orchestration and UseCases again.

### Deploy

```bash
cd src/infra
npx cdk diff --all --context env=${ENV}
npx cdk deploy ${STACK}Foundation-${ENV} ${STACK}Security-${ENV} ${STACK}Knowledge-${ENV} ${STACK}Orchestration-${ENV} ${STACK}Observability-${ENV} --context env=${ENV}
```

`cdk diff` shows what will be created; on a first deploy, that's everything. The deploy asks you to approve security-related changes, such as new IAM roles and security group rules; `--require-approval never` skips the question. A first deploy takes about 20–30 minutes, most of it in Orchestration, which also builds the Strands image.

That's the production list. In dev and test, deploy Foundation with ExampleTools first and fill in the config, as in the table above:

```bash
npx cdk deploy ${STACK}Foundation-${ENV} ${STACK}ExampleTools-${ENV} --context env=${ENV}
aws cloudformation describe-stacks --stack-name ${STACK}ExampleTools-${ENV} --query "Stacks[0].Outputs[?OutputKey=='ExampleGatewayId'].OutputValue" --output text
aws cloudformation describe-stacks --stack-name ${STACK}ExampleTools-${ENV} --query "Stacks[0].Outputs[?OutputKey=='ExampleMcpServerConfig'].OutputValue" --output text
```

Then set `agentcoreGatewayId` and `mcpServers` in `env.<env>.json`, run the deploy above, and deploy `${STACK}UseCases-${ENV}` after it.

### The Strands container image

The Orchestration stack's AgentCore Runtime runs the Strands agent from a container image, which `cdk deploy` builds from `src/services/runtimes/strands` and pushes to the CDK bootstrap repository (`cdk-hnb659fds-container-assets-ACCOUNT-REGION`). The image is tagged with a hash of its contents, so a change to the agent's code rolls out with the next Orchestration deploy. Its base image and packages are pinned, so it only changes when you change them. [AgentCore Container Deployment](../runbooks/agentcore-container-deployment.md) covers testing the image, updating its packages, rolling back, scanning it and clearing old images.

---

## After the first deploy

Work through these once the stacks are deployed:

1. Confirm the two subscription emails ([below](#notification-emails)).
2. Create a user and get a token for the API ([below](#signing-in-for-the-first-api-calls)).
3. Make yourself an administrator, and your reviewers reviewers ([below](#administrators-and-reviewers)).
4. Register a use case and upload its documents (README steps 6 and 7), or deploy the example use cases.
5. Upload a golden dataset for the nightly evaluation ([below](#the-golden-dataset)).
6. Run the system tests, which check the whole deployment end to end ([below](#check-the-deployment)).

### Notification emails

Each email subscription sends an "AWS Notification – Subscription Confirmation" email. Click **Confirm subscription** within 3 days (check spam):

- `alarmEmailAddress` is subscribed to CloudWatch alarms and other operator alerts (Observability stack; [Alarms and Metrics](alarms-and-metrics.md) lists them)
- `hitlNotificationEmail` is subscribed to human review requests (Orchestration stack)

SNS drops any message sent to a subscription before it's confirmed, without counting it as failed, so alerts raised before you click the link are lost. A teardown and redeploy creates new subscriptions, so confirm both again after each one.

Review outcomes go back to the user who asked, through the `UserTopicArn` output. Each message carries the requester's Cognito user ID as a `userId` attribute, so subscribe each user with a filter policy:

```bash
aws sns subscribe --region ${REGION} --protocol email --notification-endpoint user@example.com \
  --topic-arn USER_TOPIC_ARN \
  --attributes '{"FilterPolicy":"{\"userId\":[\"COGNITO_USER_SUB\"]}"}'
```

Without a filter policy the subscriber gets every user's outcomes, which is only useful for testing. [Managing Users](../runbooks/managing-users.md) covers adding users and subscribing them.

### Signing in for the first API calls

`{TOKEN}` in the README's examples is an ID token for a user in the Cognito user pool. Sign-up is admin-only and MFA is required, so use a test user and get a token with `src/scripts/get_test_token.py`, as in [A test user for scripts](../runbooks/managing-users.md#a-test-user-for-scripts).

### Administrators and reviewers

Until someone is in an administrator group, no one can register or change use cases, and until someone is in a reviewer group, no one can decide reviews. Add the people who run the platform to `admins` and the people who decide reviews to `reviewers` ([Roles: administrators and reviewers](../runbooks/managing-users.md#roles-administrators-and-reviewers)), or the groups you named in `adminGroups` and `reviewerGroups`. With `oidc`, assign the groups or app roles in your identity provider instead; with `iam` or `api-key`, list the callers in `principalGroups` ([Roles and access](../configuration.md#roles-and-access)).

### The golden dataset

The nightly evaluation asks each simple-rag use case the questions in its own golden dataset, at `eval/{useCaseId}/golden-dataset.jsonl` in the knowledge bucket, and scores what it retrieves and answers. The dataset belongs to the use case, not its index: use cases sharing an index each need their own, and a dataset stays put when its use case moves to another index, so check it still fits ([changing a use case's index](building-use-cases.md#knowledge-indexes)). A use case without one isn't evaluated and the evaluation alarms can't see it, so upload one for each use case that matters, from the admin console (the use case's Documents screen, Golden dataset) or as below; the dashboard counts the simple-rag use cases still without one. Nothing uploads them for you, and a teardown deletes them with the knowledge bucket. To try it, the sample has questions for the example `hr-assistant` use case:

```bash
aws s3 cp src/eval/hr-assistant/golden-dataset.jsonl s3://${APP}-knowledge-${ACCOUNT}-${REGION}/eval/hr-assistant/golden-dataset.jsonl --region ${REGION}
```

The sample's questions are about the example HR policy. For your own use cases, write questions about their documents; the `/golden-dataset` skill in Claude Code walks through writing one. [RAGAS Evaluation Alerts](../runbooks/ragas-evaluation.md) explains what the scores measure, how to run the evaluation by hand, and how to set its thresholds.

### Check the deployment

The system tests sign in as a test user they create, register their own test use cases, ask questions through every runtime and check the network setup, then clean up after themselves:

```bash
source .venv/bin/activate
pytest src/tests/system --env ${ENV} -v -rs
```

With the UseCases stack deployed, they also upload the sample HR policy and golden dataset where none are present. The [testing guide](testing.md) says what each test checks and what a skip means.

---

## Updating a deployment

**After a code change** (a Lambda, a stack, or the Strands agent), see what will change, then deploy:

```bash
cd src/infra
npx cdk diff --all --context env=${ENV}
npx cdk deploy ${STACK}Foundation-${ENV} ${STACK}Security-${ENV} ${STACK}Knowledge-${ENV} ${STACK}Orchestration-${ENV} ${STACK}Observability-${ENV} --context env=${ENV}
```

In dev and test, add `${STACK}ExampleTools-${ENV}`, `${STACK}ExampleFrontends-${ENV}` and `${STACK}UseCases-${ENV}` to the list if their code changed; never in production. Stacks with nothing to change are skipped quickly. To deploy only the stacks the diff shows, name them and add `--exclusively`, which leaves out the stacks they depend on. A change to the Strands agent's code gives its image a new tag, so the Orchestration deploy rolls it out; users mid-conversation keep the old version for a while ([sessions after an update](../runbooks/agentcore-container-deployment.md#sessions-after-an-update)).

**After a configuration change** in `env.dev.json`, deploy the same way. Most settings take effect in place, but a few need care:

- `appName` names every resource, so changing it means [removing the deployment](#removing-a-deployment) and deploying again.
- Switching `serviceNetwork` from `vpc` to `public` needs a particular stack order ([switching an existing deployment](../configuration.md#switching-an-existing-deployment)).

**Updating a deployment from before administrator and reviewer roles:** as soon as Orchestration is deployed, only members of `adminGroups` can change use cases and only members of `reviewerGroups` can decide reviews, and the Security stack creates the two groups. Add your administrators and reviewers to them straight after deploying Security ([Administrators and reviewers](#administrators-and-reviewers)); they sign out and in again to get a token with the groups. Applications that only ask questions are unaffected, but they no longer see a use case's prompt, models or index names in `GET /registry`.

**Updating a deployment from before conversation lists:** Foundation adds an index to the conversations table, so deploy it before Orchestration, as usual. DynamoDB builds the index from the existing conversations in the minutes after Foundation deploys; until then, `GET /sessions` and the chat app's conversation list answer that they're still being built. Wait for the index to be `ACTIVE` before running the system tests: `aws dynamodb describe-table --table-name <appName>-conversations --query 'Table.GlobalSecondaryIndexes[].IndexStatus'`. A question sent without a `sessionId` now starts a new conversation instead of continuing the caller's last one with that use case, so a client that wants follow-ups must send back the `sessionId` it's given. Conversations from before the update aren't listed, and expire within 7 days.

**Updating a deployment from before review decisions in conversations:** reviews opened before the update don't record their conversation, so deciding one doesn't change what the asker sees in the chat; they still get the email if they're subscribed. Answers escalated after the update show their decisions.

**Updating a deployment from before use case access:** use cases already registered have no `allowedGroups`, so they stay open to everyone signed in, as before. After deploying Orchestration, decide who should ask each one and set its `allowedGroups`, in the admin console's **Access** section or with `PUT /registry/{useCaseId}`; creating the groups first ([Groups for use case access](../runbooks/managing-users.md#groups-for-use-case-access)). Every new registration must now include `allowedGroups`, so add it to scripts and applications that call `POST /registry`, and to your CDK use case constructs, which won't synth without it. Administrators no longer reach a restricted use case by their role: add them to one of its groups if they need to ask it.

**Updating a deployment from before tools per use case:** agents in the shared Strands container already registered have no `allowedTools`, so they keep every tool from the AgentCore Gateway and `mcpServers`, as before. After deploying Orchestration, set each one's tools, in the admin console's **Tools** choice (in the **Agent** section) or with `PUT /registry/{useCaseId}`: `[]` for an agent that only searches its documents, or the targets and servers it needs ([tools per use case](../security.md#tools-per-use-case)). Every new agent in the shared container must now include `allowedTools`, so add it to scripts that call `POST /registry`, and to `StrandsUseCase` constructs without `handlerPath`, which won't synth without it. Give each server in `mcpServers` its own `name`: the synth refuses two with the same name.

**Updating a deployment with `serviceNetwork: "vpc"` from before the VPC came from the configuration:** add `vpcCidrBlock` and `privateSubnetRouteTableIds` to your `env.<env>.json` ([how to find them](../configuration.md#infrastructure)), and check `privateSubnetIds` and `availabilityZones` list the subnets the deployment uses: they weren't read before, and the stacks used every private subnet in the VPC. With the same subnets, `cdk diff` shows no change to the network. Listing fewer subnets than before moves the Lambdas, endpoints and AgentCore Runtime out of the others. Deployments on `public` need nothing.

**Updating a deployment with `mcpServers` from before transports and secret headers:** an entry with no `transport` now connects over streamable HTTP, and synth refuses `${ENV_VAR}` header values. Add `"transport": "sse"` to entries for servers that only offer SSE, and move each key into a Secrets Manager secret named in the header ([upgrading an `mcpServers` entry](../configuration.md#mcp-servers)).

Re-run the system tests after any update.

---

## Cleaning up build files

Deploying leaves files behind on your machine and in the account. None of it is needed once a deploy has finished, and each grows with every deploy:

| What | Where | How to clear it |
|---|---|---|
| CDK build output: synthesised templates and copies of every asset | `src/infra/cdk.out` (often several hundred MB; not committed) | Delete the folder: `rm -rf src/infra/cdk.out` from the repository root. The next synth or deploy recreates it |
| Docker images and build cache from bundling the Lambdas and building the Strands image | Docker on your machine | `docker image prune` removes images no container uses, `docker builder prune` the build cache; `docker system df` shows how much each takes |
| Old Strands container images, one per change to the agent's code, and old Lambda packages and templates | The CDK bootstrap repository and bucket in the account | `npx cdk gc --unstable=gc`, with a rollback buffer on a live deployment: see [Clearing old images](../runbooks/agentcore-container-deployment.md#clearing-old-images) |
| The old Strands image repository, `<appName>-strands-runtime`, from versions where the image was pushed by hand | ECR in the account, on deployments created before CDK built the image | Unused once the Orchestration stack has been deployed from a newer version: delete it as in [The old image repository](../runbooks/agentcore-container-deployment.md#the-old-image-repository). The teardown script deletes it too |

---

## Removing a deployment

`cdk destroy` leaves the S3 buckets, DynamoDB tables and Cognito user pool in place on purpose, so data isn't lost by accident. They have fixed names, so a later deploy into the same account fails with "already exists" until they're gone. `src/scripts/teardown_environment.py` removes everything, so you can redeploy from scratch or stop paying for an idle environment:

```bash
source .venv/bin/activate
python src/scripts/teardown_environment.py ${ENV}
python src/scripts/teardown_environment.py ${ENV} --delete
```

The first command is a dry run that lists what would go; the second deletes, after you type the account ID.

It deletes the stacks newest first, the S3 Vectors indexes, the kept buckets (every object version), tables and user pool, leftover log groups, and the Strands image repository that deployments from before CDK built the image left behind. It keeps the VPC, CDK bootstrap, Bedrock model access and the API Gateway CloudWatch Logs role, and it never deletes a user pool you supplied with `cognitoUserPoolId`. Resource names come from `appName`, not the environment, so it removes every deployment with that `appName` from the account and Region. The deployment's Strands container images stay in the CDK bootstrap repository, which other CDK apps in the account share; once the stacks are gone nothing uses them, and `npx cdk gc` clears them, together with the deployment's Lambda packages in the bootstrap bucket ([Clearing old images](../runbooks/agentcore-container-deployment.md#clearing-old-images) has the command to use after a teardown).

It first stops running Step Functions executions, such as answers waiting for review, which otherwise hold up deleting the stacks. With `serviceNetwork: "vpc"`, AWS can keep network interfaces in the security groups for a while after the stacks are deleted. The script deletes detached Lambda interfaces itself. The AgentCore Runtime has its own security group, which Foundation keeps when it's deleted, because AgentCore can hold its interfaces for up to 8 hours. The script deletes the group if they're already gone; otherwise it says so and prints the command to delete it later. The group's name is generated, so you can redeploy straight away. See [Teardown and Network Clean-up Failures](../runbooks/teardown-failures.md).
