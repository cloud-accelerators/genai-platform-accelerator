# Deploying the Accelerator

The README's [Getting started](../../README.md#-getting-started) gives the deploy steps in order. This guide covers the details behind them: account settings to check first, why the steps run in this order, what to do after the deploy, and how to remove a deployment completely.

If a stack fails or rolls back, see [CDK Deploy Failures](../runbooks/cdk-deploy-failures.md) before retrying.

## Installing dependencies

The repository is one npm workspace: `npm ci` at the root installs the CDK app and both example UIs into a shared `node_modules` at the root. Always install from the root. `npm ci` inside `src/infra` or a frontend folder reinstalls only that folder's packages and removes the rest, so `cdk` then fails with `Cannot find module 'aws-cdk-lib'`.

## Account settings to check before the first deploy

### API Gateway CloudWatch Logs role

The REST API writes access and execution logs, which API Gateway only allows once the account has a CloudWatch Logs role registered for the Region. It's an account-wide setting, so the stacks don't set it themselves (that's why `cdk.json` sets `@aws-cdk/aws-apigateway:disableCloudWatchRole`). Landing Zones often set it already. Check it:

```bash
aws apigateway get-account --region YOUR_REGION --query cloudwatchRoleArn
```

If that prints `null`, set it once. Otherwise the Orchestration deploy fails with "CloudWatch Logs role ARN must be set in account settings to enable logging":

```bash
aws iam create-role --role-name APIGatewayCloudWatchLogsRole \
  --assume-role-policy-document '{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"Service":"apigateway.amazonaws.com"},"Action":"sts:AssumeRole"}]}'
aws iam attach-role-policy --role-name APIGatewayCloudWatchLogsRole \
  --policy-arn arn:aws:iam::aws:policy/service-role/AmazonAPIGatewayPushToCloudWatchLogs
aws apigateway update-account --region YOUR_REGION \
  --patch-operations op=replace,path=/cloudwatchRoleArn,value=arn:aws:iam::YOUR_ACCOUNT_ID:role/APIGatewayCloudWatchLogsRole
```

The role is global, but the setting is per Region, so run `update-account` for each Region you deploy to.

### Bedrock model access

Claude models need Anthropic's one-time use-case form, and an admin with AWS Marketplace permissions must make the first call. See [Bedrock Model Access](../runbooks/bedrock-model-access.md#first-time-model-access).

## Stack order and the Strands container image

Each stack depends on the one before it, so they deploy in order: Foundation, Security, Knowledge, Orchestration, Observability.

The Orchestration stack's AgentCore Runtime runs the Strands agent from a container image, which `cdk deploy` builds from `src/services/runtimes/strands` and pushes to the CDK bootstrap repository (`cdk-hnb659fds-container-assets-ACCOUNT-REGION`). The image is tagged with a hash of its contents, so a change to the agent's code rolls out with the next Orchestration deploy. Docker must be running, as it already must for the Lambdas that are bundled in Docker. AgentCore runs ARM64 images: that's native on an Apple silicon Mac, and an x86 machine needs Docker's ARM64 emulation, which Docker Desktop includes. [AgentCore Container Deployment](../runbooks/agentcore-container-deployment.md) covers testing the image, rolling back and clearing old images.

The `GenaiAcceleratorUseCases-dev` stack is optional and not for production: it deploys the example use cases (README step 9).

The `/deploy` skill in Claude Code gives a guided walkthrough with pre-flight checks, if you use Claude Code.

## After the deploy: notification emails

Each email subscription sends an "AWS Notification – Subscription Confirmation" email. Click **Confirm subscription** within 3 days (check spam):

- `alarmEmailAddress` is subscribed to CloudWatch alarms (Observability stack)
- `hitlNotificationEmail` is subscribed to human review requests (Orchestration stack)

SNS drops any message sent to a subscription before it's confirmed, without counting it as failed, so alerts raised before you click the link are lost. A teardown and redeploy creates new subscriptions, so confirm both again after each one.

Review outcomes go back to the user who asked, through the `UserTopicArn` output. Each message carries the requester's Cognito user ID as a `userId` attribute, so subscribe each user with a filter policy:

```bash
aws sns subscribe --region YOUR_REGION --protocol email --notification-endpoint user@example.com \
  --topic-arn USER_TOPIC_ARN \
  --attributes '{"FilterPolicy":"{\"userId\":[\"COGNITO_USER_SUB\"]}"}'
```

Without a filter policy the subscriber gets every user's outcomes, which is only useful for testing. [Managing Users](../runbooks/managing-users.md) covers adding users and subscribing them.

## After the deploy: the golden dataset

The nightly evaluation scores a golden dataset of questions and correct answers, read from `goldenDatasetS3Key` (default `eval/golden-dataset.jsonl`) in the knowledge bucket. Without one, each nightly run skips and the evaluation alarms show OK, so upload one after the first deploy. To try it, use the sample:

```bash
aws s3 cp src/eval/golden-dataset.jsonl s3://YOUR_KNOWLEDGE_BUCKET/eval/golden-dataset.jsonl --region YOUR_REGION
```

The sample's questions are about an HR policy. Replace it with questions about your own documents; the `/golden-dataset` skill in Claude Code walks through writing one. [RAGAS Evaluation Alerts](../runbooks/ragas-evaluation.md) explains what the scores measure, how to run the evaluation by hand, and how to set its thresholds. The `use_cases/` system tests upload the sample when the UseCases stack is deployed and there's no dataset.

## Cleaning up build files

Deploying leaves files behind on your machine and in the account. None of it is needed once a deploy has finished, and each grows with every deploy:

| What | Where | How to clear it |
|---|---|---|
| CDK build output: synthesised templates and copies of every asset | `src/infra/cdk.out` (often several hundred MB; not committed) | Delete the folder: `rm -rf src/infra/cdk.out` from the repository root. The next synth or deploy recreates it |
| Docker images and build cache from bundling the Lambdas and building the Strands image | Docker on your machine | `docker image prune` removes images no container uses, `docker builder prune` the build cache; `docker system df` shows how much each takes |
| Old Strands container images, one per change to the agent's code | The CDK bootstrap repository in the account | `npx cdk gc`, with a rollback buffer: see [Clearing old images](../runbooks/agentcore-container-deployment.md#clearing-old-images) |
| The old Strands image repository, `genai-accelerator-strands-runtime`, from versions where the image was pushed by hand | ECR in the account, on deployments created before CDK built the image | Unused once the Orchestration stack has been deployed from a newer version: delete it as in [The old image repository](../runbooks/agentcore-container-deployment.md#the-old-image-repository). The teardown script deletes it too |

## Signing in for the first API calls

`{COGNITO_TOKEN}` in the README's examples is an ID token for a user in the Cognito user pool. Sign-up is admin-only and MFA is required, so follow [End-to-end smoke test](smoke-test.md) steps 1–2 to create a user and get a token with `src/scripts/get_test_token.py`.

## Removing a deployment

`cdk destroy` leaves the S3 buckets, DynamoDB tables and Cognito user pool in place on purpose, so data isn't lost by accident. They have fixed names, so a later deploy into the same account fails with "already exists" until they're gone. `src/scripts/teardown_environment.py` removes everything, so you can redeploy from scratch or stop paying for an idle environment.

It deletes the stacks newest first, the S3 Vectors indexes, the kept buckets (every object version), tables and user pool, leftover log groups, and the Strands image repository that deployments from before CDK built the image left behind. It keeps the VPC, CDK bootstrap, Bedrock model access and the API Gateway CloudWatch Logs role, and it never deletes a user pool you supplied with `cognitoUserPoolId`. Resource names come from `appName`, not the environment, so it removes every deployment with that `appName` from the account and Region. The deployment's Strands container images stay in the CDK bootstrap repository, which other CDK apps in the account share; once the stacks are gone nothing uses them, and `npx cdk gc` clears them ([Clearing old images](../runbooks/agentcore-container-deployment.md#clearing-old-images)).

It first stops running Step Functions executions, such as answers waiting for review, which otherwise hold up deleting the stacks. With `serviceNetwork: "vpc"`, AWS can keep network interfaces in the security groups for a while after the stacks are deleted. The script deletes detached Lambda interfaces itself. The AgentCore Runtime has its own security group, which Foundation keeps when it's deleted, because AgentCore can hold its interfaces for up to 8 hours. The script deletes the group if they're already gone; otherwise it says so and prints the command to delete it later. The group's name is generated, so you can redeploy straight away. See [Teardown and Network Clean-up Failures](../runbooks/teardown-failures.md).
