# Deploying the Accelerator

How to deploy the platform for the first time, what the deploy does for you, what's left to do afterwards, how to update a deployment, and how to clean up or remove one. [Getting started](../getting-started.md) is the short version.

If a stack fails or rolls back, see [CDK Deploy Failures](../runbooks/cdk-deploy-failures.md) before retrying. If you use Claude Code, the `/deploy` skill walks through a deploy with pre-flight checks.

Commands run from the repository root unless they start with `cd`. They take your deployment's names from its config through the `ENV`, `REGION`, `APP` and `STACK` variables, set as in [Set up the variables](#set-up-the-variables); in the text, `<appName>` stands for your `appName`.

---

## Before you start

### On your machine

| Need | Why | Check |
|---|---|---|
| A bash or zsh shell on macOS or Linux | Every command in these docs is written for one. On Windows, use WSL | `echo $SHELL` |
| AWS CLI with credentials for the target account | The deploy and the scripts act as you | `aws sts get-caller-identity` |
| Docker, running | CDK builds some Lambda packages and the Strands agent's container image in Docker | `docker info` |
| Node.js 20.11+ | Runs the CDK app | `node --version` |
| Python 3.12 or 3.13 in a virtual environment | The scripts (teardown, test sign-in) and the system tests. Newer versions aren't tested, and on macOS, Homebrew's `python3` may already be newer | `python3.12 --version` or `python3.13 --version` |

Docker builds ARM64 images for the Strands agent, which is native on an Apple silicon Mac. On an x86 machine, Docker needs ARM64 emulation, which Docker Desktop includes.

### Installing dependencies

```bash
npm ci
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
```

The repository is one npm workspace: `npm ci` at the root installs the CDK app, including the pinned CDK command-line tool, and both example UIs into a shared `node_modules` at the root. Always install from the root. `npm ci` inside `src/infra` or a frontend folder reinstalls only that folder's packages and removes the rest, so `cdk` then fails with `Cannot find module 'aws-cdk-lib'`. Run CDK as `npx cdk`, which uses the repository's pinned version rather than any you've installed globally.

`npm ci` ends with deprecation warnings and a count of vulnerabilities, mostly moderate. Almost all are in the development tools, such as ESLint and the test runners, which aren't deployed. The verification gate and the [weekly audit](maintaining.md#weekly-audit) fail on any high or critical vulnerability in the packages the CDK app and the frontends run with; `npm audit --omit=dev` lists just those.

### Your own copy

This repository doesn't deploy anything to your accounts. You deploy a release yourself, and you're responsible for its configuration, deployment, upgrades, security and costs. Keep your code and configuration in one of these:

