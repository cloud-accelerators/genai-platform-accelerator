# Getting started

These steps take you from a clone of the repository to a first answer from the platform. Start with the [README](../README.md) for what the platform is and whether it fits. The [deployment guide](guides/deployment.md) is the full version: what to set up first, what `cdk deploy` does for you, what to do after the first deploy, and how to update, clean up and remove a deployment.

## Prerequisites

- An AWS account. For a first try, nothing else: `serviceNetwork: "public"` needs no VPC ([service network](configuration.md#service-network)). For production, an existing Landing Zone (a VPC with private subnets and egress, IAM Identity Center, CloudTrail) and a separate account for each environment ([one account per environment](configuration.md#one-account-per-environment))
- Node.js 20.11+ and Python 3.12 or 3.13 (the Lambdas run 3.12)
- AWS CLI configured with credentials for your target account
- A bash or zsh shell on macOS or Linux, which every command in these docs is written for. On Windows, use WSL
- Docker, running when you deploy: CDK builds some Lambda packages and the Strands agent's container image in it
- Bedrock models enabled once in the target account — see [Bedrock Model Access](runbooks/bedrock-model-access.md#first-time-model-access)
- *Optional:* [Claude Code](https://code.claude.com/docs/en/overview), in the terminal, VS Code, JetBrains or the desktop app, to use the project's [Claude Code skills](../README.md#-claude-code-skills)

## Two ways through

Run every command from the repository root. If a stack fails or rolls back, see [CDK Deploy Failures](runbooks/cdk-deploy-failures.md) before retrying.

Steps 1–4 are the same for everyone. Then there are two ways through:

- **A. Everything, in a dev account.** The platform, the example tools, the example frontends and the example use cases, deployed together and checked by the system tests: steps 1–4, changing `deploymentType` to `"dev"` in step 2 and keeping the default `serviceNetwork`, `"public"`, so no VPC is needed, then [route A](#route-a-everything-in-a-dev-account). The quickest way to see it working.
- **B. The platform on its own.** The five platform stacks and a first use case of your own, with the examples added afterwards if you want them: steps 1–9. Use this for anything other than a dev account.

## 1. Clone

```bash
git clone https://github.com/cloud-accelerators/genai-platform-accelerator.git
cd genai-platform-accelerator
```

## 2. Configure your environment

```bash
cp src/infra/config/env.example.json src/infra/config/env.dev.json
```

Open `env.dev.json` and fill in the infrastructure config:

| Field | What to put |
|---|---|
| `alarmEmailAddress` | Where platform alerts go |
| `allowedModelIds`, `bedrockModelId`, `fallbackModelId`, `judgeFallbackModelId`, `judgeModelId` | The models the deployment calls. There are no defaults, so replace every placeholder: see [Choose your models](#choose-your-models) below |
| `appName` | *(optional, default `genai-accelerator`)* The deployment's name: every resource name starts with it. Choose it before the first deploy; changing it later means a teardown and redeploy |
| `authMode` | `cognito` (default), `oidc`, `iam`, or `api-key` |
| `deploymentType` | Change `"prod"` to `"dev"` for a dev account ([route A](#route-a-everything-in-a-dev-account)). Anything else keeps `"prod"`, with its stricter rules, including a test environment that mirrors production. The environment's name doesn't matter ([infrastructure](configuration.md#infrastructure)) |
| `hitlNotificationEmail` | Where human review requests go |
| `hitlReviewUrl` | *(optional)* Your reviewer UI's URL — review emails link to `?reviewId=…` on it |
| `networkMode` | `regional-waf` (default), `private`, or `private-alb-waf` |
| `perUserDailyTokenBudget` | Each user's daily token budget, 100,000 by default. The system tests you run after deploying ask questions as a test user, and a run uses about 85,000 tokens, or 256,000 with the example stacks. For dev, set `1000000`. For production, choose a value that suits your users and leaves room for your test runs, or raise it in AppConfig for the day ([the token budget](guides/testing.md#the-token-budget)) |
| `region` | *(optional, default: the Region from your AWS setup — `AWS_REGION` or `aws configure`)* The AWS Region to deploy to; set it to pin this config to one Region. Check the Bedrock models you'll use are available there |
| `serviceNetwork` | `"public"` (the default) for a first try or dev: the Lambdas run outside any VPC, so no VPC, subnets or NAT are needed. `"vpc"` runs them in your VPC's private subnets: set it for the private network modes, OpenSearch Serverless, or where policy keeps service traffic in your VPC ([service network](configuration.md#service-network)) |
| `vpcId`, `vpcCidrBlock`, `privateSubnetIds`, `availabilityZones`, `privateSubnetRouteTableIds` | With `"vpc"` only (remove the leading `_` from each): your Landing Zone VPC and its CIDR block, and at least two private subnets with their Availability Zones and route tables ([how to find them](configuration.md#infrastructure)) |

`env.dev.json` holds infrastructure config only, and is in `.gitignore` — don't commit it. Use cases aren't defined here; they're registered at runtime via the `/registry` API (step 6). Every field is in the [configuration reference](configuration.md). The example tools' two fields, `agentcoreGatewayId` and `mcpServers`, come later, from the ExampleTools stack's outputs ([route A](#route-a-everything-in-a-dev-account), or step 9). Commands in the docs take your deployment's names from this file (step 3); in the text, `<appName>` stands for your `appName`.

### Choose your models

The platform has no default models: they cost money, Bedrock retires them, and which ones you can use depends on your account and Region. Replace every `<choose …>` placeholder in `env.dev.json` before you go on. Until you do, every `cdk` command in these steps stops with an error, including the bootstrap in step 4.

For a first try in an EU Region, you can use these:

```json
"bedrockModelId": "eu.anthropic.claude-sonnet-4-6",
"judgeModelId": "eu.anthropic.claude-haiku-4-5-20251001-v1:0",
"fallbackModelId": "eu.anthropic.claude-haiku-4-5-20251001-v1:0",
"judgeFallbackModelId": "eu.anthropic.claude-sonnet-4-6",
"allowedModelIds": [
  "eu.anthropic.claude-sonnet-4-6",
  "eu.anthropic.claude-haiku-4-5-20251001-v1:0"
]
```

`bedrockModelId` writes the answers and `judgeModelId` checks them, so a smaller, cheaper model is usually enough for the judge. Each has a fallback for when it's unavailable. `allowedModelIds` lists the models use cases may choose, and must include the four above; delete it to allow any model. Leave `embeddingModelId` as it is.

An `eu.` ID works only in EU Regions. Elsewhere, use your geography's prefix, such as `us.` or `apac.`, or `global.`, which can route worldwide ([models outside the EU](configuration.md#models-outside-the-eu)). To list the inference profile IDs your Region offers, signed in to AWS for the target account:

```bash
aws bedrock list-inference-profiles --type-equals SYSTEM_DEFINED --query "inferenceProfileSummaries[?status=='ACTIVE'].[inferenceProfileId]" --output text
```

It uses the Region from your AWS setup, so add `--region` if you set `region` in `env.dev.json`. The list shows what the Region offers, not what your account can call: check that each model you choose is enabled in your account ([first-time model access](runbooks/bedrock-model-access.md#first-time-model-access)). [Models](configuration.md#models) covers each setting in full.

## 3. Install dependencies

From the repository root (not a sub-folder — see [why](guides/deployment.md#installing-dependencies)). `npm ci` also installs the CDK command-line tool, which you run as `npx cdk`; the Python environment is for the scripts and tests:

```bash
npm ci
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
```

Name the Python version, `python3.12` or `python3.13`: a plain `python3` may be a newer version these aren't tested on. `npm ci` lists deprecation warnings and moderate vulnerabilities in the development tools, such as ESLint; they aren't in what's deployed ([why](guides/deployment.md#installing-dependencies)).

Then, signed in to AWS for the target account, set the variables the commands in these docs use for your deployment's names. Do this once per terminal, from the repository root in the virtual environment (`dev` is the environment; use yours):

```bash
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py dev --shell)"
```

It sets `ENV`, `REGION`, `ACCOUNT`, `APP` (your `appName`, so `${APP}-metrics` is the metrics table) and `STACK` (the start of every stack name, so `${STACK}Orchestration-${ENV}` is the Orchestration stack), and exports `AWS_REGION`, so AWS CLI commands go to your deployment's Region. It reads `env.dev.json` once, so run it again after changing `appName` or `region`; until then, commands use the old names.

Every later command in these docs runs this way: from the repository root, with the virtual environment active (`source .venv/bin/activate`) and these variables set. A new terminal, such as one opened while a deploy runs, needs both again. Without the virtual environment, `pytest` and the scripts can run from another Python install and fail with errors such as `No module named 'pyotp'`.

## 4. Bootstrap CDK (first time only)

Bootstrap reads `env.dev.json`, so it fails with "Choose the deployment's models" if any model isn't set ([choose your models](#choose-your-models)).

```bash
(cd src/infra && npx cdk bootstrap aws://${ACCOUNT}/${REGION})
```

Then check three account settings, as in [once per account and Region](guides/deployment.md#once-per-account-and-region): an API Gateway CloudWatch Logs role for the Region, or the Orchestration deploy fails; Bedrock model access; and the Lambda concurrency quota, which a new account can have as low as 10, too few for more than a question or two at once.

## Route A: everything in a dev account

For a dev account only: it deploys the three example stacks, which never go in production ([stack order](guides/deployment.md#stack-order)). **In `env.dev.json`, change `deploymentType` from `"prod"` to `"dev"`**, or the deployment gets the production rules and the system tests in step 4 below refuse to run. Also set `perUserDailyTokenBudget` to `1000000` ([step 2](#2-configure-your-environment)). This route also assumes step 2 kept the default `serviceNetwork`, `"public"`. With Docker running:

1. **Deploy Foundation and the example tools**, an AgentCore Gateway and a mock MCP server, and print the two values the other stacks need from them:

   ```bash
   (cd src/infra && npx cdk deploy ${STACK}Foundation-${ENV} ${STACK}ExampleTools-${ENV} --context env=${ENV})
   aws cloudformation describe-stacks --stack-name ${STACK}ExampleTools-${ENV} --query "Stacks[0].Outputs[?OutputKey=='ExampleGatewayId'].OutputValue" --output text
   aws cloudformation describe-stacks --stack-name ${STACK}ExampleTools-${ENV} --query "Stacks[0].Outputs[?OutputKey=='ExampleMcpServerConfig'].OutputValue" --output text
   ```

2. **Put them in `env.dev.json`:** the Gateway ID as `agentcoreGatewayId`, and the MCP server entry, a JSON object, inside a list as `mcpServers`:

   ```json
   "agentcoreGatewayId": "<the Gateway ID>",
   "mcpServers": [ <the MCP server entry> ]
   ```

3. **Deploy everything else:** the rest of the platform, then the example frontends' sign-in (`cognito` mode only) and the example use cases, which uploads their sample documents. A first deploy takes about 30 minutes:

   ```bash
   (cd src/infra && npx cdk deploy --all --context env=${ENV})
   ```

   The deploy sends two "AWS Notification – Subscription Confirmation" emails, one to `alarmEmailAddress` and one to `hitlNotificationEmail`. Confirm both now (check spam): until you do, SNS drops the alerts and review requests the tests raise ([notification emails](guides/deployment.md#notification-emails)).

4. **Run the system tests.** They create a test user in `admins`, upload the sample golden dataset, and check every runtime, a Gateway tool, an MCP server tool, human review and the network setup end to end:

   ```bash
   pytest src/tests/system --env ${ENV} -v -rs
   ```

   A full run takes about 30 minutes and costs about $1–1.50 in model calls. The last line says how many tokens the run used. The tests also send one alarm email on purpose, for `<appName>-knowledge-index-errors`, to check alarm emails can be sent; it says no action is needed.

Then work through the rest of [after the first deploy](guides/deployment.md#after-the-first-deploy), and **next**: [try the example use cases](examples/README.md#try-them), from the command line or in the chat app. The chat app signs in as you, not the test user, so first create your user, write the app's settings and start it ([running the example frontends](guides/example-frontends.md#running-them)); route A has already deployed its sign-in. To register a use case of your own, carry on from step 6; the stacks are already deployed.

## 5. Deploy

Route B from here. With Docker running, deploy the five platform stacks, by name: never `--all` outside dev, since it also deploys the example stacks ([stack order](guides/deployment.md#stack-order)). `cdk deploy` packages the code, builds the Strands agent's container image, uploads them and has CloudFormation create each stack in order ([what it does for you](guides/deployment.md#what-cdk-deploy-does-for-you)). A first deploy takes about 20–30 minutes.

```bash
(cd src/infra && npx cdk deploy ${STACK}Foundation-${ENV} ${STACK}Security-${ENV} ${STACK}Knowledge-${ENV} ${STACK}Orchestration-${ENV} ${STACK}Observability-${ENV} --context env=${ENV})
```

When it finishes, `cdk deploy` prints each stack's outputs. The Orchestration stack's `ApiEndpoint` is the API's address; step 6 looks it up for the commands that call it.

Then work through [After the first deploy](guides/deployment.md#after-the-first-deploy): confirm the two subscription emails (check spam), set up [your users](guides/deployment.md#your-users) and upload a golden dataset. Then run the system tests, which also create the test user step 6 signs in as:

```bash
pytest src/tests/system --env ${ENV} -v -rs
```

Tests of what you haven't deployed, such as the example stacks or a Knowledge Base, are skipped, each with its reason. The run takes about 40 minutes, and its last line says how many tokens it used. It also sends one alarm email on purpose, for `<appName>-knowledge-index-errors`, to check alarm emails can be sent.

To deploy later changes, see [Updating a deployment](guides/deployment.md#updating-a-deployment).

## 6. Register your first use case

Use cases are registered at runtime — no redeployment needed. Only administrators can register them, so these commands sign in as the test user, `system-test@example.com`, which is in `admins` ([your users](guides/deployment.md#your-users)). The system tests create it the first time they run; if you haven't run them, create it as in [a test user for scripts](runbooks/managing-users.md#a-test-user-for-scripts). This sets `API` to the API's address, and `TOKEN`, which lasts an hour, for steps 6 to 8:

```bash
API=$(aws cloudformation describe-stacks --region ${REGION} --stack-name ${STACK}Orchestration-${ENV} --query "Stacks[0].Outputs[?OutputKey=='ApiEndpoint'].OutputValue" --output text); API=${API%/}
POOL=$(aws cloudformation describe-stacks --region ${REGION} --stack-name ${STACK}Security-${ENV} --query "Stacks[0].Outputs[?OutputKey=='UserPoolId'].OutputValue" --output text)
CLIENT=$(aws cloudformation describe-stacks --region ${REGION} --stack-name ${STACK}Security-${ENV} --query "Stacks[0].Outputs[?OutputKey=='UserPoolClientId'].OutputValue" --output text)
python src/scripts/get_test_token.py --region ${REGION} --user-pool-id ${POOL} --client-id ${CLIENT} \
  --username system-test@example.com --password-file ~/.accelerator/system-test-password \
  --totp-secret-file ~/.accelerator/system-test-totp > ~/.accelerator/id-token
TOKEN=$(cat ~/.accelerator/id-token)
```

Then register the use case. The [admin console](guides/example-frontends.md) does the same with a form, signed in as yourself.

```bash
curl -X POST "${API}/registry" \
  -H "Authorization: Bearer ${TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{
    "useCaseId": "policy-assistant",
    "displayName": "Policy Assistant",
    "runtime": "simple-rag",
    "allowedGroups": ["*"],
    "knowledgeIndexName": "policy-knowledge",
    "systemPrompt": "You are a helpful HR assistant. Answer only from the provided HR policy documents.",
    "judgeConfidenceThreshold": 4
  }'
```

## 7. Upload documents

Upload to S3 under `documents/{useCaseId}/`, or on the use case's **Documents** page in the admin console; ingestion runs automatically. Documents can be PDF (including scanned), Word `.docx`, HTML, CSV, text or Markdown files ([document types](guides/documents-and-knowledge-indexes.md#document-types)). With the `bedrock-kb` backend, the Knowledge Base does the chunking and embedding (see [Choosing a Vector Store](guides/choosing-a-vector-store.md#a-knowledge-base-the-platform-creates)).

```bash
aws s3 cp ./your-docs/ \
  s3://${APP}-knowledge-${ACCOUNT}-${REGION}/documents/policy-assistant/ \
  --recursive
```

No documents to hand? Upload the sample HR policy the example use cases use, which answers step 8's question:

```bash
aws s3 cp docs/examples/sample-documents/hr-policy.txt \
  s3://${APP}-knowledge-${ACCOUNT}-${REGION}/documents/policy-assistant/
```

Give ingestion a minute or so to index the documents before step 8: a question asked sooner gets an answer saying it doesn't know. Each document's `status` is `COMPLETE` once it's indexed, with `chunksIndexed` the number of passages; the admin console's **Documents** page shows the same:

```bash
curl -s "${API}/registry/policy-assistant/documents" -H "Authorization: Bearer ${TOKEN}"
```

## 8. Send your first query

```bash
curl -X POST "${API}/query?useCaseId=policy-assistant" \
  -H "Authorization: Bearer ${TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{"query": "What is the annual leave policy?"}'
```

The reply is JSON with the `answer`, the `sources` it came from and the judge's `judgeScore` ([asking a question](api-reference.md#asking-a-question)). With the sample HR policy, the answer gives 25 days of annual leave a year, with up to 5 unused days carried over.

## 9. Try the example use cases

Small example use cases, at least one per runtime, answer from sample documents: an HR policy, an IT service desk guide, a travel and expenses policy and an airline policy. They're for learning and demos in dev, not production. Route A deployed them already. On route B, add them with three optional stacks:

| Stack | What it adds | Needed for |
|---|---|---|
| ExampleTools | An example AgentCore Gateway and a mock MCP server | The examples that call tools: the IT desk's opening hours, the expenses assistant and the airline assistants |
| UseCases | The example use cases, registered, with their sample documents uploaded | Every example |
| ExampleFrontends | A sign-in app client for the example chat app and admin console (`cognito` mode only) | Trying them in a browser |

[Example use cases](examples/README.md#set-them-up) gives the order to deploy them in, then what to ask each one.

## Removing a deployment

`cdk destroy` keeps the buckets, tables and user pool so no data is lost by accident. To remove everything, so you can redeploy from scratch or stop paying for an idle environment, run the script without `--delete` first: it only lists what it would delete. With `--delete`, it deletes it, after you type the account ID:

```bash
python src/scripts/teardown_environment.py ${ENV}
python src/scripts/teardown_environment.py ${ENV} --delete
```

What it deletes and keeps: [Removing a deployment](guides/deployment.md#removing-a-deployment). If it stalls or leaves the security group behind: [Teardown and Network Clean-up Failures](runbooks/teardown-failures.md).

## Next

With it deployed, the README's [documentation table](../README.md#-documentation) says where to go to use it, operate it and build on it, and the [documentation map](README.md) lists every page.
