# AWS GenAI Accelerator

[![License](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)

A structured starting point for enterprise GenAI on AWS — deploy it, learn from it, adapt what fits, replace what doesn't.

---

> **This is an accelerator.** It compresses the first few weeks of an enterprise GenAI project into a working foundation. You will adapt the runtimes, tune the security patterns to your compliance posture, and build the actual use cases yourself. The architecture is opinionated because that is what makes it useful — but no starting point is the right answer for every engagement. Treat it as a reference, not a prescription — swap, remove, or extend any layer to fit your compliance posture, scale requirements, and organisational constraints.

## 🎯 What it is

The AWS GenAI Accelerator is a **platform for running AI assistants on AWS**. You deploy it once into your own AWS account, and it provides the foundational layers that every assistant needs: secure access, routing, the AI patterns themselves, your knowledge, answer checking, and cost and quality controls. Each new assistant, such as an HR assistant for staff or a product help assistant for customers, is then registered on the platform rather than built from scratch, and gets all of those layers automatically.

```mermaid
flowchart TB
    subgraph APPS ["Your applications"]
        direction LR
        c1["Web or intranet app"] ~~~ c2["Chat app"] ~~~ c3["Other systems"]
    end
    subgraph ACC ["AWS GenAI Accelerator"]
        direction TB
        subgraph L1 ["Entry and sign-in"]
            direction LR
            s1["REST and WebSocket API"] ~~~ s2["AWS WAF"] ~~~ s3["Cognito or your IdP"]
        end
        subgraph L2 ["Runtime router"]
            direction LR
            r1["Budget check"] ~~~ r2["Semantic cache"] ~~~ r3["Use case registry"]
        end
        subgraph L3 ["Runtimes, chosen per use case"]
            direction LR
            t1["Simple RAG"] ~~~ t2["Strands agent"] ~~~ t3["Pipeline"]
        end
        subgraph L4 ["Knowledge and models"]
            direction LR
            k1["Amazon Bedrock"] ~~~ k2["Vector store"] ~~~ k3["AgentCore Memory"]
        end
        subgraph L5 ["Checks"]
            direction LR
            q1["Bedrock Guardrails"] ~~~ q2["LLM-as-Judge"] ~~~ q3["Human review"]
        end
        subgraph L6 ["Across every assistant"]
            direction LR
            x1["Cost controls"] ~~~ x2["Nightly evaluation"] ~~~ x3["Observability and audit"]
        end
        L1 --> L2 --> L3 --> L4 --> L5
        L5 ~~~ L6
    end
    APPS --> L1
```

Each box is described in [docs/architecture/](docs/architecture/), with request and data flow diagrams.

### The foundational layers

| Layer | What it provides | Why you want it |
|---|---|---|
| **Entry and sign-in** | One REST and WebSocket API for every assistant, behind AWS WAF, with sign-in through Cognito (with MFA) or your own identity provider, or IAM and API keys for other systems. Answers can stream over the WebSocket as they're written | Only approved people and systems can reach any assistant, and there's one front door to secure and monitor instead of one per assistant |
| **Runtime router** | For every request: a check against the user's and the assistant's daily token budget, a semantic cache that answers repeated questions, and the registry that holds each assistant's settings | Spend is capped before any AI model is called, repeated questions cost almost nothing, and a new assistant is a registration through the API, with no code or redeploy |
| **Runtimes** | Three ways for an assistant to work, chosen per assistant: Simple RAG (answers from your documents), a Strands agent (reasons and calls tools, including MCP servers) and Pipeline (chains assistants, each step feeding the next) | Each assistant uses the pattern it needs without anyone building it, and can switch pattern without a redeploy |
| **Knowledge and models** | Amazon Bedrock models (Claude by default, changed in config), automatic ingestion of your documents, including PDF and Word files, into a vector store (S3 Vectors, OpenSearch Serverless or Bedrock Knowledge Bases), and AgentCore Memory for conversations | Upload documents and they become searchable; models can change without code changes; assistants remember the conversation |
| **Checks** | Bedrock Guardrails (blocked topics, personal data, prompt attacks), an LLM-as-Judge that scores every answer against its sources, and human review for low-scoring answers | Wrong or unsafe answers are caught before users see them, and experts' corrections are fed back into the assistant's knowledge |
| **Across every assistant** | Daily token budgets per user, per assistant and overall; a nightly evaluation of the AI model's answers against a golden dataset ([RAGAS](docs/runbooks/ragas-evaluation.md#what-ragas-is)-style or Bedrock Model Evaluation), with alerts when scores drop; tracing and metrics (X-Ray, CloudWatch); and an audit record of every request (see [Security](docs/security.md#audit-records)) | You can see what each assistant costs and how its answers are judged, notice when the model's answers get worse, and show who asked what |

### Why a platform

Without one, each team that builds an assistant has to rebuild the same things: sign-in, spending limits, answer checking, human review, audit and monitoring. That's slow, every assistant ends up doing it differently, and nobody can see across them. With the platform, those layers are built once and work the same way for every assistant, so teams spend their time on what makes their assistant useful: its instructions, its documents and the questions it's tested with.

**An example.** HR uploads its policy documents and registers an "HR assistant" with a name, instructions for the AI and where its documents are. When a member of staff asks "How many days of annual leave do I get?" from your intranet, the platform checks who they are and their daily allowance, searches the HR documents, has an AI model write the answer, has a second model check it against the documents, and returns it with its sources. If the check fails, an HR expert reviews it first. Every step is recorded.

**What it isn't.** It isn't a chat app: it's an API, and you build the screens your users see (example apps are included to start from). And it isn't a hosted service: it runs in your AWS account, and you own and operate it.

**What you still need to build:**

- Your UI or client application — the platform is an API (REST and WebSocket); the `src/frontend/` examples show how to call it but are not production systems
- The actual use cases — system prompts, knowledge bases, evaluation datasets
- Any client-specific integrations (data sources, auth providers, downstream systems)
- Production hardening for your specific scale and compliance requirements
- Before a customer-facing use case: the extra controls in [ADR-022](docs/architecture/adr/ADR-022-use-case-audience.md), such as a customer sign-in kept apart from staff sign-in, caching per user, telling users they're talking to AI, and erasing all of a user's data. They're designed but not built yet; the [requirements](docs/requirements.md#2-phasing--priorities) list them

**Who it is for:**

| Audience | How to use it |
|---|---|
| Delivery teams | Deploy the foundation, register use cases via the API, extend the runtimes that fit the engagement — skip the ones that don't |
| Engineers learning AWS GenAI | Work through the stacks and ADRs, deploy to a dev account, break things — the patterns here are real, not toy examples |
| Pre-sales / architecture conversations | Use the ADRs and architecture diagrams to structure client discussions around governance, cost, and runtime choice before committing to a design |

### Models

At runtime, the platform calls Amazon Bedrock using the [Converse API](https://docs.aws.amazon.com/bedrock/latest/userguide/conversation-inference.html), which is model-agnostic. Claude Sonnet 4.6 is the default `bedrockModelId` and Claude Haiku 4.5 the default `judgeModelId`, both called through EU cross-Region inference profiles (`eu.*`) so inference stays in EU Regions — both are config values. Point them at any Bedrock-supported model (Titan, Llama, Mistral, Command, or any Claude variant) with a config change and redeploy — no code changes needed.

Bedrock retires models over time, and a retired model makes every call fail, so check the defaults are still Active before deploying and at least quarterly — see [Model lifecycle](docs/runbooks/bedrock-model-access.md#model-lifecycle--models-are-retired-over-time).

---

## 📚 Documentation

**Deciding whether it fits**
- [Design Envelope](docs/design-envelope.md): what it's built for, scale and latency targets, availability, prerequisites, and what it doesn't own
- [Security](docs/security.md): built-in controls, what your Landing Zone provides, secrets, audit records, gaps and regulated data
- [Running costs](docs/running-costs.md): rough monthly costs for dev and small production
- [Requirements](docs/requirements.md): what's built and what's planned, with priorities and a permanent ID for each requirement
- [Architecture](docs/architecture/README.md): overview, [request flows](docs/architecture/request-flows.md), [data flows](docs/architecture/data-flows.md), [AgentCore features](docs/architecture/agentcore.md) and the [decision records (ADRs)](docs/architecture/adr/README.md)

**Deploying it**
- [Getting started](#-getting-started), below: the steps in order
- [Deployment guide](docs/guides/deployment.md): account settings, stack order, after the deploy (alert emails, golden dataset), removing a deployment
- [Configuration reference](docs/configuration.md): every `env.dev.json` field, with network, auth and vector store options compared
- [Smoke test](docs/guides/smoke-test.md): an end-to-end check after a deploy

**Building on it**
- [Example use cases](docs/examples/getting-started.md): one per runtime, with a sample HR policy
- [Building use cases](docs/guides/building-use-cases.md): CDK constructs, choosing a runtime, WebSocket push, the judge, prompts and versioning
- [API reference](docs/api-reference.md): endpoints, response shapes, async results, idempotency
- [Example frontends](docs/guides/example-frontends.md): the example chat and reviewer UIs, and running them against a deployment
- [Intelligent prompt routing](docs/guides/intelligent-prompt-routing.md): using a Bedrock prompt router as the model

**Running it**
- [Runbooks](docs/runbooks/README.md): 15 runbooks for what goes wrong in operation, from model failover and exhausted budgets to ingestion failures, guardrail false positives, security incidents, failed deploys and stalled teardowns

**Changing it**
- [CONTRIBUTING.md](CONTRIBUTING.md): branching, commits, the verification gate and pull requests
- [Testing guide](docs/guides/testing.md): unit, system and load tests, and what a change needs
- [Claude Code skills](#-claude-code-skills), below

---

## 💰 Running costs

A rough guide, not a quote: about $16–100/month for a low-traffic dev deployment with `serviceNetwork: "public"` (~$60–145 with `vpc`, plus a NAT or other egress), and ~$1,400–2,800/month for small production at ~5,000 questions a day. Most of it is the AI models, at about $0.015–0.03 for each question they answer. OpenSearch Serverless adds at least ~$350/month. Token budgets cap spend before any model is called. The breakdown and assumptions are in [Running costs](docs/running-costs.md).

---

## 🔒 Security

Every AWS service call is authenticated by the Lambdas' IAM roles, so the platform stores no AWS credentials. [Security](docs/security.md) covers the built-in controls, what your Landing Zone is expected to provide, where sensitive values are kept, audit records, what isn't provided yet (such as customer-managed KMS keys) and regulated data.

---

## ✅ Prerequisites

- AWS account with an existing Landing Zone (VPC, IAM Identity Center, CloudTrail), with a separate account for each environment (dev, prod). The VPC, with private subnets and a NAT or other egress, isn't needed with `serviceNetwork: "public"` ([service network](docs/configuration.md#service-network)). Resource names don't include the environment, so two environments in one account and Region clash unless each has its own `appName` (see [One account per environment](docs/configuration.md#one-account-per-environment))
- Node.js 20.11+ and Python 3.12+
- AWS CDK v2: `npm install -g aws-cdk`
- AWS CLI configured with credentials for your target account
- Docker, to build the Strands agent's container image
- Bedrock models enabled once in the target account — see [Bedrock Model Access](docs/runbooks/bedrock-model-access.md#first-time-model-access)
- *Optional:* VS Code with the Claude Code extension, to use the project's [Claude Code skills](#-claude-code-skills)

---

## 🚀 Getting started

These are the steps in order. The [deployment guide](docs/guides/deployment.md) explains the account settings, ordering and follow-up behind them; if a stack fails or rolls back, see [CDK Deploy Failures](docs/runbooks/cdk-deploy-failures.md) before retrying.

### 1. Clone

```bash
git clone https://github.com/YOUR_ORG/aws-genai-accelerator.git
cd aws-genai-accelerator
```

### 2. Configure your environment

```bash
cp src/infra/config/env.example.json src/infra/config/env.dev.json
```

Open `env.dev.json` and fill in the infrastructure config:

| Field | What to put |
|---|---|
| `appName` | *(optional, default `genai-accelerator`)* The deployment's name: every resource name starts with it. Choose it before the first deploy; changing it later means a teardown and redeploy |
| `vpcId` | VPC ID from your Landing Zone. Not needed with `serviceNetwork: "public"`, which runs the Lambdas outside any VPC ([service network](docs/configuration.md#service-network)) |
| `privateSubnetIds` | Two private subnet IDs. Not needed with `serviceNetwork: "public"` |
| `networkMode` | `regional-waf` (default), `private`, or `private-alb-waf` |
| `authMode` | `cognito` (default), `oidc`, `iam`, or `api-key` |
| `alarmEmailAddress` | Where platform alerts go |
| `hitlNotificationEmail` | Where human review requests go |
| `hitlReviewUrl` | *(optional)* Your reviewer UI's URL — review emails link to `?reviewId=…` on it |
| `frontendUrls` | *(optional)* Addresses of browser UIs that sign in through Cognito, such as the [example frontends](docs/guides/example-frontends.md) run locally |

`env.dev.json` holds infrastructure config only, and is in `.gitignore` — don't commit it. Use cases aren't defined here; they're registered at runtime via the `/registry` API (step 6). Every field is in the [configuration reference](docs/configuration.md). Resource and stack names in the docs use the default `appName`, `genai-accelerator`; replace it with yours.

### 3. Install dependencies

From the repository root (not a sub-folder — see [why](docs/guides/deployment.md#installing-dependencies)):

```bash
npm ci
```

### 4. Bootstrap CDK (first time only)

```bash
npx cdk bootstrap aws://YOUR_ACCOUNT_ID/YOUR_REGION
```

Then check the account has an API Gateway CloudWatch Logs role for the Region, or the Orchestration deploy fails: see [API Gateway CloudWatch Logs role](docs/guides/deployment.md#api-gateway-cloudwatch-logs-role).

### 5. Deploy

Deploy Foundation first, push the Strands agent's container image to the ECR repository it creates, then deploy the remaining stacks in order. If the image isn't there, the Orchestration deploy stops early, at `StrandsImageCheck`. On an x86 machine, add `--platform linux/arm64` to `docker build`.

```bash
cd src/infra
npx cdk deploy GenaiAcceleratorFoundation-dev     --context env=dev

cd ../..
ECR_URI=YOUR_ACCOUNT_ID.dkr.ecr.YOUR_REGION.amazonaws.com/genai-accelerator-strands-runtime
aws ecr get-login-password --region YOUR_REGION \
  | docker login --username AWS --password-stdin $ECR_URI
docker build -t ${ECR_URI}:latest ./src/services/runtimes/strands
docker push ${ECR_URI}:latest

cd src/infra
npx cdk deploy GenaiAcceleratorSecurity-dev       --context env=dev
npx cdk deploy GenaiAcceleratorKnowledge-dev      --context env=dev
npx cdk deploy GenaiAcceleratorOrchestration-dev  --context env=dev
npx cdk deploy GenaiAcceleratorObservability-dev  --context env=dev
```

Then confirm the subscription emails sent to `alarmEmailAddress` and `hitlNotificationEmail`, and subscribe users to their review outcomes: see [After the deploy](docs/guides/deployment.md#after-the-deploy-notification-emails). Upload a golden dataset for the nightly evaluation too: see [the golden dataset](docs/guides/deployment.md#after-the-deploy-the-golden-dataset).

### 6. Register your first use case

Use cases are registered at runtime — no redeployment needed. `{COGNITO_TOKEN}` is an ID token for a Cognito user; [Signing in for the first API calls](docs/guides/deployment.md#signing-in-for-the-first-api-calls) shows how to create one and get a token.

```bash
curl -X POST https://{API_ENDPOINT}/registry \
  -H "Authorization: Bearer {COGNITO_TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{
    "useCaseId": "hr-assistant",
    "displayName": "HR Assistant",
    "runtime": "simple-rag",
    "knowledgeIndexName": "hr-knowledge",
    "systemPrompt": "You are a helpful HR assistant. Answer only from the provided HR policy documents.",
    "judgeConfidenceThreshold": 4
  }'
```

### 7. Upload documents

Upload to S3 under `documents/{useCaseId}/`; ingestion runs automatically. With the `bedrock-kb` backend, the Knowledge Base does the chunking and embedding (see [Knowledge Base setup](docs/configuration.md#vector-store-retrieval-backend)).

```bash
aws s3 cp ./your-docs/ \
  s3://genai-accelerator-knowledge-{ACCOUNT}-{REGION}/documents/hr-assistant/ \
  --recursive
```

### 8. Send your first query

```bash
curl -X POST "https://{API_ENDPOINT}/query?useCaseId=hr-assistant" \
  -H "Authorization: Bearer {COGNITO_TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{"query": "What is the annual leave policy?"}'
```

To check the whole deployment, including human review, follow the [End-to-end smoke test](docs/guides/smoke-test.md).

### 9. Try the example use cases

Four small example use cases show each runtime working with the sample HR policy in [`docs/examples/sample-documents/`](docs/examples/sample-documents/). They're for learning and demos, not production.

| Use case | Runtime | What it shows |
|---|---|---|
| `hr-assistant` | `simple-rag` | Synchronous document Q&A: retrieval, an answer from the HR policy, the judge's score and the semantic cache |
| `research-assistant` | `strands` | An agent with its own code and tools, answering asynchronously (`202`, then `GET /query/{requestId}`) |
| `hr-summarizer` | `simple-rag` | A step that rewrites a draft answer for an employee, using no documents of its own |
| `hr-policy-with-summary` | `pipeline` | `hr-assistant`, then `hr-summarizer`, chained in one request |

Register them yourself through the API, or deploy the optional UseCases stack, which registers them from CDK code: [Example use cases](docs/examples/getting-started.md) covers both. The stack registers `hr-assistant` itself, so step 6's registration then returns `409`; skip it.

### Removing a deployment

`cdk destroy` keeps the buckets, tables, ECR repository and user pool so no data is lost by accident. To remove everything, so you can redeploy from scratch or stop paying for an idle environment:

```bash
python src/scripts/teardown_environment.py dev            # dry run: lists what would be deleted
python src/scripts/teardown_environment.py dev --delete   # deletes, after you type the account ID
```

What it deletes and keeps: [Removing a deployment](docs/guides/deployment.md#removing-a-deployment). If it stalls or leaves the security group behind: [Teardown and Network Clean-up Failures](docs/runbooks/teardown-failures.md).

---

## 📁 Project structure

The code is under `src/`: CDK infrastructure in `src/infra/`, one folder per Lambda in `src/services/`, and the example UIs in `src/frontend/`. Documentation is under `docs/`.

<details>
<summary>Full project structure</summary>

```
aws-genai-accelerator/
│
├── .claude/skills/                  ← Claude Code skills (see below)
├── .github/workflows/               ← PR title check + release-please (automated releases)
├── CLAUDE.md                        ← Claude Code reads this automatically
├── CONTRIBUTING.md                  ← Branching, commits, releases, verification gate, PR process, comment standard
├── docs/
│   ├── architecture/                ← Overview, request flows, data flows, AgentCore features
│   │   └── adr/                     ← Architecture Decision Records (ADR-001 – ADR-022)
│   ├── api-reference.md             ← Endpoints, response shapes, async results, idempotency
│   ├── configuration.md             ← Full configuration reference
│   ├── design-envelope.md           ← What the accelerator is built for, its limits and prerequisites
│   ├── requirements.md              ← Requirements, what's built and what's still to do
│   ├── running-costs.md             ← Rough monthly costs for dev and small production
│   ├── security.md                  ← Controls, Landing Zone assumptions, secrets, audit records, gaps
│   ├── examples/
│   │   ├── getting-started.md       ← One example use case per runtime, registered through the API
│   │   ├── sample-documents/        ← Sample HR policy the examples and smoke test upload
│   │   └── strands-research-agent.py ← Reference Strands agent for local experiments (not deployed)
│   ├── guides/building-use-cases.md ← CDK constructs, runtime guide, WebSocket, judge, prompts
│   ├── guides/deployment.md         ← Account settings, stack order, post-deploy steps, full teardown
│   ├── guides/example-frontends.md  ← What the example UIs do and how to run them against a deployment
│   ├── guides/intelligent-prompt-routing.md ← Using a Bedrock prompt router as the model
│   ├── guides/smoke-test.md         ← End-to-end check after a deploy: sign-in, query, human review
│   ├── guides/testing.md            ← Unit and system tests: setup, how to run and debug them, what a change needs
│   └── runbooks/                    ← Operational runbooks (15 topics)
│
├── release-please-config.json       ← Which files carry the version; current version in .release-please-manifest.json
│
└── src/                             ← All source code lives here
    ├── eval/golden-dataset.jsonl    ← Sample golden dataset for the nightly RAGAS evaluation
    │
    ├── frontend/
    │   ├── hitl-review/             ← Example React reviewer UI (not production — shows how to call /hitl endpoints)
    │   ├── shared/                  ← Sign-in and config code both example UIs use
    │   └── use-case-chat/           ← Example React chat UI (not production — shows how to call /query, including async answers)
    │
    ├── infra/                       ← CDK TypeScript — 6 stacks
    │   ├── bin/app.ts               ← Stack wiring and deploy order
    │   ├── config/env.example.json  ← Copy to env.dev.json, never commit
    │   ├── lib/
    │   │   ├── config.ts            ← TypeScript types for all config
    │   │   ├── constructs/          ← SimpleRagUseCase, StrandsUseCase, MultiAgentPipeline
    │   │   └── stacks/
    │   │       ├── foundation.ts    ← S3 (+ ingestion/feedback SQS queues), DynamoDB tables, OpenSearch Serverless or S3 Vectors (+ Bedrock Knowledge Base for bedrock-kb), ECR, AgentCore Memory
    │   │       ├── knowledge.ts     ← Retrieval, LLM-as-Judge, HITL escalation, feedback loop
    │   │       ├── observability.ts ← CloudWatch dashboards, alarms, eval schedule
    │   │       ├── orchestration.ts ← REST API + routes, router, runtimes, registry, ingestion, eval
    │   │       ├── security.ts      ← WAF rules, Cognito, Guardrails, AgentCore Identity
    │   │       └── use-cases.ts     ← Example use cases — one per runtime (skip for prod)
    │   └── test/                    ← CDK unit tests (Jest), one file per stack or construct
    │
    ├── scripts/
    │   ├── clean_up_smoke_test.py   ← Deletes everything the smoke test (or `--use-case`) created except the test user
    │   ├── debug_lambda.py          ← Local Lambda invocation for VS Code debugger
    │   ├── frontend_config.py       ← Writes the example UIs' config.js from a deployment's stack outputs
    │   ├── get_test_token.py        ← Signs in a test user (SRP + MFA) and prints an API token
    │   ├── hooks/pre-push           ← The verification gate, run before every push (see CONTRIBUTING)
    │   ├── seed_knowledge_base.py   ← Manual KB seeding CLI
    │   ├── teardown_environment.py  ← Deletes a deployment completely, including resources kept on delete
    │   ├── tests/                   ← Unit tests for the scripts (pytest, mocked AWS clients)
    │   └── websocket_check.py       ← Signs in on the WebSocket API and checks a result is pushed (smoke test step 8)
    │
    ├── tests/                       ← Tests against a deployed environment (pytest): system/ (smoke, network, use_cases) and optional load/
    │
    └── services/
        ├── agent-dispatcher/        ← SFN task: dispatches to the strands or pipeline runtime
        ├── agent-failure-handler/   ← SFN catch: writes FAILED to asyncResultsTable + WebSocket push
        ├── async-postprocessor/     ← SFN task: judge + cache + audit + WebSocket push after async run
        ├── circuit-breaker/         ← AppConfig feature flags + kill switch
        ├── delete-session/          ← DELETE /sessions/{id} — GDPR Article 17 right-to-erasure
        ├── evaluation/              ← Nightly RAGAS-style or Bedrock Model Evaluation quality scoring
        ├── feedback-loop/           ← Correction indexer → vector store (or a document synced into Bedrock KB)
        ├── hitl-notifier/           ← Expert + user email notifications
        ├── hitl-review-api/         ← Human reviewer REST API
        ├── inbound-rag/             ← kNN retrieval (OpenSearch Serverless, S3 Vectors, or Bedrock KB filtered by use case)
        ├── ingestion/               ← S3-triggered chunking + embedding + indexing (or Bedrock KB metadata + sync)
        ├── llm-judge/               ← Response validation (Claude Haiku); optional BKB independent grounding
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
        ├── shared/src/utils.py      ← THE key file — Logger, Tracer, Metrics,
        │                               invoke_model, ConversationStore, CostEnforcer
        ├── use-case-registry/       ← CRUD API for registered use cases
        ├── use-cases/research-assistant/ ← Deployed Strands agent example (genai-accelerator-strands-research-assistant Lambda)
        ├── ws-handler/              ← WebSocket $connect / $disconnect
        └── conftest.py / pytest.ini
```

</details>

---

## 📡 API reference

Endpoints for queries, the use case registry, async results, human review and session deletion, with response shapes, async and WebSocket behaviour and idempotency: [docs/api-reference.md](docs/api-reference.md).

---

## 🧪 Running tests

Unit tests sit next to the code they test and mock AWS, so they need no credentials. System tests check a deployed environment end to end. From the repository root, with `.venv` active:

```bash
(cd src/services && pytest .)
(cd src/infra && npm test)
pytest src/tests/system --env dev -v -rs
```

The [testing guide](docs/guides/testing.md) covers every kind of test: one-time setup, how to run each one, debugging in VS Code, the test user's token budget, and what a change needs to come with.

---

## ⚡ Claude Code skills

Using Claude Code is optional: nothing in the platform depends on it. If you do use it, the repository is set up as a worked example of Claude Code speeding up work on a CDK/Lambda codebase. It reads `CLAUDE.md` for the architecture and conventions, and the [skills](https://code.claude.com/docs/en/skills) in `.claude/skills/` handle common extension tasks without you explaining the codebase each time. Type `/` to list them, or describe the task and Claude Code picks the matching skill.

| Skill | What it does |
|---|---|
| `/add-use-case` | Picks the runtime and builds the registry JSON, `curl` and S3 upload commands |
| `/add-lambda` | Scaffolds a Lambda following the project's conventions, with its test file |
| `/add-runtime` | Scaffolds a new runtime adapter (LangGraph, CrewAI) alongside the existing three |
| `/deploy` | Pre-flight checks, then the deploy commands in stack order and smoke tests |
| `/write-test` | Writes unit tests for a Lambda handler |
| `/explain` | Explains a file, concept or request flow |
| `/debug-request` | Traces a `requestId` through logs, DynamoDB and X-Ray |
| `/troubleshoot-ingestion` | Finds why a document isn't appearing in RAG results |
| `/test-prompt` | Tests a Bedrock Prompt Management prompt version before it goes live |
| `/golden-dataset` | Builds an evaluation dataset and runs an evaluation |