| Where | How |
|---|---|
| A private copy of the repository | Create a private repository from a release tag. Its copy of `.github/workflows/release-please.yml` would open release PRs and create tags that clash with this repository's, so delete it, or change its tag names |
| A private deployment repository | Keep only your `env.<env>.json` files and any deploy scripts in it, and check out this repository at a release tag to deploy ([deploying a new release](#deploying-a-new-release)) |

- **It isn't ready for production yet.** Read the [status notice](../../README.md) at the top of the README before you deploy it with a production configuration.
- **Keep your configuration private,** never in a public fork: `env.<env>.json` names your accounts, VPCs and email addresses.
- **Keep secrets in AWS Secrets Manager,** never in configuration or code. The platform reads the ones it needs from there, such as MCP server keys ([MCP server secrets](../runbooks/agentcore-container-deployment.md#mcp-server-secrets)).
- **Deploy production only from a release tag,** so it always matches a tagged release. Guidance on upgrading from one release to the next is planned.

### Your configuration

Copy `src/infra/config/env.example.json` to `env.<env>.json`, named after the environment (`env.dev.json` for `dev`), and fill it in ([Getting started, step 2](../getting-started.md#2-configure-your-environment)). [Choose your models](../getting-started.md#choose-your-models): there are no defaults, and every `cdk` command, including bootstrap, fails until they're set. Set `deploymentType` to `"dev"` for a dev account. Keep `"prod"` for production, and for a test environment that mirrors it: the environment's name doesn't choose the rules ([which to use](../configuration.md#one-account-per-environment)). Every field is in the [configuration reference](../configuration.md). The file is in `.gitignore`; don't commit it.

### Set up the variables

Stack and resource names start with your `appName`, and stack names end with the environment, so the commands in this guide and the runbooks use shell variables for them. Set them once per terminal, from the repository root in the virtual environment (`dev` is the environment; use yours):

```bash
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py dev --shell)"
```

It reads your config and sets `ENV`, `REGION` (the config's `region`, or your AWS setup's), `APP` (your `appName`, so `${APP}-metrics` is the metrics table), `STACK` (the start of every stack name, so `${STACK}Orchestration-${ENV}` is the Orchestration stack) and `ACCOUNT` (the account your AWS credentials are for; left out, with a message, when they don't work). It also exports `AWS_REGION` as `REGION`, so AWS CLI commands without `--region` go to your deployment's Region.

### Once per account and Region

**CDK bootstrap.** CDK keeps what it uploads, the Lambda packages, the templates and the Strands image, in a bucket and an image repository it creates once per account and Region:

```bash
(cd src/infra && npx cdk bootstrap aws://${ACCOUNT}/${REGION})
```

#### API Gateway CloudWatch Logs role

The REST API writes access and execution logs, and the WebSocket API access logs, which API Gateway only allows once the account has a CloudWatch Logs role registered for the Region. It's an account-wide setting, so the stacks don't set it themselves (that's why `cdk.json` sets `@aws-cdk/aws-apigateway:disableCloudWatchRole`). Landing Zones often set it already. Check it:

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

Third-party models, such as Claude, and Cohere's rerank and embedding models, are sold through AWS Marketplace: an admin with Marketplace permissions must call each one once before the platform can, and Claude also needs Anthropic's one-time use-case form. Amazon models, such as Titan Text Embeddings, need neither. Do this for every model in your config, including `rerankModelId` in `rerankRegion`. See [Bedrock Model Access](../runbooks/bedrock-model-access.md#first-time-model-access), which has the call for a rerank model, as it has no playground.

#### Lambda concurrency quota

Each question keeps several Lambdas running at once: the router, the runtime, retrieval and the judge, and for agents and pipelines the Step Functions tasks too. Most accounts can run 1,000 Lambda invocations at once, but a new account can be limited to as few as 10. The deploy still works with 10, but a few questions at the same time are throttled: the API returns `500`, and agent and pipeline requests can fail after their retries. Check the account's limit:

```bash
aws service-quotas get-service-quota --region ${REGION} --service-code lambda --quota-code L-B99A9384 --query Quota.Value
```

If it's below 1,000, request an increase in the Service Quotas console (AWS Lambda, Concurrent executions) before running the system tests, which ask several questions at once. Increases for new accounts can take a day or two. The [design envelope](../design-envelope.md#from-users-to-load) says how much a given load needs.

---

## What `cdk deploy` does for you

Each `npx cdk deploy` runs these steps itself:

1. **Reads your configuration** from `env.<env>.json`, and checks it (for example, that the network settings fit together). With `serviceNetwork` `vpc`, the VPC comes from these settings; nothing is looked up in your account.
2. **Builds the stacks' templates**, one per stack, describing every resource.
3. **Packages the code.** Each Lambda's code becomes a zip; those with extra Python packages are built in Docker, so the packages match Lambda's environment. The Strands agent becomes a container image, built in Docker for ARM64 and tagged with a hash of its contents.
4. **Uploads the packages** to the CDK bootstrap bucket and image repository, skipping any that are already there.
5. **Asks CloudFormation to create or update each stack**, in dependency order, and waits for it. Resources that need code to set up, such as registry entries a stack writes, run during this step.

Things you change through the deploy: infrastructure, Lambda and agent code, and the settings in `env.<env>.json`. Things you change without a deploy: use cases (registered through the `/registry` API), their documents (uploaded to S3), and the daily budgets and feature flags in AppConfig. A deploy that changes any of those AppConfig settings in `env.<env>.json` writes them all back to AppConfig, undoing changes made there ([changing settings without a deploy](../configuration.md#changing-settings-without-a-deploy-appconfig)).

You still do by hand: the "Before you start" steps, and the steps in [After the first deploy](#after-the-first-deploy).

---

## First deploy

### Stack order

The platform is five stacks, each depending on the one before it: Foundation, Security, Knowledge, Orchestration, Observability. Deploying a stack also deploys any it depends on that have changed. `npx cdk ls --context env=dev` lists the stack names for your `appName`.

Three more stacks are examples, for dev and test only:

- **ExampleTools** creates an example AgentCore Gateway and a mock MCP server, which is also one of the Gateway's targets ([the example Gateway](../examples/example-tools.md#the-example-gateway), [the example MCP server](../examples/example-tools.md#the-example-mcp-server)).
- **ExampleFrontends** gives the [example frontends](example-frontends.md) their own Cognito app client on the platform's user pool, with their local addresses as its callback URLs. It's only part of the app in the `cognito` auth mode.
- **UseCases** registers the example use cases ([example use cases](../examples/README.md)).

> **Production: deploy only the five platform stacks, by name.** Never deploy ExampleTools, ExampleFrontends or UseCases there, and never use `cdk deploy --all`, which deploys every stack the app defines, the examples included. ExampleTools would put a public mock MCP server and an example Gateway in your account, ExampleFrontends an app client that lets `localhost` pages sign users in, and UseCases would register demo assistants that every signed-in user can ask. Production uses your own Gateway and MCP servers through `agentcoreGatewayId` and `mcpServers`, your own UIs' app clients, and your own use cases. A test environment that mirrors production follows the Production column too.

| | Production | Dev and test, with the examples |
|---|---|---|
| 1 | Foundation | Foundation and ExampleTools |
| 2 | Security | Put ExampleTools' outputs in `env.<env>.json`: `ExampleGatewayId` as `agentcoreGatewayId`, `ExampleMcpServerConfig` as an `mcpServers` entry |
| 3 | Knowledge | Security, Knowledge, Orchestration, Observability |
| 4 | Orchestration | ExampleFrontends, if you run the example frontends; UseCases, last |
| 5 | Observability | |

Route A in [Getting started](../getting-started.md) follows the right-hand column, deploying rows 3 and 4 together with `cdk deploy --all`. Route B follows the left-hand column, and the [example use cases](../examples/README.md#set-them-up) page adds the examples to it afterwards in the same order.

**Why ExampleTools comes first in dev:** Orchestration and UseCases read the Gateway's ID and the MCP server's address from `env.<env>.json`, not from the ExampleTools stack, the same way production reads its own. Those values only exist once ExampleTools is deployed. Deploying the rest without them doesn't fail: agents simply have no example tools, `it-service-desk` answers without the desk's opening hours, `expenses-assistant` isn't registered, and the system tests that need them are skipped. Add the values later and deploy Orchestration and UseCases again.

### Deploy

```bash
cd src/infra
npx cdk diff --context env=${ENV}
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
2. Set up your users: the test user for the command line, and yourself and your reviewers for the browser apps ([below](#your-users)).
3. Register a use case and upload its documents ([Getting started](../getting-started.md#6-register-your-first-use-case), steps 6 and 7), or deploy the example use cases.
4. Upload a golden dataset for the nightly evaluation ([below](#the-golden-dataset)).
5. Run the system tests, which check the whole deployment end to end ([below](#check-the-deployment)).

### Notification emails

Each email subscription sends an "AWS Notification – Subscription Confirmation" email. Click **Confirm subscription** within 3 days (check spam):

- `alarmEmailAddress` is subscribed to CloudWatch alarms and other operator alerts (Observability stack; [Alarms and Metrics](alarms-and-metrics.md) lists them)
- `hitlNotificationEmail` is subscribed to human review requests (Orchestration stack)

SNS drops any message sent to a subscription before it's confirmed, without counting it as failed, so alerts raised before you click the link are lost. A teardown and redeploy creates new subscriptions, so confirm both again after each one.

Review outcomes go back to the user who asked, through the Orchestration stack's `UserTopicArn` output. Each message carries the requester's Cognito user ID as a `userId` attribute, so subscribe each user with a filter policy. Set `USER_EMAIL` to their email address and `USER_SUB` to their Cognito user ID (`sub`):

```bash
USER_TOPIC_ARN=$(aws cloudformation describe-stacks --region ${REGION} --stack-name ${STACK}Orchestration-${ENV} \
  --query "Stacks[0].Outputs[?OutputKey=='UserTopicArn'].OutputValue" --output text)
aws sns subscribe --region ${REGION} --protocol email --notification-endpoint ${USER_EMAIL} \
  --topic-arn ${USER_TOPIC_ARN} \
  --attributes "{\"FilterPolicy\":\"{\\\"userId\\\":[\\\"${USER_SUB}\\\"]}\"}"
```

Without a filter policy the subscriber gets every user's outcomes, which is only useful for testing. [Managing Users](../runbooks/managing-users.md) covers adding users and subscribing them.

### Your users

Sign-up is admin-only and every user has MFA, so nobody can sign in until they're created. In dev you'll want two kinds of user:

- **The test user, for the command line.** `system-test@example.com` has no inbox: its password and MFA secret are kept in `~/.accelerator`, so `src/scripts/get_test_token.py` can sign it in and print a token for `curl`. The system tests create it the first time they run, in the first administrator group, so it can register use cases too. To create it by hand, see [a test user for scripts](../runbooks/managing-users.md#a-test-user-for-scripts). [Getting started](../getting-started.md#6-register-your-first-use-case) (step 6) and the example use cases' [command-line steps](../examples/README.md#from-the-command-line) sign in as it.
- **Yourself, and the other people who use the platform, for the browser apps.** A real user with an email address, who chooses a password and sets up MFA on first sign-in ([add a user](../runbooks/managing-users.md#add-a-user)). Any user can ask the use cases open to them. Until someone is in an administrator group, no one can register or change use cases in the admin console, and until someone is in a reviewer group, no one can decide reviews: add the people who run the platform to `admins` and the people who decide reviews to `reviewers`, or the groups you named in `adminGroups` and `reviewerGroups` ([roles](../runbooks/managing-users.md#roles-administrators-and-reviewers)). The example frontends guide's [step 2](example-frontends.md#2-create-your-user-once) has the same commands for yourself.

With `oidc`, users and their groups or app roles live in your identity provider instead; with `iam` or `api-key`, list the callers in `principalGroups` ([roles and access](sign-in-and-access.md#roles-and-access)). [Managing users](../runbooks/managing-users.md) covers the rest: resetting passwords, lost authenticator apps, review outcome emails and removing users.

### The golden dataset

The nightly evaluation asks each simple-rag use case the questions in its own golden dataset, at `eval/{useCaseId}/golden-dataset.jsonl` in the knowledge bucket, and scores what it retrieves and answers. The dataset belongs to the use case, not its index: use cases sharing an index each need their own, and a dataset stays put when its use case moves to another index, so check it still fits ([changing a use case's index](documents-and-knowledge-indexes.md#knowledge-indexes)). A use case without one isn't evaluated and the evaluation alarms can't see it, so upload one for each use case that matters, from the admin console (the use case's Documents screen, Golden dataset) or as below; the dashboard counts the simple-rag use cases still without one. Nothing uploads them for your own use cases, and a teardown deletes them with the knowledge bucket. With your use case's ID in place of `my-use-case`:

```bash
aws s3 cp ./golden-dataset.jsonl s3://${APP}-knowledge-${ACCOUNT}-${REGION}/eval/my-use-case/golden-dataset.jsonl --region ${REGION}
```

Write its questions about the use case's documents; the `/golden-dataset` skill in Claude Code walks through writing one, and the [example use cases](../examples/README.md) include a sample to try. [RAGAS Evaluation Alerts](../runbooks/ragas-evaluation.md) explains what the scores measure, how to run the evaluation by hand, and how to set its thresholds.

### Check the deployment

The system tests sign in as a test user they create, register their own test use cases, ask questions through every runtime and check the network setup, then clean up after themselves:

```bash
source .venv/bin/activate
pytest src/tests/system --env ${ENV} -v -rs
```

With the UseCases stack deployed, they also check its example use cases, uploading a sample document to any of their folders that's empty and the sample golden dataset for `hr-assistant` if it has none. The [testing guide](testing.md) says what each test checks and what a skip means.

---

## Updating a deployment

**After a code change** (a Lambda, a stack, or the Strands agent), see what will change, then deploy:

```bash
cd src/infra
npx cdk diff --context env=${ENV}
npx cdk deploy ${STACK}Foundation-${ENV} ${STACK}Security-${ENV} ${STACK}Knowledge-${ENV} ${STACK}Orchestration-${ENV} ${STACK}Observability-${ENV} --context env=${ENV}
```

In dev and test, add `${STACK}ExampleTools-${ENV}`, `${STACK}ExampleFrontends-${ENV}` and `${STACK}UseCases-${ENV}` to the list if their code changed; never in production. Stacks with nothing to change are skipped quickly. To deploy only the stacks the diff shows, name them and add `--exclusively`, which leaves out the stacks they depend on. A change to the Strands agent's code gives its image a new tag, so the Orchestration deploy rolls it out; users mid-conversation keep the old version for a while ([sessions after an update](../runbooks/agentcore-container-deployment.md#sessions-after-an-update)).

**After a configuration change** in `env.<env>.json`, deploy the same way. Most settings take effect in place, but a few need care:

- `deploymentType` changes the WAF's rule groups, unless `enableWafThreatRules` says otherwise ([infrastructure](../configuration.md#infrastructure)). Deploy Security.
- Shortening `logRetentionDays` permanently deletes older logs ([infrastructure](../configuration.md#infrastructure)).
- `appName` names every resource, so changing it means [removing the deployment](#removing-a-deployment) and deploying again.
- Switching `serviceNetwork` from `vpc` to `public` needs a particular stack order ([switching an existing deployment](choosing-a-network.md#switching-an-existing-deployment)).

Re-run the system tests after any update.

### Deploying a new release

Deploy production only from a release tag, and read the release's [changelog](../../CHANGELOG.md) entry first: a breaking change says what to change in your configuration. Name the five platform stacks: `--all` would also deploy the example stacks, which never go in production. Switch to the release's tag first (here `v0.10.0`), then back to `main` afterwards:

```bash
git switch --detach v0.10.0
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py prod --shell)"
(cd src/infra && npx cdk diff ${STACK}Foundation-${ENV} ${STACK}Security-${ENV} ${STACK}Knowledge-${ENV} ${STACK}Orchestration-${ENV} ${STACK}Observability-${ENV} --context env=${ENV})
(cd src/infra && npx cdk deploy ${STACK}Foundation-${ENV} ${STACK}Security-${ENV} ${STACK}Knowledge-${ENV} ${STACK}Orchestration-${ENV} ${STACK}Observability-${ENV} --context env=${ENV})
git switch main
```

---

## Cleaning up build files

Deploying leaves files behind on your machine and in the account. None of it is needed once a deploy has finished, and each grows with every deploy:

| What | Where | How to clear it |
|---|---|---|
| CDK build output: synthesised templates and copies of every asset | `src/infra/cdk.out` (often several hundred MB; not committed) | Delete the folder: `rm -rf src/infra/cdk.out` from the repository root. The next synth or deploy recreates it |
| Docker images and build cache from bundling the Lambdas and building the Strands image | Docker on your machine | `docker image prune` removes images no container uses, `docker builder prune` the build cache; `docker system df` shows how much each takes |
| Old Strands container images, one per change to the agent's code, and old Lambda packages and templates | The CDK bootstrap repository and bucket in the account | `npx cdk gc --unstable=gc`, with a rollback buffer on a live deployment: see [Clearing old images](../runbooks/agentcore-container-deployment.md#clearing-old-images) |

---

## Removing a deployment

`cdk destroy` leaves the S3 buckets, DynamoDB tables, Cognito user pool and, with `kmsEncryptionKey: "create"`, the KMS key in place on purpose, so data isn't lost by accident. They have fixed names, so a later deploy into the same account fails with "already exists" until they're gone. `src/scripts/teardown_environment.py` removes everything, so you can redeploy from scratch or stop paying for an idle environment:

```bash
source .venv/bin/activate
python src/scripts/teardown_environment.py ${ENV}
python src/scripts/teardown_environment.py ${ENV} --delete
```

The first command is a dry run that lists what would go; the second deletes, after you type the account ID.

It deletes the stacks newest first, the S3 Vectors indexes, the kept buckets (every object version), tables and user pool, and leftover log groups. It keeps the VPC, CDK bootstrap, Bedrock model access and the API Gateway CloudWatch Logs role, and it never deletes a user pool you supplied with `cognitoUserPoolId`. With `kmsEncryptionKey: "create"` its last step schedules the deletion of the KMS key the platform created; KMS waits 30 days, and the script prints how to cancel. It never deletes a key you gave by ARN ([Choosing an Encryption Key](encryption-keys.md#when-a-deployment-is-removed)). Resource names come from `appName`, not the environment, so it removes every deployment with that `appName` from the account and Region. The deployment's Strands container images stay in the CDK bootstrap repository, which other CDK apps in the account share; once the stacks are gone nothing uses them, and `npx cdk gc` clears them, together with the deployment's Lambda packages in the bootstrap bucket ([Clearing old images](../runbooks/agentcore-container-deployment.md#clearing-old-images) has the command to use after a teardown).

It first stops running Step Functions executions, such as answers waiting for review, which otherwise hold up deleting the stacks. With `serviceNetwork: "vpc"`, AWS can keep network interfaces in the security groups for a while after the stacks are deleted. The script deletes detached Lambda interfaces itself. The AgentCore Runtime has its own security group, which Foundation keeps when it's deleted, because AgentCore can hold its interfaces for up to 8 hours. The script deletes the group if they're already gone; otherwise it says so and prints the command to delete it later. The group's name is generated, so you can redeploy straight away. See [Teardown and Network Clean-up Failures](../runbooks/teardown-failures.md).
