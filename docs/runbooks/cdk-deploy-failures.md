# Runbook: CDK Deploy Failures

## What this is

What to do when `cdk deploy` fails: finding the real error, what the stack's state means, what a failed attempt can leave behind, and fixes for errors already seen on a first deploy. Commands use the Orchestration stack as the example; use the stack that failed.

---

## Step 1 — Find the real error

A failed create lists many failed resources, but only the first one is the cause. The rest show `Resource creation cancelled` because CloudFormation stopped everything else once one failed.

Set these once per terminal, from the repository root in the virtual environment. They give the commands below your deployment's Region and the names of its stacks and resources (`dev` is the environment; use yours):

```bash
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py dev --shell)"
```

```bash
aws cloudformation describe-stack-events \
  --stack-name ${STACK}Orchestration-${ENV} \
  --query "StackEvents[?contains(ResourceStatus,'FAILED')].[Timestamp,LogicalResourceId,ResourceStatusReason]" \
  --output text | sort | head -3
```

The earliest line is the one to fix.

If `cdk deploy` failed before creating anything, with "Early validation failed for change set", AWS rejected the deploy before it started. The message names the resource, usually a fixed-name resource that already exists (see Step 3).

---

## Step 2 — Check the stack's state

```bash
aws cloudformation describe-stacks \
  --stack-name ${STACK}Orchestration-${ENV} --query "Stacks[0].StackStatus" --output text
```

| State | Meaning | What to do |
|---|---|---|
| `REVIEW_IN_PROGRESS` | A change set was created but never run, often after an early validation failure. The stack is empty | Fix the cause and run `cdk deploy` again. If CDK refuses, delete the empty stack (below) |
| `ROLLBACK_COMPLETE` | A first create failed; the stack is an empty shell | Fix the cause and run `cdk deploy` again. CDK deletes the shell and creates the stack again |
| `ROLLBACK_FAILED` / `UPDATE_ROLLBACK_FAILED` | The undo itself failed | Read the events for the resource that couldn't be removed or restored, fix that, then `aws cloudformation continue-update-rollback` (updates) or delete the stack (first creates) |
| `ROLLBACK_IN_PROGRESS` | A first create failed and is being undone | Wait for `ROLLBACK_COMPLETE` |
| `UPDATE_ROLLBACK_COMPLETE` | An update failed; the stack is back on its previous version and still works | Fix the cause and deploy again |

To delete an empty stack (`ROLLBACK_COMPLETE` or `REVIEW_IN_PROGRESS` with no resources), check it has none, where the first command prints `0`, then delete it:

```bash
aws cloudformation list-stack-resources \
  --stack-name ${STACK}Orchestration-${ENV} --query "length(StackResourceSummaries)"
aws cloudformation delete-stack --stack-name ${STACK}Orchestration-${ENV}
aws cloudformation wait stack-delete-complete --stack-name ${STACK}Orchestration-${ENV}
```

---

## Step 3 — Look for leftovers before retrying

