# GenAI Platform Accelerator

[![License](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)

A structured starting point for safe, responsible enterprise GenAI on AWS — deploy it, learn from it, adapt what fits, replace what doesn't.

> **Status: public alpha.** The core platform works and has been tested in a development account, but it isn't ready for production. There's still plenty to build and test, and settings and APIs may change. See the [Roadmap](https://github.com/orgs/cloud-accelerators/projects/3) for what's next and the [requirements](docs/requirements.md) for what's built. **Feedback and contributions are welcome.** A good place to start is an issue marked [help wanted](../../issues?q=is%3Aissue+is%3Aopen+label%3A%22help+wanted%22).

---

## 🎯 What it is

The GenAI Platform Accelerator is a **platform for running AI assistants on AWS**. You deploy it once into your own AWS account, and it provides the foundational layers that every assistant needs: secure access, routing, the AI patterns themselves, your knowledge, answer checking, and cost and quality controls. Each new assistant, such as an HR assistant for staff or a product help assistant for customers, is then registered on the platform rather than built from scratch, and can use all of those layers without building them. The API and the rest of these docs call an assistant a **use case**.

![GenAI Platform Accelerator platform layers. Client applications (web or intranet apps, chat apps, other systems) call the platform, whose layers run top to bottom: entry and sign-in (REST and WebSocket API, AWS WAF, Cognito or your own identity provider); runtime router (budget check, semantic cache, use case registry); runtimes, per use case (Simple RAG, Strands agent, Managed agent, Pipeline); knowledge and models (Amazon Bedrock models, a vector store in S3 Vectors, OpenSearch Serverless or Bedrock Knowledge Bases, AgentCore Memory); and checks (Bedrock Guardrails, LLM-as-Judge, human review). Across every assistant: cost controls, a nightly evaluation of answers from documents, observability, and an audit record of every request.](docs/architecture/accelerator-layers.drawio.svg)

Each box is described in [docs/architecture/](docs/architecture/), with request and data flow diagrams.

### The foundational layers

Terms such as RAG, semantic cache and LLM-as-Judge are explained in the [glossary](docs/glossary.md).

| Layer | What it provides | Why you want it |
|---|---|---|
| **Entry and sign-in** | One REST and WebSocket API for every assistant, behind AWS WAF, with sign-in through Cognito (with MFA) or your own identity provider, or IAM and API keys for other systems. Simple RAG answers that can't be sent for human review can stream over the WebSocket as they're written | Only approved people and systems can reach any assistant, and there's one front door to secure and monitor instead of one per assistant |
| **Runtime router** | For every request: a check against the user's and the assistant's daily token budget, a semantic cache that answers repeated questions, and the registry that holds each assistant's settings | Budgets are checked before any AI model is called, to limit spending (not a hard cap: questions already running can go over), repeated questions cost almost nothing, and a new assistant is a registration through the API, with no code or redeploy |
| **Runtimes** | Four ways for an assistant to work, chosen per assistant: Simple RAG (answers from your documents), a Strands agent (reasons and calls tools, including MCP servers and AgentCore Gateway tools), a managed agent (an agent defined only by settings, run on AgentCore Harness, that searches your documents and calls AgentCore Gateway tools) and Pipeline (chains assistants, each step feeding the next) | Each assistant uses the pattern it needs without anyone building it, and can switch pattern without a redeploy |
| **Knowledge and models** | Amazon Bedrock models (Claude by default, changed in config), automatic ingestion of your documents, including PDF, Word, HTML and CSV files, into a vector store (S3 Vectors, OpenSearch Serverless or Bedrock Knowledge Bases), conversation history, and AgentCore Memory for Strands agents | Upload documents and they become searchable; models can change without code changes; assistants remember the conversation, and Strands agents remember each user across conversations |
| **Checks** | Bedrock Guardrails (blocked topics, personal data, prompt attacks), an LLM-as-Judge that scores answers from documents against their sources, and human review for low-scoring answers | Unsafe questions and answers are blocked, doubtful answers from documents go to an expert before the user sees them (no check catches everything), and experts can add approved answers to the assistant's knowledge |
| **Across every assistant** | Daily token budgets per user, per assistant and overall; a nightly evaluation that asks each assistant answering from documents (`simple-rag`) the questions in its golden dataset and scores its answers ([RAGAS](docs/runbooks/ragas-evaluation.md#what-ragas-is)-style), with alerts when scores drop; tracing and metrics (X-Ray, CloudWatch); and an audit record of every request (see [Security](docs/security.md#audit-records)) | You can limit and see token use, see how each assistant's answers are judged, notice when a document assistant's answers get worse, and show who asked what. A report of each assistant's cost is planned |

### Why a platform

Every AI assistant faces the same risks: people trying to trick it into ignoring its rules or revealing what it shouldn't, personal data leaking into answers or logs, answers that are confident but wrong, costs that run away, and agents taking actions nobody approved. Organisations also have to show they use AI responsibly: answers are checked, people can see where they came from, someone reviews the doubtful ones, and every request can be accounted for. These are the risks in the [OWASP Top 10 for LLM Applications 2026](https://genai.owasp.org/top-10-for-llm-applications-2026/) and the areas [AWS's responsible AI dimensions](https://aws.amazon.com/ai/responsible-ai/) cover.

Left to each team, these controls get built differently, partly, or not at all, and nobody can check them across assistants. That's why the platform exists. The controls are built once, sit between every assistant and the models, and apply to every request whether or not the team building the assistant thought of them. A security or risk reviewer checks one platform instead of every assistant. Teams also stop rebuilding the same sign-in, spending limits and monitoring, and spend their time on what makes their assistant useful: its instructions, its documents and the questions it's tested with.

Not every control is built yet. [Security](docs/security.md) lists what's in place and what isn't, and the [requirements](docs/requirements.md) say what's planned.

**An example.** HR uploads its policy documents and registers an "HR assistant" with a name, instructions for the AI and where its documents are. When a member of staff asks "How many days of annual leave do I get?" from your intranet, the platform checks who they are and their daily allowance, searches the HR documents, has an AI model write the answer, has a second model check it against the documents, and returns it with its sources. If the check fails, an HR expert reviews it first. Every step is recorded.

**What it isn't.** It isn't a chat app: it's an API, and you build the screens your users see (example apps are included to start from). And it isn't a hosted service: it runs in your AWS account, and you own and operate it. Nor is it a finished product: it's a working starting point that you adapt, swapping, removing or extending any layer to fit your compliance needs, scale and organisation.

**What you still need to build:**

- Your UI or client application — the platform is an API (REST and WebSocket); the `src/frontend/` examples show how to call it but are not production systems
- The actual use cases — system prompts, knowledge bases, evaluation datasets
- Your own integrations (data sources, auth providers, downstream systems)
- Production hardening for your specific scale and compliance requirements
- Before a customer-facing use case: the extra controls in [ADR-022](docs/architecture/adr/ADR-022-use-case-audience.md), such as a customer sign-in kept apart from staff sign-in, caching per user, telling users they're talking to AI, and erasing all of a user's data. They're designed but not built yet; the [requirements](docs/requirements.md#2-release-gates) list them

**Who it's for:**

| Who | What it gives you | Start with |
|---|---|---|
| Architects and security reviewers | The design decisions and their trade-offs, the security controls, and what your Landing Zone must provide | [Architecture](docs/architecture/README.md), [Security](docs/security.md), the [ADRs](docs/architecture/adr/README.md) |
| Engineers learning GenAI on AWS | Real patterns, end to end: retrieval-augmented answers, agents on AgentCore, guardrails, evaluation and human review, deployable to a dev account | [Route A in Getting started](#route-a-everything-in-a-dev-account), then [Architecture](docs/architecture/README.md) |
| Platform and cloud teams | A governed AI layer you run once and offer to every team in the organisation, instead of each team building its own | [Design Envelope](docs/design-envelope.md), then [route A in Getting started](#route-a-everything-in-a-dev-account) |
| Teams building an assistant | Register an assistant, upload its documents and call one API; sign-in, budgets, answer checks and human review come with it | [Example use cases](docs/examples/README.md), [Building use cases](docs/guides/building-use-cases.md), [API reference](docs/api-reference.md) |

### Models

At runtime, the platform calls Amazon Bedrock using the [Converse API](https://docs.aws.amazon.com/bedrock/latest/userguide/conversation-inference.html), which is model-agnostic. The models are settings, `bedrockModelId` for answers and `judgeModelId` for the judge, each with a fallback that's called first while it keeps failing: point them at any Bedrock model the Converse API supports (Titan, Llama, Mistral, Command or Claude) with a config change and redeploy, or change them in AppConfig without one — no code changes needed. Reasoning models, which put their reasoning before the answer, don't work yet. A use case can choose its own model, from the models the deployment allows (`allowedModelIds`).

Bedrock retires models over time, and a retired model makes every call fail, so the platform checks every model it uses each day and emails the alert address when one is scheduled for retirement — see [Retirement alerts](docs/runbooks/bedrock-model-access.md#retirement-alerts). Check a model is Active before you switch to it ([Model lifecycle](docs/runbooks/bedrock-model-access.md#model-lifecycle--models-are-retired-over-time)).

---

## 📚 Documentation

| I want to… | Start with |
|---|---|
| Understand what it is and whether it fits | This page, then [Architecture](docs/architecture/README.md), the [Design Envelope](docs/design-envelope.md), [Running costs](docs/running-costs.md) and [Security](docs/security.md) |
| Deploy it and check it works | [Getting started](#-getting-started), below, then the [deployment guide](docs/guides/deployment.md) and the [testing guide](docs/guides/testing.md). To choose the network, sign-in and vector store: [network setup](docs/guides/choosing-a-network.md), [sign-in and access](docs/guides/sign-in-and-access.md) and [vector store](docs/guides/choosing-a-vector-store.md) |
| Use it, and try the examples | The [API reference](docs/api-reference.md), the [example use cases](docs/examples/README.md) and the [example frontends](docs/guides/example-frontends.md) |
| Operate it | [Alarms and metrics](docs/guides/alarms-and-metrics.md), the [runbooks](docs/runbooks/README.md) and [managing users](docs/runbooks/managing-users.md) |
| Build on it | [Choosing a runtime](docs/guides/choosing-a-runtime.md), [Building use cases](docs/guides/building-use-cases.md) and the [configuration reference](docs/configuration.md) |
| See what's built and what's planned | The [requirements](docs/requirements.md), the [Roadmap project](https://github.com/orgs/cloud-accelerators/projects/3), the [changelog](CHANGELOG.md) and the [decision records](docs/architecture/adr/README.md) |
| Contribute, report a bug or give feedback | [Status and feedback](#-status-and-feedback), [Contributing](#-contributing) and [SECURITY.md](SECURITY.md) for vulnerabilities |

The [documentation map](docs/README.md) lists every document, and each folder in [`docs/`](docs/) has its own introduction.

---

## 💰 Running costs

A rough guide, not a quote: about $17–101/month for a low-traffic dev deployment with `serviceNetwork: "public"` (~$61–146 with `vpc`, plus a NAT or other egress), and ~$1,400–2,800/month for small production at ~5,000 questions a day. Most of it is the AI models, at about $0.015–0.03 for each question they answer. OpenSearch Serverless adds at least ~$350/month, and the nightly evaluation roughly $8–100/month for each use case with a golden dataset, depending on how many questions it has. Daily token budgets limit spend: they're checked before any model is called, but questions already running can go over. The breakdown and assumptions are in [Running costs](docs/running-costs.md).

---

## 🔒 Security

Every AWS service call is authenticated by the Lambdas' IAM roles, so the platform stores no AWS credentials. [Security](docs/security.md) covers the built-in controls, what your Landing Zone is expected to provide, where sensitive values are kept, audit records, what isn't provided yet (such as customer-managed KMS keys) and regulated data. To report a vulnerability, see [SECURITY.md](SECURITY.md).

---

## ✅ Prerequisites

- An AWS account. For a first try, nothing else: `serviceNetwork: "public"` needs no VPC ([service network](docs/configuration.md#service-network)). For production, an existing Landing Zone (a VPC with private subnets and egress, IAM Identity Center, CloudTrail) and a separate account for each environment ([one account per environment](docs/configuration.md#one-account-per-environment))
- Node.js 20.11+ and Python 3.12 or 3.13 (the Lambdas run 3.12)
- AWS CLI configured with credentials for your target account
- A bash or zsh shell on macOS or Linux, which every command in these docs is written for. On Windows, use WSL
- Docker, running when you deploy: CDK builds some Lambda packages and the Strands agent's container image in it
- Bedrock models enabled once in the target account — see [Bedrock Model Access](docs/runbooks/bedrock-model-access.md#first-time-model-access)
- *Optional:* [Claude Code](https://code.claude.com/docs/en/overview), in the terminal, VS Code, JetBrains or the desktop app, to use the project's [Claude Code skills](#-claude-code-skills)

---

## 🚀 Getting started

Run every command from the repository root. The [deployment guide](docs/guides/deployment.md) is the full version: what to set up first, what `cdk deploy` does for you, what to do after the first deploy, and how to update, clean up and remove a deployment. If a stack fails or rolls back, see [CDK Deploy Failures](docs/runbooks/cdk-deploy-failures.md) before retrying.

Steps 1–4 are the same for everyone. Then there are two ways through:

- **A. Everything, in a dev account.** The platform, the example tools, the example frontends and the example use cases, deployed together and checked by the system tests: steps 1–4, changing `deploymentType` to `"dev"` in step 2 and keeping the default `serviceNetwork`, `"public"`, so no VPC is needed, then [route A](#route-a-everything-in-a-dev-account). The quickest way to see it working.
- **B. The platform on its own.** The five platform stacks and a first use case of your own, with the examples added afterwards if you want them: steps 1–9. Use this for anything other than a dev account.

### 1. Clone

```bash
git clone https://github.com/cloud-accelerators/genai-platform-accelerator.git
cd genai-platform-accelerator
```

### 2. Configure your environment

```bash
cp src/infra/config/env.example.json src/infra/config/env.dev.json
```

Open `env.dev.json` and fill in the infrastructure config:

| Field | What to put |
|---|---|
| `alarmEmailAddress` | Where platform alerts go |
| `allowedModelIds`, `bedrockModelId`, `fallbackModelId`, `judgeFallbackModelId`, `judgeModelId` | *(outside the EU only)* The example's models are `eu.*` inference profiles, which work only in EU Regions. Change each `eu.` prefix to your geography's, such as `us.` or `apac.`, or to `global.` ([models outside the EU](docs/configuration.md#models-outside-the-eu)) |
| `appName` | *(optional, default `genai-accelerator`)* The deployment's name: every resource name starts with it. Choose it before the first deploy; changing it later means a teardown and redeploy |
| `authMode` | `cognito` (default), `oidc`, `iam`, or `api-key` |
| `deploymentType` | Change `"prod"` to `"dev"` for a dev account ([route A](#route-a-everything-in-a-dev-account)). Anything else keeps `"prod"`, with its stricter rules, including a test environment that mirrors production. The environment's name doesn't matter ([infrastructure](docs/configuration.md#infrastructure)) |
| `hitlNotificationEmail` | Where human review requests go |
| `hitlReviewUrl` | *(optional)* Your reviewer UI's URL — review emails link to `?reviewId=…` on it |
| `networkMode` | `regional-waf` (default), `private`, or `private-alb-waf` |
| `perUserDailyTokenBudget` | Each user's daily token budget, 100,000 by default. The system tests you run after deploying ask questions as a test user, and a run uses about 85,000 tokens, or 256,000 with the example stacks. For dev, set `1000000`. For production, choose a value that suits your users and leaves room for your test runs, or raise it in AppConfig for the day ([the token budget](docs/guides/testing.md#the-token-budget)) |
| `region` | *(optional, default: the Region from your AWS setup — `AWS_REGION` or `aws configure`)* The AWS Region to deploy to; set it to pin this config to one Region. Check the Bedrock models you'll use are available there |
| `serviceNetwork` | `"public"` (the default) for a first try or dev: the Lambdas run outside any VPC, so no VPC, subnets or NAT are needed. `"vpc"` runs them in your VPC's private subnets: set it for the private network modes, OpenSearch Serverless, or where policy keeps service traffic in your VPC ([service network](docs/configuration.md#service-network)) |
| `vpcId`, `vpcCidrBlock`, `privateSubnetIds`, `availabilityZones`, `privateSubnetRouteTableIds` | With `"vpc"` only (remove the leading `_` from each): your Landing Zone VPC and its CIDR block, and at least two private subnets with their Availability Zones and route tables ([how to find them](docs/configuration.md#infrastructure)) |

`env.dev.json` holds infrastructure config only, and is in `.gitignore` — don't commit it. Use cases aren't defined here; they're registered at runtime via the `/registry` API (step 6). Every field is in the [configuration reference](docs/configuration.md). The example tools' two fields, `agentcoreGatewayId` and `mcpServers`, come later, from the ExampleTools stack's outputs ([route A](#route-a-everything-in-a-dev-account), or step 9). Commands in the docs take your deployment's names from this file (step 3); in the text, `<appName>` stands for your `appName`.

### 3. Install dependencies

From the repository root (not a sub-folder — see [why](docs/guides/deployment.md#installing-dependencies)). `npm ci` also installs the CDK command-line tool, which you run as `npx cdk`; the Python environment is for the scripts and tests:

```bash
npm ci
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
```

Name the Python version, `python3.12` or `python3.13`: a plain `python3` may be a newer version these aren't tested on. `npm ci` lists deprecation warnings and moderate vulnerabilities in the development tools, such as ESLint; they aren't in what's deployed ([why](docs/guides/deployment.md#installing-dependencies)).

Then, signed in to AWS for the target account, set the variables the commands in these docs use for your deployment's names. Do this once per terminal, from the repository root in the virtual environment (`dev` is the environment; use yours):

```bash
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py dev --shell)"
```

It sets `ENV`, `REGION`, `ACCOUNT`, `APP` (your `appName`, so `${APP}-metrics` is the metrics table) and `STACK` (the start of every stack name, so `${STACK}Orchestration-${ENV}` is the Orchestration stack). It reads `env.dev.json` once, so run it again after changing `appName` or `region`; until then, commands use the old names.

Every later command in these docs runs this way: from the repository root, with the virtual environment active (`source .venv/bin/activate`) and these variables set. A new terminal, such as one opened while a deploy runs, needs both again. Without the virtual environment, `pytest` and the scripts can run from another Python install and fail with errors such as `No module named 'pyotp'`.

### 4. Bootstrap CDK (first time only)

```bash
(cd src/infra && npx cdk bootstrap aws://${ACCOUNT}/${REGION})
```

Then check three account settings, as in [once per account and Region](docs/guides/deployment.md#once-per-account-and-region): an API Gateway CloudWatch Logs role for the Region, or the Orchestration deploy fails; Bedrock model access; and the Lambda concurrency quota, which a new account can have as low as 10, too few for more than a question or two at once.

### Route A: everything in a dev account

For a dev account only: it deploys the three example stacks, which never go in production ([stack order](docs/guides/deployment.md#stack-order)). **In `env.dev.json`, change `deploymentType` from `"prod"` to `"dev"`**, or the deployment gets the production rules and the system tests in step 4 below refuse to run. Also set `perUserDailyTokenBudget` to `1000000` ([step 2](#2-configure-your-environment)). This route also assumes step 2 kept the default `serviceNetwork`, `"public"`. With Docker running:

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

   The deploy sends two "AWS Notification – Subscription Confirmation" emails, one to `alarmEmailAddress` and one to `hitlNotificationEmail`. Confirm both now (check spam): until you do, SNS drops the alerts and review requests the tests raise ([notification emails](docs/guides/deployment.md#notification-emails)).

4. **Run the system tests.** They create a test user in `admins`, upload the sample golden dataset, and check every runtime, a Gateway tool, an MCP server tool, human review and the network setup end to end:

   ```bash
   pytest src/tests/system --env ${ENV} -v -rs
   ```

   A full run takes about 30 minutes and costs about $1–1.50 in model calls. The last line says how many tokens the run used. The tests also send one alarm email on purpose, for `<appName>-knowledge-index-errors`, to check alarm emails can be sent; it says no action is needed.

Then work through the rest of [after the first deploy](docs/guides/deployment.md#after-the-first-deploy), and **next**: [try the example use cases](docs/examples/README.md#try-them), from the command line or in the chat app. The chat app signs in as you, not the test user, so first create your user, write the app's settings and start it ([running the example frontends](docs/guides/example-frontends.md#running-them)); route A has already deployed its sign-in. To register a use case of your own, carry on from step 6; the stacks are already deployed.

### 5. Deploy

Route B from here. With Docker running, deploy the five platform stacks, by name: never `--all` outside dev, since it also deploys the example stacks ([stack order](docs/guides/deployment.md#stack-order)). `cdk deploy` packages the code, builds the Strands agent's container image, uploads them and has CloudFormation create each stack in order ([what it does for you](docs/guides/deployment.md#what-cdk-deploy-does-for-you)). A first deploy takes about 20–30 minutes.

```bash
(cd src/infra && npx cdk deploy ${STACK}Foundation-${ENV} ${STACK}Security-${ENV} ${STACK}Knowledge-${ENV} ${STACK}Orchestration-${ENV} ${STACK}Observability-${ENV} --context env=${ENV})
```

When it finishes, `cdk deploy` prints each stack's outputs. The Orchestration stack's `ApiEndpoint` is the API's address; step 6 looks it up for the commands that call it.

Then work through [After the first deploy](docs/guides/deployment.md#after-the-first-deploy): confirm the two subscription emails (check spam), set up [your users](docs/guides/deployment.md#your-users) and upload a golden dataset. Then run the system tests, which also create the test user step 6 signs in as:

```bash
pytest src/tests/system --env ${ENV} -v -rs
```

Tests of what you haven't deployed, such as the example stacks or a Knowledge Base, are skipped, each with its reason. The run takes about 20 minutes, and its last line says how many tokens it used. It also sends one alarm email on purpose, for `<appName>-knowledge-index-errors`, to check alarm emails can be sent.

To deploy later changes, see [Updating a deployment](docs/guides/deployment.md#updating-a-deployment).

### 6. Register your first use case

Use cases are registered at runtime — no redeployment needed. Only administrators can register them, so these commands sign in as the test user, `system-test@example.com`, which is in `admins` ([your users](docs/guides/deployment.md#your-users)). The system tests create it the first time they run; if you haven't run them, create it as in [a test user for scripts](docs/runbooks/managing-users.md#a-test-user-for-scripts). This sets `API` to the API's address, and `TOKEN`, which lasts an hour, for steps 6 to 8:

```bash
API=$(aws cloudformation describe-stacks --region ${REGION} --stack-name ${STACK}Orchestration-${ENV} --query "Stacks[0].Outputs[?OutputKey=='ApiEndpoint'].OutputValue" --output text); API=${API%/}
POOL=$(aws cloudformation describe-stacks --region ${REGION} --stack-name ${STACK}Security-${ENV} --query "Stacks[0].Outputs[?OutputKey=='UserPoolId'].OutputValue" --output text)
CLIENT=$(aws cloudformation describe-stacks --region ${REGION} --stack-name ${STACK}Security-${ENV} --query "Stacks[0].Outputs[?OutputKey=='UserPoolClientId'].OutputValue" --output text)
python src/scripts/get_test_token.py --region ${REGION} --user-pool-id ${POOL} --client-id ${CLIENT} \
  --username system-test@example.com --password-file ~/.accelerator/system-test-password \
  --totp-secret-file ~/.accelerator/system-test-totp > ~/.accelerator/id-token
TOKEN=$(cat ~/.accelerator/id-token)
```

Then register the use case. The [admin console](docs/guides/example-frontends.md) does the same with a form, signed in as yourself.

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

### 7. Upload documents

Upload to S3 under `documents/{useCaseId}/`, or on the use case's **Documents** page in the admin console; ingestion runs automatically. Documents can be PDF (including scanned), Word `.docx`, HTML, CSV, text or Markdown files ([document types](docs/guides/building-use-cases.md#document-types)). With the `bedrock-kb` backend, the Knowledge Base does the chunking and embedding (see [Choosing a Vector Store](docs/guides/choosing-a-vector-store.md#a-knowledge-base-the-platform-creates)).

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

### 8. Send your first query

```bash
curl -X POST "${API}/query?useCaseId=policy-assistant" \
  -H "Authorization: Bearer ${TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{"query": "What is the annual leave policy?"}'
```

The reply is JSON with the `answer`, the `sources` it came from and the judge's `judgeScore` ([asking a question](docs/api-reference.md#asking-a-question)). With the sample HR policy, the answer gives 25 days of annual leave a year, with up to 5 unused days carried over.

### 9. Try the example use cases

Small example use cases, at least one per runtime, answer from sample documents: an HR policy, an IT service desk guide, a travel and expenses policy and an airline policy. They're for learning and demos in dev, not production. Route A deployed them already. On route B, add them with three optional stacks:

| Stack | What it adds | Needed for |
|---|---|---|
| ExampleTools | An example AgentCore Gateway and a mock MCP server | The examples that call tools: the IT desk's opening hours, the expenses assistant and the airline assistants |
| UseCases | The example use cases, registered, with their sample documents uploaded | Every example |
| ExampleFrontends | A sign-in app client for the example chat app and admin console (`cognito` mode only) | Trying them in a browser |

[Example use cases](docs/examples/README.md#set-them-up) gives the order to deploy them in, then what to ask each one.

### Removing a deployment

`cdk destroy` keeps the buckets, tables and user pool so no data is lost by accident. To remove everything, so you can redeploy from scratch or stop paying for an idle environment, run the script without `--delete` first: it only lists what it would delete. With `--delete`, it deletes it, after you type the account ID:

```bash
python src/scripts/teardown_environment.py ${ENV}
python src/scripts/teardown_environment.py ${ENV} --delete
```

What it deletes and keeps: [Removing a deployment](docs/guides/deployment.md#removing-a-deployment). If it stalls or leaves the security group behind: [Teardown and Network Clean-up Failures](docs/runbooks/teardown-failures.md).

### Next

With it deployed, the [documentation table](#-documentation) above says where to go to use it, operate it and build on it.

---

## 📁 Project structure

The code is under `src/`: CDK infrastructure in `src/infra/`, one folder per Lambda in `src/services/`, and the example UIs in `src/frontend/`. Documentation is under `docs/`.

<details>
<summary>Full project structure</summary>

```
genai-platform-accelerator/
│
├── .claude/skills/                  ← Claude Code skills (see below)
├── .github/
│   ├── CODEOWNERS                   ← Maintainers review changes to the requirements
│   ├── dependabot.yml               ← Monthly PRs with minor and patch updates to the npm, pip and GitHub Actions dependencies
│   ├── ISSUE_TEMPLATE/              ← Issue forms for bugs, documentation problems and requirement work; questions go to Discussions
│   ├── pull_request_template.md     ← The PR description sections, the issue it closes and the spec check
│   └── workflows/                   ← CI (the verification gate on every PR), PR title check, release-please (automated releases)
├── .gitleaks.toml, .gitleaksignore  ← gitleaks settings: placeholders that look like secrets, and old findings it may ignore
├── CHANGELOG.md                     ← Every release and what changed in it, generated by release-please
├── CLAUDE.md                        ← Claude Code reads this automatically
├── CONTRIBUTING.md                  ← How to make a change: requirements and issues, branching, code and docs rules, commits, verification gate, PRs
├── docs/                            ← README.md is the documentation map
│   ├── architecture/                ← Overview, request flows, data flows, platform rules, AgentCore features, draw.io diagrams
│   │   └── adr/                     ← Architecture Decision Records (ADR-001 – ADR-027)
│   ├── api-reference.md             ← Endpoints, response shapes, async results, idempotency
│   ├── configuration.md             ← Full configuration reference
│   ├── design-envelope.md           ← What the accelerator is built for, its limits and prerequisites
│   ├── glossary.md                  ← The terms the docs use, in plain English
│   ├── requirements.md              ← Requirements: a summary of each one's status, then each with its acceptance criteria
│   ├── running-costs.md             ← Rough monthly costs for dev and small production
│   ├── security.md                  ← Controls, Landing Zone assumptions, secrets, audit records, gaps
│   ├── examples/
│   │   ├── README.md                ← Example use cases, covering every runtime: setting them up and trying them
│   │   ├── airline-assistant.md     ← The airline example: tools for the signed-in user, and personal data
│   │   ├── example-tools.md         ← The example Gateway and mock MCP server (ExampleTools stack)
│   │   └── sample-documents/        ← Sample HR policy, IT guide, expenses policy and airline policy the examples and system tests upload
│   ├── guides/                      ← How to deploy, build use cases, connect MCP servers, run, and test; README.md lists them
│   └── runbooks/                    ← What to do when something goes wrong in operation; README.md lists them
│
├── LICENSE                          ← Apache License 2.0
├── SECURITY.md                      ← How to report a vulnerability privately
├── release-please-config.json       ← Which files carry the version; current version in .release-please-manifest.json
│
└── src/                             ← All source code lives here
    ├── eval/                        ← Sample golden datasets for the nightly RAGAS evaluation: hr-assistant and hr-quick-answers
    │
    ├── frontend/
    │   ├── hitl-review/             ← Example React admin console, the HITL and Admin Portal: reviews, use cases and their documents (not production — shows how to call /hitl and /registry)
    │   ├── shared/                  ← Sign-in and config code both example UIs use
    │   └── use-case-chat/           ← Example React chat UI (not production — shows how to call /query, including async answers, and /sessions for past conversations)
    │
    ├── infra/                       ← CDK TypeScript — 5 platform stacks and 3 optional example stacks
    │   ├── bin/app.ts               ← Stack wiring and deploy order
    │   ├── config/env.ci.json       ← The config the gate and CI synthesise, with fake IDs
    │   ├── config/env.example.json  ← Copy to env.<env>.json, never commit
    │   ├── lib/
    │   │   ├── config.ts            ← TypeScript types for all config
    │   │   ├── constructs/          ← Use case constructs (SimpleRagUseCase, StrandsUseCase, ManagedAgentUseCase, MultiAgentPipeline), AcceleratorFunction, AcceleratorPrompt, SeedDocuments, ExampleGatewayTool
    │   │   ├── nag.ts               ← cdk-nag acknowledgements: the deliberate security trade-offs, each with its reason
    │   │   └── stacks/
    │   │       ├── example-frontends.ts ← The example frontends' own Cognito app client, in cognito mode (skip for prod)
    │   │       ├── example-tools.ts ← Example AgentCore Gateway and mock MCP server, for agentcoreGatewayId and mcpServers in dev and test (skip for prod)
    │   │       ├── foundation.ts    ← S3 (+ ingestion/feedback SQS queues), DynamoDB tables, OpenSearch Serverless or S3 Vectors (+ Bedrock Knowledge Base for bedrock-kb), ECR, AgentCore Memory
    │   │       ├── knowledge.ts     ← Retrieval, LLM-as-Judge, HITL escalation, feedback loop
    │   │       ├── observability.ts ← CloudWatch dashboard, alarms, eval and model lifecycle schedules
    │   │       ├── orchestration.ts ← REST API + routes, router, runtimes, registry, ingestion, eval
    │   │       ├── security.ts      ← WAF rules, Cognito, Guardrails, AgentCore Identity
    │   │       └── use-cases.ts     ← Example use cases — at least one per runtime (skip for prod)
    │   └── tests/                   ← CDK unit tests (Jest), one file per stack or construct
    │
    ├── scripts/
    │   ├── clean_up_network.py      ← Deletes the security groups a switch to public, or a teardown, left behind
    │   ├── clean_up_system_test.py  ← Deletes everything the system tests' use cases (or `--use-case`) left, except the test user
    │   ├── debug_lambda.py          ← Local Lambda invocation for VS Code debugger
    │   ├── frontend_config.py       ← Writes the example UIs' config.js from a deployment's stack outputs
    │   ├── get_test_token.py        ← Signs in a test user (SRP + MFA) and prints an API token
    │   ├── hooks/pre-push           ← The verification gate, run before every push (see CONTRIBUTING)
    │   ├── pr_spec_check.py         ← Fails a PR that closes requirement work without changing the spec (run by CI)
    │   ├── reingest_knowledge.py    ← Ingests every affected use case's documents again after a backend or embedding model change
    │   ├── requirements.py          ← Lists requirements by status, area or priority, writes the spec's summary, and checks it (part of the gate)
    │   ├── seed_knowledge_base.py   ← Manual KB seeding CLI
    │   ├── teardown_environment.py  ← Deletes a deployment completely, including resources kept on delete
    │   ├── tests/                   ← Unit tests for the scripts (pytest, mocked AWS clients)
    │   ├── type_check.py            ← Runs mypy on every Lambda, the shared utils and the scripts, one folder at a time (part of the gate)
    │   └── websocket_check.py       ← Signs in on the WebSocket API and checks a result is pushed (used by the WebSocket system test)
    │
    ├── tests/                       ← Tests against a deployed environment (pytest): system/ (api, runtimes, knowledge, checks, operations, network, use_cases) and optional load/
    │
    └── services/
        ├── agent-dispatcher/        ← SFN task: dispatches to the strands, managed-agent or pipeline runtime
        ├── agent-failure-handler/   ← SFN catch: writes FAILED to asyncResultsTable + WebSocket push
        ├── async-postprocessor/     ← SFN task: judge + cache + audit + WebSocket push after async run
        ├── circuit-breaker/         ← AppConfig feature flags + kill switch
        ├── documents/               ← A use case's documents (list, upload URL, delete), reviewed answers and golden dataset, for administrators
        ├── evaluation/              ← Nightly RAGAS-style quality scoring
        ├── example-gateway-tool/    ← get_office_hours and get_my_staff_number tools behind the example AgentCore Gateway (ExampleTools stack)
        ├── example-mcp-server/      ← Mock travel and expenses rates MCP server on a function URL (ExampleTools stack)
        ├── feedback-loop/           ← Correction indexer → vector store (or a document synced into Bedrock KB)
        ├── hitl-notifier/           ← Expert + user email notifications
        ├── hitl-review-api/         ← Human reviewer REST API
        ├── inbound-rag/             ← kNN retrieval (OpenSearch Serverless, S3 Vectors, or Bedrock KB filtered by use case)
        ├── ingestion/               ← S3-triggered chunking + embedding + indexing (or Bedrock KB metadata + sync)
        ├── knowledge-index/         ← Moves a use case's documents when its index changes; reports indexes no use case uses, daily
        ├── llm-judge/               ← Response validation (Claude Haiku); optional BKB independent grounding
        ├── model-lifecycle/         ← Daily check that no Bedrock model in use is being retired; emails the alert topic
        ├── oidc-authorizer/         ← JWT authorizer: REST API for OIDC, WebSocket $connect for Cognito and OIDC
        ├── pipeline-executor/       ← Sequential multi-agent chaining (pipeline runtime)
        ├── pre-validation/          ← Comprehend language and PII checks before any model call
        ├── quality-exception/       ← HITL SFN first step — writes DDB review record
        ├── query-status/            ← GET /query/{requestId} polling endpoint
        ├── runtime-router/          ← Master controller — entry point for all queries
        ├── runtimes/
        │   ├── simple-rag/          ← Document Q&A with streaming + conversation
        │   └── strands/             ← Delegates to a Strands agent Lambda or AgentCore Runtime
        ├── semantic-cache/          ← Namespace-aware embedding cache
        ├── sessions/                ← GET /sessions, GET and DELETE /sessions/{id} — the caller's conversations; DELETE is GDPR Article 17 erasure
        ├── shared/src/utils.py      ← THE key file — Logger, Tracer, Metrics,
        │                               invoke_model, ConversationStore, CostEnforcer
        ├── use-case-deletion/       ← Deletes a deregistered use case and its data for good, in the background, for administrators
        ├── use-case-registry/       ← CRUD API for registered use cases
        ├── use-cases/airline-tools/     ← The airline example's tools: flight status, and the user's own bookings, travellers, seats, new bookings and cancellations (<appName>-example-tool-* Lambdas on the example Gateway)
        ├── use-cases/research-assistant/← Deployed Strands agent example (<appName>-strands-research-assistant Lambda)
        ├── ws-handler/              ← WebSocket $connect / $disconnect
        └── conftest.py / pytest.ini
```

</details>

---

## ⚡ Claude Code skills

Using Claude Code is optional: nothing in the platform depends on it. If you do use it, the repository is set up as a worked example of Claude Code speeding up work on a CDK/Lambda codebase. It reads `CLAUDE.md` for the architecture and conventions, and the [skills](https://code.claude.com/docs/en/skills) in `.claude/skills/` handle common extension tasks without you explaining the codebase each time. In a Claude Code session started in the repository folder, type a skill with what it should work on, such as `/explain src/services/semantic-cache/src/handler.py`, or describe the task and Claude Code picks the matching skill; type `/` to list them. [Claude Code skills](docs/guides/claude-code-skills.md) says what each one needs, what it costs and what Claude Code can run on its own.

| Skill | What it does |
|---|---|
| `/add-config-field` | Adds or changes a config field, with its checks, tests, example config and docs |
| `/add-lambda` | Scaffolds a Lambda following the project's conventions, with its test file |
| `/add-runtime` | Scaffolds a new runtime adapter (LangGraph, CrewAI) alongside the existing four |
| `/add-use-case` | Asks what the use case is for, recommends a runtime and builds the registry JSON, `curl` and S3 upload commands |
| `/debug-request` | Traces a `requestId` through logs, DynamoDB and X-Ray |
| `/deploy` | Pre-flight checks, then the deploy commands in stack order and system tests |
| `/explain` | Explains a file, concept or request flow |
| `/golden-dataset` | Builds an evaluation dataset and runs an evaluation |
| `/test-plan` | Works out which unit and system tests a change needs, with the commands and a rough cost |
| `/test-prompt` | Tests a Bedrock Prompt Management prompt version before it goes live |
| `/troubleshoot-ingestion` | Finds why a document isn't appearing in RAG results |
| `/update-model` | Replaces a default model, such as one Bedrock is retiring, or adds, removes or replaces an allowed model or a prompt router's model, in the config, registry, fallbacks and docs |
| `/write-test` | Writes unit tests for a Lambda handler |

---

## 🚦 Status and feedback

The accelerator is a public alpha: an open-source starting point, not a finished product, and still before version 1.0. Settings and API fields can change between releases, and the [changelog](CHANGELOG.md) marks every breaking change. It has been deployed to a dev account and tested end to end with the [system tests](docs/guides/testing.md#system-tests), but not yet run in production. Options not yet tested on a deployment have an [untested-path issue](../../issues?q=is%3Aissue+is%3Aopen+label%3Auntested-path), and known bugs are tracked as [issues](../../issues?q=is%3Aissue+is%3Aopen+label%3Abug). The [requirements](docs/requirements.md) say what's built and what's still to do. There's no support agreement.

Feedback is very welcome, all on GitHub:

- **Bugs and documentation problems:** open an [issue](../../issues/new/choose); the forms ask for what's needed to reproduce it.
- **Questions, ideas and how it went for you:** start a [discussion](../../discussions). Whether Getting started worked, in which Region and network mode, and what was confusing, helps most.
- **Security vulnerabilities:** report them privately, as [SECURITY.md](SECURITY.md) explains, never in an issue.

---

## 🤝 Contributing

**Contributing:** fork the repository and open a pull request. If your change affects what's deployed or how it behaves in AWS, test it in your own AWS account and include the results ([testing in AWS](CONTRIBUTING.md#testing-in-aws)).

**Running your own:** use a release in your own AWS accounts. You're responsible for its configuration, deployment, upgrades, security and costs. Keep private configuration in a private repository, not a public fork ([your own copy](docs/guides/deployment.md#your-own-copy)).

Contributions are welcome. [CONTRIBUTING.md](CONTRIBUTING.md) takes you from agreeing a change to opening a pull request, including from a fork. To find something to work on, look for issues marked [help wanted](../../issues?q=is%3Aissue+is%3Aopen+label%3A%22help+wanted%22), or see the [Roadmap](https://github.com/orgs/cloud-accelerators/projects/3) for what's planned and in what order ([how the Roadmap works](docs/guides/maintaining.md#the-roadmap-labels-and-milestones)). Comment on an issue before you start work on it. For anything larger than a fix that doesn't have an issue, open an issue or a discussion first, so the approach can be agreed before you build it.

---

## 📄 Licence

Licensed under the [Apache License 2.0](LICENSE). You can use, change and redistribute it, including commercially, under the terms of the licence.
