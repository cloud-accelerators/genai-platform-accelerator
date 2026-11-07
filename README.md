# AWS GenAI Accelerator

[![License](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)

A structured starting point for enterprise GenAI on AWS — deploy it, learn from it, adapt what fits, replace what doesn't.

---

## 🎯 What it is

> **This is an accelerator.** It compresses the first few weeks of an enterprise GenAI project into a working foundation. You will adapt the runtimes, tune the security patterns to your compliance posture, and build the actual use cases yourself. The architecture is opinionated because that is what makes it useful — but no starting point is the right answer for every engagement. Treat it as a reference, not a prescription — swap, remove, or extend any layer to fit your compliance posture, scale requirements, and organisational constraints.

Most enterprise GenAI projects follow the same early path: a raw Bedrock call wrapped in a Lambda, no security, no validation, no audit trail. It works in a demo and falls apart in production. This Accelerator solves the infrastructure and governance layer so your effort goes into what actually differentiates the engagement: the use cases, the knowledge bases, and the evaluation criteria.

**What it gives you out of the box:**

- **Three runtimes** — simple RAG (document Q&A), Strands (flexible agentic reasoning with MCP support) and Pipeline (prompt chaining — sequential use cases where each step's output feeds the next) — switchable per use case without redeployment
- **Enterprise security** — AWS WAF, Cognito MFA, Bedrock Guardrails (topic deny, PII handling, prompt injection protection, grounding checks)
- **Cost controls** — per-user and global daily token budgets enforced before any LLM spend
- **Quality assurance** — LLM-as-Judge validates every response before delivery; low-confidence answers escalate to human review (HITL)
- **Conversation memory** — multi-turn sessions scoped per user × use case
- **Streaming responses** — tokens streamed via WebSocket as they're generated
- **Smart document ingestion** — S3-triggered pipeline with semantic chunking, PDF/DOCX extraction, and automatic vector store indexing (S3 Vectors, OpenSearch Serverless, or Amazon Bedrock Knowledge Bases)
- **Nightly quality evaluation** — [RAGAS](https://github.com/explodinggradients/ragas)-style metrics (the open-source framework for scoring RAG quality) or Bedrock Model Evaluation, with CloudWatch alerts on score degradation
- **Full observability** — X-Ray tracing across API Gateway, every Lambda and the Step Functions workflows (the AgentCore agent [optionally](docs/configuration.md#enabling-agentcore-tracing)), CloudWatch EMF metrics per use case, immutable audit log for every request

**What you still need to build:**

- Your UI or client application — the platform is a pure REST API; the `src/frontend/` examples show how to call it but are not production systems
- The actual use cases — system prompts, knowledge bases, evaluation datasets
- Any client-specific integrations (data sources, auth providers, downstream systems)
- Production hardening for your specific scale and compliance requirements

**Who it is for:**

| Audience | How to use it |
|---|---|
| Delivery teams | Deploy the foundation, register use cases via the API, extend the runtimes that fit the engagement — skip the ones that don't |
| Engineers learning AWS GenAI | Work through the stacks and ADRs, deploy to a dev account, break things — the patterns here are real, not toy examples |
| Pre-sales / architecture conversations | Use the ADRs and architecture diagrams to structure client discussions around governance, cost, and runtime choice before committing to a design |

---

## 🤖 Claude in this project

Claude appears in two distinct roles — development tooling and runtime model. Both are optional.

**Claude Code (development accelerator — entirely optional)**

This project includes a worked example of how Claude Code can accelerate development on a CDK/Lambda codebase. The `.claude/skills/` directory contains [skills](https://code.claude.com/docs/en/skills) (`/add-use-case`, `/add-lambda`, `/add-runtime`, `/deploy`, and others) that give Claude Code enough architectural context to perform common extension tasks without you explaining the codebase each time. Run one with `/<name>`, or let Claude Code pick the right one from what you ask.

**Claude via Amazon Bedrock (runtime model — default, but swappable)**

At runtime, the platform calls Amazon Bedrock using the [Converse API](https://docs.aws.amazon.com/bedrock/latest/userguide/conversation-inference.html), which is model-agnostic. Claude Sonnet 4.6 is the default `bedrockModelId` and Claude Haiku 4.5 the default `judgeModelId`, both called through EU cross-Region inference profiles (`eu.*`) so inference stays in EU Regions — both are config values. Bedrock retires models over time, and a retired model makes every call fail, so check the defaults are still Active before deploying and at least quarterly — see [Model lifecycle](docs/runbooks/bedrock-model-access.md#model-lifecycle--models-are-retired-over-time). Point them at any Bedrock-supported model (Titan, Llama, Mistral, Command, or any Claude variant) with a config change and redeploy — no code changes needed.

---

## 💰 Running costs

These are rough estimates for AWS service charges only.

### Dev / learning (S3 Vectors, low traffic)

| Service | Est. monthly cost | Notes |
|---|---|---|
| Amazon Bedrock (Claude Sonnet) | $5–30 | ~500–3,000 queries/month at ~2K tokens each |
| Amazon Bedrock (Titan Embeddings) | <$1 | Ingestion + cache lookups |
| Amazon Bedrock (Claude Haiku — judge) | $1–5 | One judge call per query |
| S3 Vectors | <$1 | Per-request + per-GB; negligible at dev scale |
| DynamoDB (on-demand) | <$1 | Cache, audit log, conversations, budgets |
| AWS WAF | ~$7 | $5 WebACL + $2 rules. Add ~$10 if you turn on Bot Control (`enableBotControl`) |
| VPC interface endpoints | ~$73 | 5 endpoints (Bedrock, execute-api, Rekognition, Comprehend, Textract) × 2 AZs — fixed, whatever the traffic |
| Bedrock Guardrails + Comprehend pre-validation | $2–10 | Per query — a few tenths of a cent each |
| API Gateway + Lambda | <$1 | Per-request pricing at low volume |
| CloudWatch | $2–5 | Log ingestion at ~$0.50/GB |
| **Total** | **~$95–140/month** | |

### Small production (S3 Vectors, ~5,000 queries/day)

| Service | Est. monthly cost | Notes |
|---|---|---|
| Amazon Bedrock (Claude Sonnet) | $100–400 | Highly dependent on query length and max tokens |
| Amazon Bedrock (Titan Embeddings) | $2–5 | |
| Amazon Bedrock (Claude Haiku — judge) | $10–30 | |
| S3 Vectors | $2–10 | |
| DynamoDB + WAF + API Gateway + Lambda | ~$30 | |
| VPC interface endpoints | ~$73 | Fixed |
| Bedrock Guardrails + Comprehend pre-validation | $300–550 | Guardrails ~$0.002–0.003 per query (content, topic, PII and grounding checks on input and output) + Comprehend ~$0.0006 per query |
| CloudWatch | $5–15 | |
| **Total** | **~$540–1,100/month** | |

Add a **~$350/month minimum** if you switch to OpenSearch Serverless (2 OCUs at ~$0.24/OCU-hour) — the collection is only created when `vectorStoreBackend` is `opensearch`. Right for sub-50ms retrieval at high throughput — significant fixed cost for dev or low-volume use cases.

### Cost controls built in

Token budgets (`globalDailyTokenBudget`, `perUserDailyTokenBudget`, `dailyTokenBudget` per use case) are enforced before any Bedrock call — a 429 is returned when the budget is exhausted. See the [configuration reference](docs/configuration.md#cost-controls) for all budget fields.

---

## ✅ Prerequisites

- AWS account with an existing Landing Zone (VPC, IAM Identity Center, CloudTrail), with a separate account for each environment (dev, prod). Resource names don't include the environment, so two environments in one account and Region clash unless each has its own `appName` (see [One account per environment](docs/configuration.md#one-account-per-environment))
- Node.js 20.11+ and Python 3.12+
- AWS CDK v2: `npm install -g aws-cdk`
- AWS CLI configured with credentials for your target account
- API Gateway's CloudWatch Logs role set in the target account and Region. Landing Zones often do this already; if not, see step 4
- Bedrock models enabled once in the target account: Claude needs Anthropic's one-time use-case form and an admin with AWS Marketplace permissions to make the first call — see [Bedrock Model Access](docs/runbooks/bedrock-model-access.md#first-time-model-access)
- VS Code with the **Claude Code** extension installed

---

## 🚀 Getting started

### 1. Clone and open

```bash
git clone https://github.com/YOUR_ORG/aws-genai-accelerator.git
cd aws-genai-accelerator
code .
```

Claude Code loads `CLAUDE.md` automatically — it contains the full architecture context, conventions, and common tasks. You do not need to read every source file before starting.

### 2. Configure your environment

```bash
cp src/infra/config/env.example.json src/infra/config/env.dev.json
```

Open `env.dev.json` and fill in the infrastructure config:

| Field | What to put |
|---|---|
| `appName` | *(optional, default `genai-accelerator`)* The deployment's name: every resource name starts with it. Choose it before the first deploy; changing it later means a teardown and redeploy |
| `vpcId` | VPC ID from your Landing Zone |
| `privateSubnetIds` | Two private subnet IDs |
| `networkMode` | `regional-waf` (default), `private`, or `private-alb-waf` |
| `authMode` | `cognito` (default), `oidc`, `iam`, or `api-key` |
| `alarmEmailAddress` | Where platform alerts go |
| `hitlNotificationEmail` | Where human review requests go |
| `hitlReviewUrl` | *(optional)* Your reviewer UI's URL — review emails link to `?reviewId=…` on it |
| `frontendUrls` | *(optional)* Addresses of browser UIs that sign in through Cognito, such as the [example frontends](docs/guides/example-frontends.md) run locally |

`env.dev.json` is infrastructure config only — VPC, model IDs, thresholds. Use cases are not defined here; they are registered at runtime via the `/registry` API (see step 6).

For auth and network mode options, see [docs/configuration.md](docs/configuration.md). Resource and stack names in the docs and runbooks use the default `appName`, `genai-accelerator` (stacks `GenaiAccelerator…`); replace it with yours. Do not commit `env.dev.json` — it is in `.gitignore`.

### 3. Install dependencies

From the repository root:

```bash
npm ci
```

The repository is one npm workspace: this installs the CDK app and both example UIs into a shared `node_modules` at the root. Always install from the root. `npm ci` inside `src/infra` or a frontend folder reinstalls only that folder's packages and removes the rest, so `cdk` then fails with `Cannot find module 'aws-cdk-lib'`.

### 4. Bootstrap CDK and check account settings (first time only)

```bash
npx cdk bootstrap aws://YOUR_ACCOUNT_ID/YOUR_REGION
```

The REST API writes access and execution logs, which API Gateway only allows once the account has a CloudWatch Logs role registered for the Region. It's an account-wide setting, so the stacks don't set it themselves (that's why `cdk.json` sets `@aws-cdk/aws-apigateway:disableCloudWatchRole`). Check it:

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

### 5. Deploy

Stacks must be deployed in order — each depends on the one before it:

```bash
cd src/infra
npx cdk deploy GenaiAcceleratorFoundation-dev     --context env=dev
```

The Orchestration stack's AgentCore Runtime runs the Strands agent from a container image, so push it to the ECR repository Foundation just created before going on. This needs Docker running:

```bash
cd ../..   # back to the repository root
ECR_URI=YOUR_ACCOUNT_ID.dkr.ecr.YOUR_REGION.amazonaws.com/genai-accelerator-strands-runtime
aws ecr get-login-password --region YOUR_REGION \
  | docker login --username AWS --password-stdin $ECR_URI
docker build -t ${ECR_URI}:latest ./src/services/runtimes/strands   # add --platform linux/arm64 on an x86 machine
docker push ${ECR_URI}:latest
```

[AgentCore Container Deployment](docs/runbooks/agentcore-container-deployment.md) covers testing the image and updating it later. Then deploy the remaining stacks:

```bash
cd src/infra
npx cdk deploy GenaiAcceleratorSecurity-dev       --context env=dev
npx cdk deploy GenaiAcceleratorKnowledge-dev      --context env=dev
npx cdk deploy GenaiAcceleratorOrchestration-dev  --context env=dev
npx cdk deploy GenaiAcceleratorObservability-dev  --context env=dev
```

If a stack fails or rolls back, see [CDK Deploy Failures](docs/runbooks/cdk-deploy-failures.md) before retrying.

After deploying, confirm the notification emails. Each subscription sends an "AWS Notification – Subscription Confirmation" email; click **Confirm subscription** within 3 days (check spam):

- `alarmEmailAddress` is subscribed to CloudWatch alarms (Observability stack)
- `hitlNotificationEmail` is subscribed to human review requests (Orchestration stack)

Review outcomes go back to the user who asked, through the `UserTopicArn` output. Each message carries the requester's Cognito user ID as a `userId` attribute, so subscribe each user with a filter policy:

```bash
aws sns subscribe --region YOUR_REGION --protocol email --notification-endpoint user@example.com \
  --topic-arn USER_TOPIC_ARN \
  --attributes '{"FilterPolicy":"{\"userId\":[\"COGNITO_USER_SUB\"]}"}'
```

Without a filter policy the subscriber gets every user's outcomes, which is only useful for testing. [Managing Users](docs/runbooks/managing-users.md) covers adding users and subscribing them.

The `GenaiAcceleratorUseCases-dev` stack is **optional** and not for production: it deploys the example use cases described in step 9.

Or use the `/deploy` skill in Claude Code for a guided walkthrough with pre-flight checks.

### 6. Register your first use case

Use cases are registered at runtime — no redeployment needed. `{COGNITO_TOKEN}` is an ID token for a user in the Cognito user pool; sign-up is admin-only and MFA is required, so see [End-to-end smoke test](docs/guides/smoke-test.md) steps 1–2 to create a user and get a token with `src/scripts/get_test_token.py`:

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

Upload to S3 under `documents/{useCaseId}/`. For `s3vectors` and `opensearch` backends the ingestion Lambda chunks, embeds, and indexes automatically. For `bedrock-kb`, it tags the document with the use case's index name, syncs the Knowledge Base and waits for the result; BKB chunks and embeds (see [Knowledge Base setup](docs/configuration.md#vector-store-retrieval-backend)).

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

There are two ways to try them:

- **Through the API**, registering each one yourself: [Example use cases](docs/examples/getting-started.md), examples 1–3. This shows what a use case is made of and needs no extra deploy.
- **With the optional UseCases stack**, which registers them from CDK code and deploys the agent's Lambda: [Try the examples with the UseCases stack](docs/examples/getting-started.md#4-try-the-examples-with-the-usecases-stack) covers deploying it, asking each example and removing it. The stack registers `hr-assistant` itself, so step 6's registration then returns `409`; skip it.

### Removing a deployment

`cdk destroy` leaves the S3 buckets, DynamoDB tables, ECR repository and Cognito user pool in place on purpose, so data isn't lost by accident. They have fixed names, so a later deploy into the same account fails with "already exists" until they're gone. To remove everything, so you can redeploy from scratch or stop paying for an idle environment:

```bash
python src/scripts/teardown_environment.py dev            # dry run: lists what would be deleted
python src/scripts/teardown_environment.py dev --delete   # deletes, after you type the account ID
```

It deletes the stacks newest first, the S3 Vectors indexes, the kept buckets (every object version), tables, repository and user pool, and leftover log groups. It keeps the VPC, CDK bootstrap, Bedrock model access and the API Gateway CloudWatch Logs role, and it never deletes a user pool you supplied with `cognitoUserPoolId`. Resource names come from `appName`, not the environment, so it removes every deployment with that `appName` from the account and Region.

---

## 📁 Project structure

```
AWS-genai-accelerator/
│
├── .claude/skills/                  ← Claude Code skills (see below)
├── .github/workflows/               ← PR title check + release-please (automated releases)
├── CLAUDE.md                        ← Claude Code reads this automatically
├── CONTRIBUTING.md                  ← Branching, commits, releases, verification gate, PR process, comment standard
├── docs/
│   ├── architecture/                ← Overview, request flows, data flows, AgentCore features
│   │   └── adr/                     ← Architecture Decision Records (ADR-001 – ADR-022)
│   ├── configuration.md             ← Full configuration reference
│   ├── design-envelope.md           ← What the accelerator is built for, its limits and prerequisites
│   ├── requirements.md              ← Requirements, what's built and what's still to do
│   ├── examples/
│   │   ├── getting-started.md       ← One example use case per runtime, registered through the API
│   │   ├── sample-documents/        ← Sample HR policy the examples and smoke test upload
│   │   └── strands-research-agent.py ← Reference Strands agent for local experiments (not deployed)
│   ├── guides/building-use-cases.md ← CDK constructs, runtime guide, WebSocket, judge, prompts
│   ├── guides/example-frontends.md  ← What the example UIs do and how to run them against a deployment
│   ├── guides/intelligent-prompt-routing.md ← Using a Bedrock prompt router as the model
│   ├── guides/smoke-test.md         ← End-to-end check after a deploy: sign-in, query, human review
│   └── runbooks/                    ← Operational runbooks (14 topics)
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
    │   └── websocket_check.py       ← Signs in on the WebSocket API and checks a result is pushed (smoke test step 8)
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

---

## 📡 API reference

All endpoints require a Cognito JWT in `Authorization: Bearer {token}`.

Two example frontends in `src/frontend/` demonstrate how to consume these endpoints — `use-case-chat` (chat with any registered use case) and `hitl-review` (reviewer interface). These are reference implementations only; you are expected to build your own UI against the API. To run them against a deployment, see [Example frontends](docs/guides/example-frontends.md).

### Inference

| Method | Path | Description |
|---|---|---|
| `POST` | `/query?useCaseId={id}` | Submit a query — returns answer, sources, judgeScore |

### Use case registry (admin/platform)

| Method | Path | Description |
|---|---|---|
| `GET` | `/registry` | List all active use cases |
| `POST` | `/registry` | Register a use case, or re-register a deregistered one (`409` if one with that ID is active) |
| `GET` | `/registry/{useCaseId}` | Get use case configuration |
| `PUT` | `/registry/{useCaseId}` | Update use case configuration |
| `DELETE` | `/registry/{useCaseId}` | Deregister a use case (soft delete) |

### Async results and human review

| Method | Path | Description |
|---|---|---|
| `GET` | `/query/{requestId}` | Poll async agent execution result (strands / pipeline) |
| `GET` | `/hitl` | List pending human review items |
| `GET` | `/hitl/{reviewId}` | Get a specific review item |
| `PUT` | `/hitl/{reviewId}` | Approve or reject a review item |
| `DELETE` | `/sessions/{sessionId}` | GDPR Article 17 — delete all conversation turns for a session |

**Query response:**
```json
{
  "requestId": "uuid",
  "useCaseId": "hr-assistant",
  "sessionId": "uuid",
  "runtime": "simple-rag",
  "answer": "Full-time employees receive 25 days...",
  "sources": ["s3://genai-accelerator-knowledge-.../hr-policy.pdf"],
  "judgeScore": 4,
  "cached": false,
  "guardrailIntervened": false
}
```

When the Bedrock guardrail blocks the question or answer, `answer` is the guardrail's blocked message, `guardrailIntervened` is `true` and `judgeScore` is `null`. A blocked answer isn't judged, sent for human review, cached or added to the conversation history; it is recorded in the audit log.

**Async runtimes** (`strands`, `pipeline`) return HTTP 202, or `200` with `"cached": true` when the answer comes from the use case's semantic cache. Poll `GET /query/{requestId}` until `status` is `COMPLETED`, `ESCALATED` or `FAILED`, or include `"connectionId"` in the POST body for WebSocket push delivery. The WebSocket connection is signed in like the REST API, and results only go to the caller's own connection. It's only available with `networkMode: "regional-waf"` and an auth mode other than `api-key`. See [docs/guides/building-use-cases.md](docs/guides/building-use-cases.md#real-time-results-websocket-push) for the WebSocket flow.

**Idempotency:** send `X-Idempotency-Key: <uuid>` on `POST /query` for sync runtimes. If the same key is received within 5 minutes from the same user, the original response is returned without re-running inference. Use this to safely retry on network timeouts.

**GET /query/{requestId} — failed async response:**
```json
{ "requestId": "uuid", "status": "FAILED", "error": "Agent execution failed. Please retry your request." }
```

---

## 🧪 Running tests

Each Lambda has a `tests/test_handler.py` co-located alongside its `src/` directory. Shared utility tests (`ConversationStore`, `CostEnforcer`, etc.) live in `src/services/shared/tests/`. CDK infrastructure tests live in `src/infra/test/`.

```bash
# Lambda tests
source .venv/bin/activate                        # activate virtualenv (once per shell)
pip install -r requirements-dev.txt              # install test deps (once)
cd src/services && pytest .                      # all Lambda tests
cd src/services && pytest runtime-router/tests/  # single Lambda

# CDK infrastructure tests
cd src/infra && npm test

# Frontend component tests (from the repository root, after npm ci there)
npm run test:hitl-review
npm run test:use-case-chat
```

No AWS credentials required — all AWS services are mocked with `unittest.mock`.

### Debugging locally

A VS Code `launch.json` is included with three debug configurations (Ctrl+Shift+D):

| Configuration | Description |
|---|---|
| **Debug pytest (all tests)** | Full test suite with debugger attached |
| **Debug pytest (current file)** | Debug whichever test file is open |
| **Debug Lambda (direct)** | Invoke a handler directly — edit `SERVICE` and `EVENT` in `src/scripts/debug_lambda.py` then F5 |

---

## ⚡ Claude Code skills

Each skill is a folder in `.claude/skills/` with a `SKILL.md`. With the project open in VS Code and Claude Code active, type `/` to see them, or describe the task and Claude Code loads the matching skill itself:

| Skill | What it does |
|---|---|
| `/add-use-case` | Guides you through registering a new use case — determines the right runtime, generates registry JSON, `curl` command, and S3 upload command |
| `/add-lambda` | Scaffolds a new Lambda following all Accelerator conventions — Powertools decorators, correct imports, module-level boto3 clients, test file |
| `/add-runtime` | Scaffolds a new runtime adapter. Use when integrating a new AI framework (LangGraph, CrewAI) alongside the existing four |
| `/deploy` | Pre-flight checklist (tests pass? CDK diff reviewed?) then provides `cdk deploy` commands in stack order with post-deploy smoke tests |
| `/write-test` | Reads a Lambda handler and writes comprehensive unit tests covering happy paths, error branches, and metric emissions |
| `/explain` | Explains any part of the codebase — a file path, a concept, or a flow |
| `/debug-request` | Given a `requestId`, generates CloudWatch Insights queries, DynamoDB lookups, and X-Ray console URLs to trace exactly what happened |
| `/troubleshoot-ingestion` | Diagnoses why a document isn't appearing in RAG results. Checks the ingestion DDB table, CloudWatch logs, S3 → SQS trigger and DLQ, and vector store chunk count (OpenSearch, S3 Vectors, or BKB) |
| `/test-prompt` | Tests a Bedrock Prompt Management prompt version through the full pipeline before promoting it to a live use case |
| `/golden-dataset` | Guides you through creating a golden evaluation dataset — format, what makes a good test question, how to run evaluation immediately |

---

## 🏗️ Architecture and further reading

Is this accelerator right for your team? Read the [Design Envelope](docs/design-envelope.md) — scale limits, latency targets, security posture, pre-requisites, and what the platform explicitly does not own.

What's built and what's planned, with priorities: [Requirements Specification](docs/requirements.md)

Full architecture documentation and Mermaid diagrams: [docs/architecture/](docs/architecture/)

- [Overview](docs/architecture/README.md) — system context diagram, CDK stack dependencies, component map, DynamoDB tables
- [Request Flows](docs/architecture/request-flows.md) — sync query, async query, and HITL escalation sequence diagrams
- [Data Flows](docs/architecture/data-flows.md) — document ingestion pipeline, RAG retrieval path, nightly evaluation pipeline
- [AgentCore features](docs/architecture/agentcore.md) — Runtime, Memory, Identity, Gateway switching guide, Code Interpreter, Browser

Example use cases: [docs/examples/getting-started.md](docs/examples/getting-started.md)
- One minimal deployable example per runtime (`simple-rag`, `strands`, `pipeline`)
- Sample HR policy document included — upload and query immediately after deploy

Building use cases: [docs/guides/building-use-cases.md](docs/guides/building-use-cases.md)
- CDK constructs (`SimpleRagUseCase`, `StrandsUseCase`, `MultiAgentPipeline`)
- Runtime selection guide, WebSocket push, LLM-as-Judge, prompt management, versioning

Configuration reference: [docs/configuration.md](docs/configuration.md)
- All `env.dev.json` fields with types, defaults, and descriptions

Architecture Decision Records: [docs/architecture/adr/](docs/architecture/adr/) (ADR-001 through ADR-022)

Operational runbooks: [docs/runbooks/](docs/runbooks/)

| Runbook | When to use |
|---|---|
| [RAGAS Evaluation Alerts](docs/runbooks/ragas-evaluation.md) | Faithfulness, relevancy, precision, or recall scores drop in nightly evaluation |
| [Circuit Breaker & Model Failover](docs/runbooks/circuit-breaker-failover.md) | Primary model failing; circuit breaker has promoted fallback |
| [Cost Budget Exhaustion](docs/runbooks/cost-budget-exhaustion.md) | Users hitting 429 token-budget errors |
| [HITL Queue Management](docs/runbooks/hitl-queue-management.md) | Human review queue backed up; reviewer decisions not completing |
| [Document Ingestion Failures](docs/runbooks/document-ingestion-failures.md) | Uploaded documents not appearing in knowledge base |
| [Guardrails False Positives](docs/runbooks/guardrails-false-positives.md) | Legitimate queries blocked by topic denial, PII, or grounding checks |
| [Security Incident Response](docs/runbooks/security-incident-response.md) | API key or Cognito token compromised; suspected prompt injection |
| [Pre-Validation False Positives](docs/runbooks/pre-validation-false-positives.md) | Comprehend or Rekognition blocking legitimate queries |
| [AgentCore Container Deployment](docs/runbooks/agentcore-container-deployment.md) | Deploying a new Strands/AgentCore container image; rollback |
| [Semantic Cache Invalidation](docs/runbooks/semantic-cache-invalidation.md) | Stale cached answers after knowledge base update |
| [Feedback Loop Failures](docs/runbooks/feedback-loop-failures.md) | HITL corrections not being indexed back into the vector store |
| [Bedrock Model Access](docs/runbooks/bedrock-model-access.md) | Enabling model access; model not available in region; model retirement and lifecycle checks |
| [Managing Users](docs/runbooks/managing-users.md) | Adding, resetting and removing users; sending users their review outcomes; adding reviewers |
| [CDK Deploy Failures](docs/runbooks/cdk-deploy-failures.md) | `cdk deploy` failed or rolled back; stack stuck in `ROLLBACK_COMPLETE` or `REVIEW_IN_PROGRESS`; "already exists" or "Cannot delete export" on retry; API returns 403 after deploying |

---

## 🔒 Security and secrets

The platform is designed to avoid application-level secrets wherever possible by using IAM roles throughout. Every AWS service call — Bedrock, DynamoDB, S3, S3 Vectors, OpenSearch Serverless (SigV4), SQS, SNS, AppConfig, AgentCore — is authenticated via the Lambda execution role.

The three places where sensitive values do exist:

| What | Storage | Notes |
|---|---|---|
| Deployment config (`env.dev.json`) | Local disk only | Never committed. Contains infra IDs and email addresses — not credentials, but sensitive enough to keep out of source control. |
| API Gateway API key (`authMode=api-key`) | AWS-managed | Only the key ID is emitted as a CloudFormation output. The key value is retrieved post-deploy: `aws apigateway get-api-key --api-key-id {id} --include-value`. Never stored in code or config files. |
| OIDC issuer URL and audience (`authMode=oidc`) | `env.dev.json` → Lambda env var | Not truly secret (both are public OIDC metadata), but appear as plaintext Lambda environment variables. |

The platform has **no pattern for external credentials** — credentials needed to call systems outside AWS (CRMs, ticketing, third-party APIs). See FR-45 in the [requirements](docs/requirements.md).

All data at rest (DynamoDB, S3, OpenSearch Serverless) uses AWS-managed encryption keys by default. For regulated workloads requiring customer-managed KMS keys, see FR-58 in the [requirements](docs/requirements.md).

---

## 🗺️ Requirements and roadmap

What's built and what's still to do, with priorities and status, is in the [Requirements Specification](docs/requirements.md). Each requirement has a permanent ID, such as FR-40 or NFR-5, to refer to it by.