To start again from nothing instead, `python src/scripts/teardown_environment.py <env>` lists everything the accelerator left in the account, and `--delete` removes it ([Removing a deployment](../guides/deployment.md#removing-a-deployment)).

A rolled-back create deletes what it made, except resources set to be kept. Anything kept that has a fixed name makes the retry fail with "already exists".

| Leftover | When | What to do |
|---|---|---|
| `/aws/bedrock-agentcore/runtimes/<appName>_strands_agent-*` | Always: the stack only sets how long its logs are kept (`logRetentionDays`), and doesn't delete it | Leave it. The next Runtime gets a new ID, so there's no clash |
| Foundation buckets and tables, Security's Cognito user pool | If a Foundation or Security create fails. These are always kept | Delete them only if the failed attempt created them and they hold nothing you need |
| Log groups (`/aws/lambda/<appName>-*`, `/aws/states/<appName>-*`, `/<appName>/api-access`, `/<appName>/ws-access`) | Only with `retainLogsOnDelete: true` | Delete them if empty (check below) |

Find the deployment's log groups:

```bash
aws logs describe-log-groups --region ${REGION} \
  --query "logGroups[?contains(logGroupName,'${APP}')].[logGroupName,storedBytes]" --output text
```

With `LOG_GROUP` set to one of them, check it's empty, where `0` means it was never used, then delete it:

```bash
aws logs describe-log-streams --region ${REGION} --log-group-name ${LOG_GROUP} --query "length(logStreams)"
aws logs delete-log-group --region ${REGION} --log-group-name ${LOG_GROUP}
```

---

## Known errors

| Error | Cause | Fix |
|---|---|---|
| `agentcoreInVpc is the text "false", not false` (or another setting, when running `cdk synth`, `diff` or `deploy`) | A true/false setting in `env.<env>.json` is written in quotes, which would count as on | Remove the quotes: `"agentcoreInVpc": false` |
| `Cannot connect to the Docker daemon`, or the Orchestration deploy fails while building the Strands image | Docker isn't running, or (on an x86 machine) it can't build ARM64 images | Start Docker and deploy again. On x86, check Docker's ARM64 emulation works: `docker run --rm --platform linux/arm64 alpine uname -m` should print `aarch64` ([AgentCore Container Deployment](agentcore-container-deployment.md)) |
| `Cannot delete export <stack>:ExportsOutput… as it is in use by <other stack>` | A code change or setting removed a cross-stack reference, for example `serviceNetwork` changed from `vpc` to `public` ([switching](../guides/choosing-a-network.md#switching-an-existing-deployment)). CDK deploys the exporting stack first and tries to drop the export while the deployed importing stack still uses it | Deploy the importing stack on its own first, which stops it importing the value: `cdk deploy <importing stack> --exclusively --context env=<env>`. Then deploy the exporting stack to drop the export |
| `Cannot update export <stack>:ExportsOutput… as it is in use by <other stack>` | A value one stack exports to another changed, for example a layer or other resource that's replaced on deploy. Exports can't change while in use | Don't share changing resources between stacks: build them in each stack, as `sharedUtilsLayer(this)` does. If one is already shared, move it into the consumers, deploy each consumer with `--exclusively`, then deploy the exporting stack |
| `CloudWatch Logs role ARN must be set in account settings to enable logging` (on `Api/AcceleratorApi/DeploymentStage.v1` or `WebSocketStage`) | The account has no API Gateway CloudWatch Logs role for the Region | Set it once: [API Gateway CloudWatch Logs role](../guides/deployment.md#api-gateway-cloudwatch-logs-role), then retry |
| `deploymentType must be "dev" or "prod"` (when running `cdk synth`, `diff` or `deploy`) | `deploymentType` in `env.<env>.json` has another value, such as `"production"`, `"test"` or `null` | Use `"dev"` for a dev account, or `"prod"` for anything else ([which to use](../configuration.md#one-account-per-environment)) |
| `enableWafThreatRules can't be false unless deploymentType is "dev"` (when running `cdk synth`, `diff` or `deploy`) | The WAF rule groups are turned off, and `deploymentType` is `"prod"` or missing, which counts as production | For a dev account, set `"deploymentType": "dev"`. Otherwise, remove `enableWafThreatRules` or set it to `true` |
| `Environment dev is actively being used in your Application and cannot be deleted` or `Configuration Profile circuit-breakers is actively being used` (on `AppConfigEnv` / `CircuitBreakerProfile`, when deleting or replacing the Orchestration stack) | AppConfig deletion protection, on by default in every account: it refuses to delete an environment or profile read in the last 60 minutes (`aws appconfig get-account-settings`). The circuit breaker reads them on every request. The Orchestration stack sets `DeletionProtectionCheck: BYPASS` on both, so its own deletes go through; deletes made in the console or API stay protected | Delete through the stack, or the teardown script, rather than in the console. Otherwise wait an hour after the last request and delete again (the teardown script skips what's already gone) |
| `ExpiredToken` / `The SSO session associated with this profile has expired` | AWS SSO session expired mid-deploy | `aws sso login --profile <profile>` and deploy again; CloudFormation carries on or rolls back by itself |
| `Function code combined with layers exceeds the maximum allowed size of 262144000 bytes` | A Lambda's package plus layers is over 250 MB unzipped, usually from bundling a `requirements.txt` the function doesn't need | Bundle only what the handler imports. The Strands adapter Lambda ships just `handler.py`. An agent Lambda that bundles the Strands SDK is close to the limit; if one goes over, move it to a container image |
| `logRetentionDays must be one of …` (when running `cdk synth`, `diff` or `deploy`) | `logRetentionDays` in `env.<env>.json` isn't a period CloudWatch offers, or it's in quotes | Use a period from the list in the error, without quotes |
| `No export named <stack>:ExportsOutput…AgentCoreSecurityGroup… found` (on Orchestration) | `agentcoreInVpc` changed from `false` to `true` and Orchestration was deployed with `--exclusively`. Foundation only exports the AgentCore security group once a stack uses it | Deploy Foundation with Orchestration ([keeping the agent out of the VPC](../guides/choosing-a-network.md#keeping-the-agent-out-of-the-vpc)) |
| `private-dns-enabled cannot be set because there is already a conflicting DNS domain for <service>.<region>.amazonaws.com` (on a `…VpcEndpoint` in Foundation) | The VPC already resolves that service's name through a private hosted zone, usually one a Landing Zone shares from a central endpoints VPC over a transit gateway. The platform can't use shared endpoints yet | No fix in the configuration: deploy into a VPC without the shared zone, or with `serviceNetwork: "public"` if your policy allows ([Transit gateways](../configuration.md#infrastructure)) |
| `Resource of type 'AWS::Logs::LogGroup' with identifier '…' already exists` | A kept log group from an earlier failed attempt | Delete it if empty (Step 3) |
| `resource sg-… has a dependent object` (on `LambdaSecurityGroup`, while Foundation is in `UPDATE_COMPLETE_CLEANUP_IN_PROGRESS` or deleting) | AWS hasn't yet released Lambda's network interfaces in the Lambdas' security group. CloudFormation retries about every 20 minutes | [Teardown and Network Clean-up Failures](teardown-failures.md) |
| `TSError: ⨯ Unable to compile TypeScript` … `Cannot find module 'aws-cdk-lib'` (in `bin/app.ts`) | The shared `node_modules` at the repository root lost the CDK packages, usually because `npm ci` or `npm install` ran inside a frontend folder or `src/infra`: the repository is one npm workspace, and that reinstalls only the folder's packages | Run `npm ci` at the repository root, then run `cdk` again |
| `Unable to resolve AWS account to use` / `Need to perform AWS calls for account …, but no credentials have been configured` (at deploy, not synth) | CDK found no working AWS credentials; usually an expired SSO session or no `AWS_PROFILE` in that terminal. Nothing in the code changed | `aws sso login --profile <profile>`, check `aws sts get-caller-identity` prints your account, then deploy again |
| `vpcCidrBlock is required`, `needs at least two privateSubnetIds`, `… needs one entry for each of the N privateSubnetIds` (at synth) | With `serviceNetwork: "vpc"`, the VPC fields in `env.<env>.json` are missing or don't match each other. The stacks take the VPC from them instead of looking it up | Fill them in ([how to find them](../configuration.md#infrastructure)) and run `cdk` again |
| `X-Ray Delivery Destination is supported with CloudWatch Logs as a Trace Segment Destination` | `agentcoreTracingEnabled: true` in an account without CloudWatch Transaction Search | Enable Transaction Search ([Enabling AgentCore tracing](../configuration.md#enabling-agentcore-tracing)), or set the flag back to `false` |

---

## After the deploy

### A setting removed from the code is still live

When a change deletes a property from a resource (rather than changing its value), CloudFormation treats the property as "not managed" and leaves the live setting as it was. The deploy succeeds but nothing changes. Check the live resource after such a change, and clear the setting by hand if it's still there.

For example, a change that stops setting the REST API's resource policy leaves the old policy on the API. Clear it by hand and deploy the stage again, since a REST API's policy only takes effect after a stage deployment.

With `API_ID` set to the REST API's ID (the part of the API's address before `.execute-api`), check its policy, which should print `None`, then clear it and deploy the stage:

```bash
aws apigateway get-rest-api --region ${REGION} --rest-api-id ${API_ID} --query policy
aws apigateway update-rest-api --region ${REGION} --rest-api-id ${API_ID} --patch-operations op=replace,path=/policy,value=''
aws apigateway create-deployment --region ${REGION} --rest-api-id ${API_ID} --stage-name v1
```

### The API returns `403 {"message":"Forbidden"}`

A 403 with that body comes from API Gateway or WAF, before any Lambda runs. A bad or expired token gives `401 Unauthorized` instead.

1. Check the access log. No entry for the request means WAF blocked it before API Gateway logged it:

   ```bash
   aws logs filter-log-events --log-group-name /${APP}/api-access \
     --start-time $(( ($(date +%s) - 600) * 1000 )) --query "events[].message"
   ```

2. Find the WAF rule. Sampled requests cover the last three hours; run it for each rule's metric name (`CommonRuleSet`, `RateLimit`, `BotControl` when `enableBotControl` is on, and `KnownBadInputs` and `IpReputation` when `enableWafThreatRules` is on), after finding the web ACL's ARN:

   ```bash
   WEB_ACL_ARN=$(aws wafv2 list-web-acls --region ${REGION} --scope REGIONAL --query "WebACLs[?Name=='${APP}-waf'].ARN" --output text)
   aws wafv2 get-sampled-requests --region ${REGION} --scope REGIONAL --web-acl-arn ${WEB_ACL_ARN} \
     --rule-metric-name CommonRuleSet --max-items 20 \
     --time-window StartTime=$(( $(date +%s) - 1800 )),EndTime=$(date +%s) \
     --query "SampledRequests[?Action=='BLOCK'].[Timestamp,RuleNameWithinRuleGroup,Request.URI]"
   ```

   `RuleNameWithinRuleGroup` names the rule, for example `AWS#AWSManagedRulesBotControlRuleSet#CategoryHttpLibrary`, which would block `curl` and SDK clients, so the platform counts it instead of blocking. `AWS#AWSManagedRulesCommonRuleSet#SizeRestrictions_BODY` shows as `COUNT`, never `BLOCK`: the 8 KB body limit is counted, and the API's own checks refuse an overlong field with a 400.

3. If the request is in the access log with status 403, it was API Gateway: check the API's resource policy (above) and that the route exists.
