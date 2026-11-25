# GenAI Platform Accelerator

[![License](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)

A structured starting point for enterprise GenAI on AWS — deploy it, learn from it, adapt what fits, replace what doesn't.

---

## 🎯 What it is

The GenAI Platform Accelerator is a **platform for running AI assistants on AWS**. You deploy it once into your own AWS account, and it provides the foundational layers that every assistant needs: secure access, routing, the AI patterns themselves, your knowledge, answer checking, and cost and quality controls. Each new assistant, such as an HR assistant for staff or a product help assistant for customers, is then registered on the platform rather than built from scratch, and gets all of those layers automatically.

![GenAI Platform Accelerator platform layers. Client applications (web or intranet apps, chat apps, other systems) call the platform, whose layers run top to bottom: entry and sign-in (REST and WebSocket API, AWS WAF, Cognito or your own identity provider); runtime router (budget check, semantic cache, use case registry); runtimes, per use case (Simple RAG, Strands agent, Managed agent, Pipeline); knowledge and models (Amazon Bedrock models, a vector store in S3 Vectors, OpenSearch Serverless or Bedrock Knowledge Bases, AgentCore Memory); and checks (Bedrock Guardrails, LLM-as-Judge, human review). Across every assistant: cost controls, a nightly evaluation of the AI model's answers, observability, and an audit record of every request.](docs/architecture/accelerator-layers.drawio.svg)

Each box is described in [docs/architecture/](docs/architecture/), with request and data flow diagrams.

### The foundational layers

Terms such as RAG, semantic cache and LLM-as-Judge are explained in the [glossary](docs/requirements.md#glossary).

| Layer | What it provides | Why you want it |
|---|---|---|
| **Entry and sign-in** | One REST and WebSocket API for every assistant, behind AWS WAF, with sign-in through Cognito (with MFA) or your own identity provider, or IAM and API keys for other systems. Answers can stream over the WebSocket as they're written | Only approved people and systems can reach any assistant, and there's one front door to secure and monitor instead of one per assistant |
| **Runtime router** | For every request: a check against the user's and the assistant's daily token budget, a semantic cache that answers repeated questions, and the registry that holds each assistant's settings | Spend is capped before any AI model is called, repeated questions cost almost nothing, and a new assistant is a registration through the API, with no code or redeploy |
| **Runtimes** | Four ways for an assistant to work, chosen per assistant: Simple RAG (answers from your documents), a Strands agent (reasons and calls tools, including MCP servers and AgentCore Gateway tools), a managed agent (an agent defined only by settings, run on AgentCore Harness, that searches your documents and calls AgentCore Gateway tools) and Pipeline (chains assistants, each step feeding the next) | Each assistant uses the pattern it needs without anyone building it, and can switch pattern without a redeploy |
| **Knowledge and models** | Amazon Bedrock models (Claude by default, changed in config), automatic ingestion of your documents, including PDF, Word, HTML and CSV files, into a vector store (S3 Vectors, OpenSearch Serverless or Bedrock Knowledge Bases), and AgentCore Memory for conversations | Upload documents and they become searchable; models can change without code changes; assistants remember the conversation |
| **Checks** | Bedrock Guardrails (blocked topics, personal data, prompt attacks), an LLM-as-Judge that scores answers from documents against their sources, and human review for low-scoring answers | Wrong or unsafe answers are caught before users see them, and experts' corrections are fed back into the assistant's knowledge |
| **Across every assistant** | Daily token budgets per user, per assistant and overall; a nightly evaluation of the AI model's answers against a golden dataset ([RAGAS](docs/runbooks/ragas-evaluation.md#what-ragas-is)-style or Bedrock Model Evaluation), with alerts when scores drop; tracing and metrics (X-Ray, CloudWatch); and an audit record of every request (see [Security](docs/security.md#audit-records)) | You can see what each assistant costs and how its answers are judged, notice when the model's answers get worse, and show who asked what |

### Why a platform

Without one, each team that builds an assistant has to rebuild the same things: sign-in, spending limits, answer checking, human review, audit and monitoring. That's slow, every assistant ends up doing it differently, and nobody can see across them. With the platform, those layers are built once and work the same way for every assistant, so teams spend their time on what makes their assistant useful: its instructions, its documents and the questions it's tested with.

**An example.** HR uploads its policy documents and registers an "HR assistant" with a name, instructions for the AI and where its documents are. When a member of staff asks "How many days of annual leave do I get?" from your intranet, the platform checks who they are and their daily allowance, searches the HR documents, has an AI model write the answer, has a second model check it against the documents, and returns it with its sources. If the check fails, an HR expert reviews it first. Every step is recorded.

**What it isn't.** It isn't a chat app: it's an API, and you build the screens your users see (example apps are included to start from). And it isn't a hosted service: it runs in your AWS account, and you own and operate it. Nor is it a finished product: it's a working starting point that you adapt, swapping, removing or extending any layer to fit your compliance needs, scale and organisation.

**What you still need to build:**

- Your UI or client application — the platform is an API (REST and WebSocket); the `src/frontend/` examples show how to call it but are not production systems
- The actual use cases — system prompts, knowledge bases, evaluation datasets
- Your own integrations (data sources, auth providers, downstream systems)
- Production hardening for your specific scale and compliance requirements
- Before a customer-facing use case: the extra controls in [ADR-022](docs/architecture/adr/ADR-022-use-case-audience.md), such as a customer sign-in kept apart from staff sign-in, caching per user, telling users they're talking to AI, and erasing all of a user's data. They're designed but not built yet; the [requirements](docs/requirements.md#2-phasing--priorities) list them

**Who it's for:**

| Who | What it gives you | Start with |
|---|---|---|
| Platform and cloud teams | A governed AI layer you run once and offer to every team in the organisation, instead of each team building its own | [Design Envelope](docs/design-envelope.md), then the quickest path in [Getting started](#-getting-started) |
| Teams building an assistant | Register an assistant, upload its documents and call one API; sign-in, budgets, answer checks and human review come with it | [Example use cases](docs/examples/README.md), [Building use cases](docs/guides/building-use-cases.md), [API reference](docs/api-reference.md) |
| Architects and security reviewers | The design decisions and their trade-offs, the security controls, and what your Landing Zone must provide | [Architecture](docs/architecture/README.md), [Security](docs/security.md), the [ADRs](docs/architecture/adr/README.md) |
| Engineers learning GenAI on AWS | Real patterns, end to end: retrieval-augmented answers, agents on AgentCore, guardrails, evaluation and human review, deployable to a dev account | The quickest path in [Getting started](#-getting-started), then [Architecture](docs/architecture/README.md) |

### Models

At runtime, the platform calls Amazon Bedrock using the [Converse API](https://docs.aws.amazon.com/bedrock/latest/userguide/conversation-inference.html), which is model-agnostic. The models are settings, `bedrockModelId` for answers and `judgeModelId` for the judge, each with a fallback that's called first while it keeps failing: point them at any Bedrock-supported model (Titan, Llama, Mistral, Command, or any Claude variant) with a config change and redeploy, or change them in AppConfig without one — no code changes needed. A use case can choose its own model, from the models the deployment allows (`allowedModelIds`).

Bedrock retires models over time, and a retired model makes every call fail, so the platform checks every model it uses each day and emails the alert address when one is scheduled for retirement — see [Retirement alerts](docs/runbooks/bedrock-model-access.md#retirement-alerts). Check a model is Active before you switch to it ([Model lifecycle](docs/runbooks/bedrock-model-access.md#model-lifecycle--models-are-retired-over-time)).

---

## 📚 Documentation

**Deciding whether it fits**
- [Architecture](docs/architecture/README.md): overview, [request flows](docs/architecture/request-flows.md), [data flows](docs/architecture/data-flows.md), [AgentCore features](docs/architecture/agentcore.md) and the [decision records (ADRs)](docs/architecture/adr/README.md)
- [Design Envelope](docs/design-envelope.md): what it's built for, scale and latency targets, availability, prerequisites, and what it doesn't own
- [Requirements](docs/requirements.md): what's built and what's planned, with priorities and a permanent ID for each requirement
- [Running costs](docs/running-costs.md): rough monthly costs for dev and small production
- [Security](docs/security.md): built-in controls, what your Landing Zone provides, secrets, audit records, gaps and regulated data

**Deploying it**
- [Configuration reference](docs/configuration.md): every `env.dev.json` field, with network, auth and vector store options compared
- [Deployment guide](docs/guides/deployment.md): what to set up first, what `cdk deploy` does for you, the first deploy and what to do after it, updating, cleaning up and removing a deployment
- [Getting started](#-getting-started), below: the steps in order

**Building on it**
- [API reference](docs/api-reference.md): every endpoint's request and response, async answers, conversations, human review, and every field a use case can have
- [Choosing a runtime](docs/guides/choosing-a-runtime.md): `simple-rag`, `strands`, `managed-agent` and `pipeline` compared, and when to use each
- [Building use cases](docs/guides/building-use-cases.md): building each runtime, CDK constructs, WebSocket push, the judge, prompts and updating a use case
- [Example frontends](docs/guides/example-frontends.md): the example chat app and admin console, and running them against a deployment
- [Example use cases](docs/examples/README.md): at least one per runtime, with a sample HR policy, IT service desk guide and travel and expenses policy
- [Connecting an MCP server](docs/guides/connecting-an-mcp-server.md): what the platform expects of an MCP server, designing its tools, keeping its key in Secrets Manager and giving it to agents
- [Intelligent prompt routing](docs/guides/intelligent-prompt-routing.md): defining prompt routers and choosing one per use case

**Running it**
- [Alarms and metrics](docs/guides/alarms-and-metrics.md): every alarm, the metric and dimensions it watches, and the other alert emails
- [Runbooks](docs/runbooks/README.md): 15 runbooks for what goes wrong in operation, from model failover and exhausted budgets to ingestion failures, guardrail false positives, security incidents, failed deploys and stalled teardowns

**Changing it**
- [Claude Code skills](#-claude-code-skills), below
- [CONTRIBUTING.md](CONTRIBUTING.md): branching, commits, the verification gate and pull requests
- [Testing guide](docs/guides/testing.md): unit, system and load tests, and what a change needs

---

## 💰 Running costs

A rough guide, not a quote: about $17–101/month for a low-traffic dev deployment with `serviceNetwork: "public"` (~$61–146 with `vpc`, plus a NAT or other egress), and ~$1,400–2,800/month for small production at ~5,000 questions a day. Most of it is the AI models, at about $0.015–0.03 for each question they answer. OpenSearch Serverless adds at least ~$350/month, and the nightly evaluation roughly $8–100/month for each use case with a golden dataset, depending on how many questions it has. Token budgets cap spend before any model is called. The breakdown and assumptions are in [Running costs](docs/running-costs.md).

---

## 🔒 Security

Every AWS service call is authenticated by the Lambdas' IAM roles, so the platform stores no AWS credentials. [Security](docs/security.md) covers the built-in controls, what your Landing Zone is expected to provide, where sensitive values are kept, audit records, what isn't provided yet (such as customer-managed KMS keys) and regulated data.

---

## ✅ Prerequisites

- An AWS account. For a first try, nothing else: `serviceNetwork: "public"` needs no VPC ([service network](docs/configuration.md#service-network)). For production, an existing Landing Zone (a VPC with private subnets and egress, IAM Identity Center, CloudTrail) and a separate account for each environment ([one account per environment](docs/configuration.md#one-account-per-environment))
- Node.js 20.11+ and Python 3.12+
- AWS CLI configured with credentials for your target account
- Docker, running when you deploy: CDK builds some Lambda packages and the Strands agent's container image in it
- Bedrock models enabled once in the target account — see [Bedrock Model Access](docs/runbooks/bedrock-model-access.md#first-time-model-access)
- *Optional:* VS Code with the Claude Code extension, to use the project's [Claude Code skills](#-claude-code-skills)

---

## 🚀 Getting started

These are the steps in order. Run every command from the repository root. The [deployment guide](docs/guides/deployment.md) is the full version: what to set up first, what `cdk deploy` does for you, what to do after the first deploy, and how to update, clean up and remove a deployment. If a stack fails or rolls back, see [CDK Deploy Failures](docs/runbooks/cdk-deploy-failures.md) before retrying.

**Quickest path to a working platform, in a dev account:** do steps 1–4 with `serviceNetwork` set to `"public"`, so no VPC is needed; step 3 sets the variables these commands use. Deploy Foundation and the example tools (an AgentCore Gateway and a mock MCP server) first, and print the Gateway's ID and the MCP server's `mcpServers` entry:

```bash
(cd src/infra && npx cdk deploy ${STACK}Foundation-${ENV} ${STACK}ExampleTools-${ENV} --context env=${ENV})
aws cloudformation describe-stacks --stack-name ${STACK}ExampleTools-${ENV} --query "Stacks[0].Outputs[?OutputKey=='ExampleGatewayId'].OutputValue" --output text
aws cloudformation describe-stacks --stack-name ${STACK}ExampleTools-${ENV} --query "Stacks[0].Outputs[?OutputKey=='ExampleMcpServerConfig'].OutputValue" --output text
```

This quick path is for a dev account only: it deploys the example stacks, ExampleTools, ExampleFrontends (in `cognito` mode) and UseCases, which never go in production ([stack order](docs/guides/deployment.md#stack-order)). Set `agentcoreGatewayId` in `env.dev.json` to that ID, and add the entry to `mcpServers` (`"mcpServers": [ <the entry> ]`). Then deploy the rest, including the example use cases, and run the system tests. They create a test user, upload the sample documents and golden dataset, and check every runtime, a Gateway tool, an MCP server tool, human review and the network setup end to end:

```bash
(cd src/infra && npx cdk deploy --all --context env=${ENV})
pytest src/tests/system --env ${ENV} -v -rs
```

Steps 5–9 are the path to your own first use case. If you took the quickest path, the stacks are already deployed: start at step 6.

### 1. Clone

```bash
git clone https://github.com/YOUR_ORG/genai-platform-accelerator.git
cd genai-platform-accelerator
```

### 2. Configure your environment

```bash
cp src/infra/config/env.example.json src/infra/config/env.dev.json
```

Open `env.dev.json` and fill in the infrastructure config:

| Field | What to put |
|---|---|
| `region` | *(optional, default: the Region from your AWS setup — `AWS_REGION` or `aws configure`)* The AWS Region to deploy to; set it to pin this config to one Region. Check the Bedrock models you'll use are available there |
| `appName` | *(optional, default `genai-accelerator`)* The deployment's name: every resource name starts with it. Choose it before the first deploy; changing it later means a teardown and redeploy |
| `serviceNetwork` | `"public"` for a first try or dev: the Lambdas run outside any VPC, so no VPC, subnets or NAT are needed, and also set `agentcoreInVpc` to `false`. `"vpc"` (the default) runs them in your VPC's private subnets ([service network](docs/configuration.md#service-network)) |
| `vpcId`, `vpcCidrBlock`, `privateSubnetIds`, `availabilityZones`, `privateSubnetRouteTableIds` | With `"vpc"` only: your Landing Zone VPC and its CIDR block, and at least two private subnets with their Availability Zones and route tables ([how to find them](docs/configuration.md#infrastructure)) |
| `networkMode` | `regional-waf` (default), `private`, or `private-alb-waf` |
| `authMode` | `cognito` (default), `oidc`, `iam`, or `api-key` |
| `alarmEmailAddress` | Where platform alerts go |
| `hitlNotificationEmail` | Where human review requests go |
| `hitlReviewUrl` | *(optional)* Your reviewer UI's URL — review emails link to `?reviewId=…` on it |

`env.dev.json` holds infrastructure config only, and is in `.gitignore` — don't commit it. Use cases aren't defined here; they're registered at runtime via the `/registry` API (step 6). Every field is in the [configuration reference](docs/configuration.md). Commands in the docs take your deployment's names from this file (step 3); in the text, `<appName>` stands for your `appName`.

### 3. Install dependencies

From the repository root (not a sub-folder — see [why](docs/guides/deployment.md#installing-dependencies)). `npm ci` also installs the CDK command-line tool, which you run as `npx cdk`; the Python environment is for the scripts and tests:

```bash
npm ci
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
```

Then, signed in to AWS for the target account, set the variables the commands in these docs use for your deployment's names. Do this once per terminal, from the repository root in the virtual environment (`dev` is the environment; use yours):

```bash
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py dev --shell)"
```

It sets `ENV`, `REGION`, `ACCOUNT`, `APP` (your `appName`, so `${APP}-metrics` is the metrics table) and `STACK` (the start of every stack name, so `${STACK}Orchestration-${ENV}` is the Orchestration stack).

### 4. Bootstrap CDK (first time only)

```bash
(cd src/infra && npx cdk bootstrap aws://${ACCOUNT}/${REGION})
```

Then check the account has an API Gateway CloudWatch Logs role for the Region, or the Orchestration deploy fails, and that Bedrock model access is set up: see [Once per account and Region](docs/guides/deployment.md#once-per-account-and-region).

### 5. Deploy

With Docker running, deploy the five platform stacks, by name: never `--all` outside dev, since it also deploys the example stacks ([stack order](docs/guides/deployment.md#stack-order)). `cdk deploy` packages the code, builds the Strands agent's container image, uploads them and has CloudFormation create each stack in order ([what it does for you](docs/guides/deployment.md#what-cdk-deploy-does-for-you)). A first deploy takes about 20–30 minutes.

```bash
(cd src/infra && npx cdk deploy ${STACK}Foundation-${ENV} ${STACK}Security-${ENV} ${STACK}Knowledge-${ENV} ${STACK}Orchestration-${ENV} ${STACK}Observability-${ENV} --context env=${ENV})
```

When it finishes, `cdk deploy` prints each stack's outputs. The Orchestration stack's `ApiEndpoint` is the API's address, used below as `{API_ENDPOINT}`. To look it up later:

```bash
aws cloudformation describe-stacks --region ${REGION} --stack-name ${STACK}Orchestration-${ENV} \
  --query "Stacks[0].Outputs[?OutputKey=='ApiEndpoint'].OutputValue" --output text
```

Then work through [After the first deploy](docs/guides/deployment.md#after-the-first-deploy): confirm the two subscription emails, get a token, make yourself an administrator, upload a golden dataset, and run the system tests. To deploy later changes, see [Updating a deployment](docs/guides/deployment.md#updating-a-deployment).

### 6. Register your first use case

Use cases are registered at runtime — no redeployment needed. If you deployed the example use cases (the quickest path above does), `hr-assistant` is already registered and this returns `409`: skip to step 7. `{TOKEN}` is an ID token for a Cognito user in the `admins` group; only administrators can register use cases. If you've run the system tests, they created a test user in that group, and this prints its token (valid for an hour):

```bash
POOL=$(aws cloudformation describe-stacks --region ${REGION} --stack-name ${STACK}Security-${ENV} --query "Stacks[0].Outputs[?OutputKey=='UserPoolId'].OutputValue" --output text)
CLIENT=$(aws cloudformation describe-stacks --region ${REGION} --stack-name ${STACK}Security-${ENV} --query "Stacks[0].Outputs[?OutputKey=='UserPoolClientId'].OutputValue" --output text)
python src/scripts/get_test_token.py --region ${REGION} --user-pool-id $POOL --client-id $CLIENT \
  --username system-test@example.com --password-file ~/.accelerator/system-test-password \
  --totp-secret-file ~/.accelerator/system-test-totp
```

Otherwise, [Signing in for the first API calls](docs/guides/deployment.md#signing-in-for-the-first-api-calls) shows how to create a user and get a token, and [Administrators and reviewers](docs/guides/deployment.md#administrators-and-reviewers) how to add them to `admins`. The [admin console](docs/guides/example-frontends.md) registers use cases with a form instead.

```bash
curl -X POST https://{API_ENDPOINT}/registry \
  -H "Authorization: Bearer {TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{
    "useCaseId": "hr-assistant",
    "displayName": "HR Assistant",
    "runtime": "simple-rag",
    "allowedGroups": ["*"],
    "knowledgeIndexName": "hr-knowledge",
    "systemPrompt": "You are a helpful HR assistant. Answer only from the provided HR policy documents.",
    "judgeConfidenceThreshold": 4
  }'
```

### 7. Upload documents

Upload to S3 under `documents/{useCaseId}/`; ingestion runs automatically. With the `bedrock-kb` backend, the Knowledge Base does the chunking and embedding (see [Knowledge Base setup](docs/configuration.md#vector-store-retrieval-backend)).

```bash
aws s3 cp ./your-docs/ \
  s3://${APP}-knowledge-${ACCOUNT}-${REGION}/documents/hr-assistant/ \
  --recursive
```

### 8. Send your first query

```bash
curl -X POST "https://{API_ENDPOINT}/query?useCaseId=hr-assistant" \
  -H "Authorization: Bearer {TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{"query": "What is the annual leave policy?"}'
```

To check the whole deployment end to end, including human review, run the system tests: see the [testing guide](docs/guides/testing.md#system-tests).

### 9. Try the example use cases

Small example use cases show each runtime working with the sample HR policy, IT service desk guide, travel and expenses policy and airline policy in [`docs/examples/sample-documents/`](docs/examples/sample-documents/). They're for learning and demos, not production. Register them by hand through the API, or deploy the optional UseCases stack, which registers them from CDK code, with two of them set up differently and more of its own:

| Use case | Runtime | What it shows | By hand | UseCases stack |
|---|---|---|---|---|
| `hr-assistant` | `simple-rag` | Synchronous document Q&A: retrieval, an answer from the HR policy, the judge's score and the semantic cache | ✓ | ✓, with its prompt in Bedrock Prompt Management |
| `research-assistant` | `strands` | An agent searching its documents, answering asynchronously (`202`, then `GET /query/{requestId}`) | ✓, in the shared AgentCore container | ✓, in its own Lambda with its own code and tools |
| `hr-summarizer` | `simple-rag` | A step that rewrites a draft answer for an employee, using no documents of its own | ✓ | ✓ |
| `hr-policy-with-summary` | `pipeline` | `hr-assistant`, then `hr-summarizer`, chained in one request | ✓ | ✓ |
| `general-assistant` | `strands` | An agent answering from the model's own knowledge, with the judge off | — | ✓ |
| `hr-policy-agent` | `managed-agent` | An agent defined only by settings, on AgentCore Harness, answering from the HR policy | — | ✓ |
| `it-service-desk` | `managed-agent` | The kind of agent once built on Bedrock Agents: answers from the IT service desk guide, and with the ExampleTools stack's Gateway as `agentcoreGatewayId` gets the desk's opening hours from an AgentCore Gateway tool | — | ✓ |
| `expenses-assistant` | `strands` | An agent combining a travel and expenses policy with rates from an MCP server; only with the ExampleTools stack's mock MCP server in `mcpServers` | — | ✓ |
| `airline-assistant`, `airline-assistant-managed` | `strands`, `managed-agent` | A customer assistant built twice on the same tools: flight status and fares, and the signed-in user's own bookings and travellers, seat changes, new bookings and cancellations, with passport details kept out of the conversation, from tools that know who the user is only from the platform's signed caller assertion; only with `agentcoreGatewayId` | — | ✓ |

[Example use cases](docs/examples/README.md) covers both routes. Use one or the other: they register use cases with the same IDs.

### Removing a deployment

`cdk destroy` keeps the buckets, tables and user pool so no data is lost by accident. To remove everything, so you can redeploy from scratch or stop paying for an idle environment:

```bash
python src/scripts/teardown_environment.py ${ENV}            # dry run: lists what would be deleted
python src/scripts/teardown_environment.py ${ENV} --delete   # deletes, after you type the account ID
```

What it deletes and keeps: [Removing a deployment](docs/guides/deployment.md#removing-a-deployment). If it stalls or leaves the security group behind: [Teardown and Network Clean-up Failures](docs/runbooks/teardown-failures.md).

---

## 📁 Project structure

The code is under `src/`: CDK infrastructure in `src/infra/`, one folder per Lambda in `src/services/`, and the example UIs in `src/frontend/`. Documentation is under `docs/`.

<details>
<summary>Full project structure</summary>

```
genai-platform-accelerator/
│
├── .claude/skills/                  ← Claude Code skills (see below)
├── .github/workflows/               ← PR title check + release-please (automated releases)
├── CLAUDE.md                        ← Claude Code reads this automatically
├── CONTRIBUTING.md                  ← Branching, commits, releases, verification gate, PR process, comment standard
├── docs/
│   ├── architecture/                ← Overview, request flows, data flows, AgentCore features, draw.io diagrams
│   │   └── adr/                     ← Architecture Decision Records (ADR-001 – ADR-025)
│   ├── api-reference.md             ← Endpoints, response shapes, async results, idempotency
│   ├── configuration.md             ← Full configuration reference
│   ├── design-envelope.md           ← What the accelerator is built for, its limits and prerequisites
│   ├── requirements.md              ← Requirements, what's built and what's still to do
│   ├── running-costs.md             ← Rough monthly costs for dev and small production
│   ├── security.md                  ← Controls, Landing Zone assumptions, secrets, audit records, gaps
│   ├── examples/
│   │   ├── README.md                ← Example use cases, covering every runtime, by hand or with the UseCases stack
│   │   └── sample-documents/        ← Sample HR policy, IT guide and expenses policy the examples and system tests upload
│   ├── guides/alarms-and-metrics.md ← Every alarm, the metric and dimensions it watches, other alert emails
│   ├── guides/building-use-cases.md ← Building each runtime, CDK constructs, WebSocket, judge, prompts
│   ├── guides/choosing-a-runtime.md ← simple-rag, strands, managed-agent and pipeline compared, and when to use each
│   ├── guides/connecting-an-mcp-server.md ← Building or connecting an MCP server for the agents' tools
│   ├── guides/deployment.md         ← Account settings, stack order, post-deploy steps, full teardown
│   ├── guides/example-frontends.md  ← What the example UIs do and how to run them against a deployment
│   ├── guides/intelligent-prompt-routing.md ← Defining prompt routers and choosing one per use case
│   ├── guides/testing.md            ← Unit and system tests: setup, how to run and debug them, what a change needs
│   └── runbooks/                    ← Operational runbooks (15 topics)
│
├── release-please-config.json       ← Which files carry the version; current version in .release-please-manifest.json
│
└── src/                             ← All source code lives here
    ├── eval/hr-assistant/golden-dataset.jsonl  ← Sample golden dataset for hr-assistant's nightly RAGAS evaluation
    │
    ├── frontend/
    │   ├── hitl-review/             ← Example React admin console, the HITL and Admin Portal: reviews, use cases and their documents (not production — shows how to call /hitl and /registry)
    │   ├── shared/                  ← Sign-in and config code both example UIs use
    │   └── use-case-chat/           ← Example React chat UI (not production — shows how to call /query, including async answers, and /sessions for past conversations)
    │
    ├── infra/                       ← CDK TypeScript — 6 stacks
    │   ├── bin/app.ts               ← Stack wiring and deploy order
    │   ├── config/env.example.json  ← Copy to env.dev.json, never commit
    │   ├── lib/
    │   │   ├── config.ts            ← TypeScript types for all config
    │   │   ├── constructs/          ← SimpleRagUseCase, StrandsUseCase, MultiAgentPipeline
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
        ├── evaluation/              ← Nightly RAGAS-style or Bedrock Model Evaluation quality scoring
        ├── example-gateway-tool/    ← get_office_hours and get_my_staff_number tools behind the example AgentCore Gateway (ExampleTools stack)
        ├── example-mcp-server/      ← Mock travel and expenses rates MCP server on a function URL (ExampleTools stack)
        ├── feedback-loop/           ← Correction indexer → vector store (or a document synced into Bedrock KB)
        ├── hitl-notifier/           ← Expert + user email notifications
        ├── hitl-review-api/         ← Human reviewer REST API
        ├── inbound-rag/             ← kNN retrieval (OpenSearch Serverless, S3 Vectors, or Bedrock KB filtered by use case)
        ├── ingestion/               ← S3-triggered chunking + embedding + indexing (or Bedrock KB metadata + sync)
        ├── llm-judge/               ← Response validation (Claude Haiku); optional BKB independent grounding
        ├── model-lifecycle/         ← Daily check that no Bedrock model in use is being retired; emails the alert topic
        ├── oidc-authorizer/         ← JWT authorizer: REST API for OIDC, WebSocket $connect for Cognito and OIDC
        ├── pipeline-executor/       ← Sequential multi-agent chaining (pipeline runtime)
        ├── pre-validation/          ← Rekognition + Comprehend quality gates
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
        ├── knowledge-index/         ← Moves a use case's documents when its index changes; reports indexes no use case uses, daily
        ├── use-case-registry/       ← CRUD API for registered use cases
        ├── use-cases/research-assistant/ ← Deployed Strands agent example (<appName>-strands-research-assistant Lambda)
        ├── use-cases/airline-tools/  ← The airline example's tools: flight status, and the user's own bookings, travellers, seats, new bookings and cancellations (<appName>-example-tool-* Lambdas on the example Gateway)
        ├── ws-handler/              ← WebSocket $connect / $disconnect
        └── conftest.py / pytest.ini
```

</details>

---

## ⚡ Claude Code skills

Using Claude Code is optional: nothing in the platform depends on it. If you do use it, the repository is set up as a worked example of Claude Code speeding up work on a CDK/Lambda codebase. It reads `CLAUDE.md` for the architecture and conventions, and the [skills](https://code.claude.com/docs/en/skills) in `.claude/skills/` handle common extension tasks without you explaining the codebase each time. Type `/` to list them, or describe the task and Claude Code picks the matching skill.

| Skill | What it does |
|---|---|
| `/add-use-case` | Picks the runtime and builds the registry JSON, `curl` and S3 upload commands |
| `/add-lambda` | Scaffolds a Lambda following the project's conventions, with its test file |
| `/add-runtime` | Scaffolds a new runtime adapter (LangGraph, CrewAI) alongside the existing three |
| `/deploy` | Pre-flight checks, then the deploy commands in stack order and system tests |
| `/write-test` | Writes unit tests for a Lambda handler |
| `/explain` | Explains a file, concept or request flow |
| `/debug-request` | Traces a `requestId` through logs, DynamoDB and X-Ray |
| `/troubleshoot-ingestion` | Finds why a document isn't appearing in RAG results |
| `/test-prompt` | Tests a Bedrock Prompt Management prompt version before it goes live |
| `/golden-dataset` | Builds an evaluation dataset and runs an evaluation |
