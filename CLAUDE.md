# GenAI Platform Accelerator — Claude Code Context

## Ways of working

### What this project adds

**Claude Code owns additionally:**
- Runtime strategy pattern changes — `simple-rag`, `strands`, `pipeline`, `managed-agent` runtimes and the router that selects between them
- Semantic cache namespace design and embedding model changes
- AgentCore Memory / Identity integration (Strands runtime)

**Files owned by this context:**
- `CLAUDE.md` — this file
- `docs/architecture/adr/` — architecture decision records

## What this project is

An AWS enterprise GenAI platform built with CDK (TypeScript) and Python Lambdas.
It provides a governed, multi-use-case AI framework that sits on top of an
existing AWS Landing Zone. Think of it as the "managed layer" between raw
Bedrock models and enterprise users.

## Stack at a glance

| Layer | Technology |
|---|---|
| Infrastructure | AWS CDK v2 (TypeScript) — 5 stacks, plus three optional example stacks (use cases, an example AgentCore Gateway, and the example frontends' Cognito app client) |
| Lambda runtime | Python 3.12 + AWS Lambda Powertools |
| Agent runtime | Amazon Bedrock AgentCore Runtime (Strands agents) |
| Long-term memory | Amazon Bedrock AgentCore Memory |
| Agent identity | Amazon Bedrock AgentCore Identity (WorkloadIdentity) |
| LLM | Amazon Bedrock (Converse API — model-agnostic) |
| Vector store | S3 Vectors (default) or OpenSearch Serverless, or Amazon Bedrock Knowledge Bases (`vectorStoreBackend`) |
| Cache | DynamoDB (embedding cosine similarity) |
| Auth | Amazon Cognito + AWS WAF |
| Observability | CloudWatch EMF + X-Ray |

## Directory map

All source code lives under `src/`. Docs, config, and tooling remain at the project root.

```
src/
  infra/lib/stacks/       CDK stacks — read these to understand infrastructure
    foundation.ts         S3 (+ ingestion/feedback SQS queues), DynamoDB tables, OpenSearch Serverless or S3 Vectors (+ Bedrock Knowledge Base for bedrock-kb), ECR, AgentCore Memory
    security.ts           WAF rules, Cognito, Bedrock Guardrails, AgentCore Identity
    knowledge.ts          RAG pipeline, LLM-as-Judge, quality exceptions, feedback loop
    orchestration.ts      REST API + routes, runtime router, 4 runtimes (incl. the managed-agent AgentCore Harness), registry, ingestion, eval
    observability.ts      CloudWatch dashboard (platform-health), alarms, the nightly evaluation Lambda (model-eval), the daily model lifecycle check, and their schedules
    use-cases.ts          Example use cases — at least one per runtime; skip or customise for prod
    example-frontends.ts  The example frontends' own Cognito app client on the platform's user pool (cognito mode only); frontend_config.py reads its client ID; skip for prod
    example-tools.ts      Example AgentCore Gateway (a Lambda tool, and the mock MCP server as a target) and the mock MCP server; dev and test set agentcoreGatewayId and an mcpServers entry from its outputs; skip for prod

  services/shared/src/utils.py     THE most important file — read this first
                                  Contains: Logger/Tracer/Metrics, invoke_model,
                                  invoke_model_stream, get_embedding,
                                  ConversationStore, CostEnforcer, success/error

  services/runtime-router/         Master controller — entry point for all queries
  services/runtimes/simple-rag/    RAG + streaming + conversation history
  services/runtimes/strands/       Strands runtime — AgentCore Runtime container (preferred) or a Strands agent Lambda
  services/pipeline-executor/      Sequential multi-agent chaining (pipeline runtime)
  services/use-case-registry/      CRUD for registered use cases
  services/ingestion/              S3-triggered chunking + embedding + indexing, or Bedrock KB metadata + sync
  services/inbound-rag/            kNN retrieval from the use case's backend (OpenSearch Serverless, S3 Vectors or Bedrock KB)
  services/llm-judge/              LLM-as-Judge validation (Claude Haiku)
  services/semantic-cache/         Namespace-aware embedding cache
  services/circuit-breaker/        AppConfig feature flags
  services/pre-validation/         Comprehend language and PII checks (an image check is built but unused: requests can't carry an image yet)
  services/quality-exception/      HITL escalation writer (pure DDB write — first SFN state)
  services/hitl-review-api/        Human reviewer REST API (sends SFN task token on decision)
  services/hitl-notifier/          Expert + user email notifications (direct invocation, no SQS)
  services/feedback-loop/          Correction indexer → vector store (OpenSearch Serverless or S3 Vectors), or a document synced into Bedrock KB
  services/evaluation/             RAGAS-style nightly quality scoring
  services/example-gateway-tool/   get_office_hours and get_my_staff_number (checks the caller assertion, ADR-025) behind the example AgentCore Gateway (ExampleTools stack; dev and test)
  services/example-mcp-server/     Mock travel and expenses rates MCP server on a function URL, API key in Secrets Manager (ExampleTools stack; dev and test)
  services/model-lifecycle/        Daily check that no Bedrock model in use (settings or use case overrides) is being retired
  services/agent-dispatcher/       SFN DispatchAgent task — starts async agent execution; managed_agent.py runs managed-agent requests on the AgentCore Harness
  services/async-postprocessor/    SFN PostProcess task — writes result to <appName>-async-results
  services/query-status/           GET /query/{requestId} — polls <appName>-async-results for async responses
  services/agent-failure-handler/  SFN catch state — writes FAILED to <appName>-async-results, pushes to WebSocket
  services/ws-handler/             WebSocket API $connect / $disconnect — tracks connections in <appName>-ws-connections
  services/documents/              /registry/{useCaseId}/documents, /corrections and /golden-dataset — administrators manage a use case's documents, reviewed answers and golden dataset, and start its evaluation
  services/use-case-deletion/      POST and GET /registry/{useCaseId}/deletion — deletes a deregistered use case and its data for good, in the background; keeps a deletion record per deletion in the registry table
  services/knowledge-index/        Moves a use case's documents and reviewed answers when its knowledgeIndexName or vectorStoreBackend changes (started by the registry); daily orphaned-index check emailing the alert topic
  services/sessions/               GET /sessions, GET and DELETE /sessions/{sessionId} — the caller's own conversations; DELETE is GDPR erasure of turns and AgentCore Memory
  services/oidc-authorizer/        JWT authorizer (issuer JWKS): the REST API in authMode=oidc, and WebSocket $connect in cognito and oidc
  services/use-cases/research-assistant/  Example Strands agent Lambda, deployed by the optional use-cases stack
  services/use-cases/airline-tools/        The airline example's tools on the example Gateway (ExampleGatewayTool construct): flight status and fares, and the signed-in user's bookings, travellers, seat changes, new bookings and cancellations (caller assertion, ADR-025)

  frontend/hitl-review/            Admin console (React/Vite) — human reviews for reviewers, use cases for administrators
  frontend/use-case-chat/          Example chat UI (React/Vite) — sign in and chat with any registered use case
  tests/                           Tests against a deployed environment: system/ (api, runtimes, knowledge, checks, operations, network, use_cases) and optional load/
  scripts/                         Developer utilities (debug_lambda.py, seed_knowledge_base.py, get_test_token.py, clean_up_system_test.py, clean_up_network.py, websocket_check.py, frontend_config.py, teardown_environment.py, type_check.py)
  eval/                            Golden dataset for RAGAS evaluation

src/infra/config/env.example.json  Infrastructure config (networking, models, thresholds) — copy to env.dev.json to deploy; use cases are NOT defined here
docs/requirements.md               Requirements spec — what's built, what's still to do (FR-n / NFR-n IDs); open work and its order are GitHub issues + the Roadmap project
docs/architecture/adr/             ADRs 001–026 (see docs/architecture/adr/)
docs/architecture/                 Architecture overview, request and data flows (Mermaid), and draw.io diagrams (accelerator-layers.drawio.svg, shown in the README; accelerator-architecture.drawio.svg, shown in the architecture overview)
```

## How a request flows

```
POST /query?useCaseId=policy-assistant
  → runtime-router
      → circuit-breaker (AppConfig flags — standard + judge models, switches, budgets; never switches models itself)
      → cost-enforcer (DynamoDB global and per-user daily token budgets)
      → use-case registry lookup (DynamoDB) and access check (allowedGroups)
      → pre-validation (Comprehend language and PII checks)
      → cost-enforcer (the use case's daily token budget)
      → semantic-cache lookup (skip if multi-turn)
      → simple-rag runtime (SYNC)
          → inbound-rag (vector store kNN)
          → Bedrock invoke_model (sync or streaming, fallback_model_id supported)
          → llm-judge (Claude Haiku validates response)
          → quality-exception → <appName>-hitl-workflow SFN (if judge score < threshold)
          → semantic-cache store
          → audit log (DynamoDB metrics table)
          → return {requestId, answer, sources, judgeScore, sessionId}
      → strands / pipeline / managed-agent runtime (ASYNC — returns 202 without waiting for the agent)
          → <appName>-agent-execution SFN: agent-dispatcher → async-postprocessor
          → result written to <appName>-async-results (TTL 24h)
          → WebSocket push (if connectionId in request) OR client polls GET /query/{requestId} until result ready

<appName>-hitl-workflow SFN:
  WriteHitlRecord → NotifyExpertAndWait (WAIT_FOR_TASK_TOKEN, 24h timeout)
    → ReviewOutcome choice → NotifyUser → Done
  hitl-review-api sends task token to SFN when reviewer submits decision
```

## Key design decisions (see docs/architecture/adr/ for full rationale)

- **CDK TypeScript for infra, Python for Lambdas** — type-safe cross-stack refs, Bedrock SDK is Python-first
- **Bedrock Converse API** — model-agnostic, works with Claude/Titan/Llama/Mistral without code changes
- **Runtime strategy pattern** — simple-rag / strands / managed-agent / pipeline are pluggable, router doesn't care which runs
- **bedrock-agent was removed (ADR-020)** — Bedrock Agents Classic is in maintenance mode and accounts without its use in the past 12 months can't create agents; `strands` and `managed-agent` (AgentCore Harness, ADR-024) are the agent runtimes. Bedrock Knowledge Bases stay: the `bedrock-agent` / `bedrock-agent-runtime` boto3 clients in ingestion, inbound-rag and llm-judge are for them
- **Semantic cache scoped per use-case namespace** — HR answers don't pollute contract-review cache
- **DynamoDB index query for cache** — each lookup compares up to 5,000 of the use case's unexpired entries (vectors stored as binary), then reads a match's answer from the table; ADR-002 documents the migration path to a vector index
- **Sentence-boundary chunking by default** — preserves semantic coherence vs fixed word-count
- **Automatic model failover (ADR-010)** — `invoke_model` / `invoke_model_stream` accept `fallback_model_id`; `choose_models()` in utils (router, each pipeline step, judge) calls a model's fallback first once its failures in the last 15 minutes reach `modelFailoverThreshold`, for every model (a use case's own, the deployment's, the judge's); per-use-case daily token budgets enforced via `CostEnforcer.check_use_case_budget()`
- **Step Functions for async + HITL (ADR-011)** — agent runtimes return 202 async to bypass 29s API GW timeout; HITL uses WAIT_FOR_TASK_TOKEN pattern so reviewers have 24h without holding a Lambda

## Conventions to follow when editing

### Python Lambdas
- Always import `logger`, `tracer`, `metrics` from `utils` (never create new instances)
- Use `@tracer.capture_lambda_handler` + `@logger.inject_lambda_context` + `@metrics.log_metrics` on every handler
- Use `@tracer.capture_method` on significant helper functions
- Log with `logger.info/warning/error/exception` — never `print()`
- Metrics via `metrics.add_metric("Name", MetricUnit.Count, value)` — these flow to CloudWatch automatically
- Powertools adds a `service` dimension to every metric, and the alarms select on it, so every Lambda (and the Strands container) uses `POWERTOOLS_SERVICE_NAME: METRICS_SERVICE` from `lib/metrics.ts`, never its own name. A metric an alarm counts across the platform has one publisher without `UseCaseId`; other copies get `metrics.add_dimension(name="UseCaseId", …)`
- Use `logger.append_keys(request_id=..., use_case_id=...)` at the top of each handler for correlation
- Return `success(body)` or `error(message, status_code)` from API handlers — never raw dicts
- All boto3 clients initialised at module level (reused across warm invocations)
- Never hardcode model IDs — always read from `os.environ["BEDROCK_MODEL_ID"]`
- Embed text that's stored and searched (chunks, reviewed answers) with `get_embedding(text, DOCUMENT)`; questions use the default `QUERY`. Vector stores tag each vector with `embeddingModel` and filter searches on it — keep that in any new backend

### CDK TypeScript
- All stacks receive typed `Props` and expose typed `outputs` — never pass raw strings between stacks
- `sharedEnv` dict defined once per stack, spread into each Lambda `environment`
- Powertools layer referenced by ARN — defined once in `lib/powertools-layer.ts`; bump `POWERTOOLS_LAYER_VERSION` there when upgrading
- Shared utils layer via `sharedUtilsLayer(this)` from `lib/shared-utils-layer.ts` — each stack builds its own copy. Never pass it (or anything that changes on every deploy) between stacks: the cross-stack export locks, and every `utils.py` change would fail to deploy
- Never write a literal `arn:aws:` — use `arn:${partitionOf(this)}:` (from `lib/partition.ts`) so stacks also deploy to GovCloud and China
- Never hardcode a resource name — build it with `names.name("…")` from `resourceNames(config)` (`lib/names.ts`), so every name starts with `appName`; `names.underscored(…)` where AWS allows no hyphens (AgentCore), `names.global(…)` for bucket-style names. Pass names to Lambdas as environment variables; handlers read them with no fallback
- Tag every stack via `Object.entries(props.tags).forEach(...)` pattern
- Lambda defaults in `LAMBDA_DEFAULTS` const — override per function only where needed
- Create Lambdas with `AcceleratorFunction` (`lib/constructs/accelerator-function.ts`), not `lambda.Function` — it owns the `/aws/lambda/<functionName>` log group. Never set retention or a removal policy on a log group: `LogGroupSettings` (`lib/log-groups.ts`) sets both on every one, from `logRetentionDays` and `retainLogsOnDelete`. Pass `cdkHelperLogGroup(this)` as an `AwsCustomResource`'s `logGroup`, and use `logs.LogRetention` with `logRetentionDays(config)` for a group an AWS service creates
- Load function and layer code with `serviceCode(...)` (`lib/service-code.ts`), not `lambda.Code.fromAsset` — it leaves `tests/` and Python caches out of the package, so a local test run doesn't make the next deploy upload new code
- Bedrock invoke permissions use `bedrockModelResources(this, config)` from `lib/bedrock-iam.ts` — never a Region-scoped `foundation-model/*` ARN. With `allowedModelIds` set it grants only those models and the embedding model, so IAM enforces the list too. Default models are called through cross-Region inference profiles (`eu.*`), which need the profile ARN plus the model in every destination Region
- Bedrock Knowledge Base IDs come from `fo.bedrockKnowledgeBaseId` / `fo.bedrockKnowledgeBaseDataSourceId` (Foundation creates the KB or passes an existing one through), never from config directly; grant KB permissions when those are set, not when the deployment's `vectorStoreBackend` is `bedrock-kb`, because individual use cases can choose the KB (ADR-019)
- A Lambda that picks a backend reads the use case's `vectorStoreBackend` with `vector_store_backend(use_case)` and passes it to `get_vector_store(backend)`; the `VECTOR_STORE_BACKEND` env var is only the deployment default
- Put a Lambda in the VPC by spreading `lambdaNetwork(fo.vpc, fo.lambdaSg)` (`lib/lambda-network.ts`), or Orchestration's `vpcLambdaDefaults` which includes it — never `fo.vpc` directly. Both are unset with `serviceNetwork: "public"` (ADR-021), and the helper then leaves the Lambda outside any VPC
- Any Lambda that calls `get_vector_store()` needs `s3VectorsAccessStatement(fo.s3VectorBucketArn)` from `lib/s3vectors-iam.ts` when the bucket exists (s3vectors backend), plus `aoss:APIAccessAll` on the collection for the opensearch backend, and the `VECTOR_STORE_BACKEND` / `S3_VECTOR_BUCKET_NAME` env vars
- Model IDs are retired by Bedrock over time — when changing defaults, follow the checklist in `docs/runbooks/bedrock-model-access.md` (Model lifecycle) so config, construct defaults and handler fallbacks stay in step

### Comments and docstrings
- Follow "Comments and docstrings" in `CONTRIBUTING.md`: Google-style docstrings in Python, TSDoc (`/** */`) in TypeScript
- Every Python module starts with a docstring; for a Lambda the first line is `<Name> Lambda — <one-line role>.`
- Every exported TypeScript item gets a `/** */`; every `AcceleratorConfig` field too, worded to match `docs/configuration.md`
- Function docstrings only where the name and type hints don't say enough; no version history in comments
- `ruff check` enforces the Python rules; ESLint (`jsdoc/require-jsdoc`) enforces the TypeScript ones in `src/infra`
- `python src/scripts/type_check.py` runs mypy (`mypy.ini`) on every Lambda, the shared utils and `src/scripts`, one folder at a time, with the Strands container's pinned packages installed through `requirements-dev.txt`'s constraint; fix a type error rather than silencing it, and give `# type: ignore[code]` a comment saying why when it's the stubs that are wrong

### Tests
- Lambda tests are **co-located** — each Lambda has a `tests/test_handler.py` alongside its `src/`
- Shared utils tests (`ConversationStore`, `CostEnforcer`) live in `src/services/shared/tests/`
- CDK infrastructure tests live in `src/infra/tests/`
- Frontend component tests live in `src/frontend/{app}/src/tests/`
- No AWS credentials needed — mock with `monkeypatch.setattr` or `unittest.mock.patch`
- Install dev dependencies (once): `pip install -r requirements-dev.txt`
- Run all Lambda tests: `cd src/services && pytest .`
- Run a single Lambda's tests: `cd src/services && pytest runtime-router/tests/`
- Developer script tests live in `src/scripts/tests/`; run them from the repo root with `pytest src/scripts/tests`
- System tests run against a deployed environment and live in `src/tests/system/`, one folder per area (`api/`, `runtimes/`, `knowledge/`, `checks/`, `operations/`, `network/`, `use_cases/`), with shared setup in `src/tests/conftest.py`; run with `pytest src/tests/system --env dev -v -rs`. Optional load tests live apart in `src/tests/load/` (`-m costly`). Every question counts against the test user's daily token budget. A change in what a deployment does adds or updates one, and a bug found on a deployment gets one; see `docs/guides/testing.md` for naming and fixtures

### Requirements and issues
- Follow "Requirements and issues" in `CONTRIBUTING.md`, and "The Roadmap, labels and milestones" in `docs/guides/maintaining.md`: `docs/requirements.md` owns what each requirement is and its status; GitHub issues and the org's Roadmap project own who, what next and the order of work
- An issue links to its requirement by ID (`FR-n: …` title, Requirement work form) and never copies its wording or criteria; it starts with a plain-English Summary: what happens now, why it matters and what will change
- A PR description follows `.github/pull_request_template.md`: `Closes #n` (or `No issue:` and why), and the PR that delivers work ticks its criteria and updates the status in the same change
- Agreed work is an issue, never a Roadmap draft item: open it once it's agreed and, for requirement work, in the spec, without waiting for work to start. An issue without a milestone is in the Backlog; add one to a milestone only if that stage can't be finished without it
- Every unticked criterion needs an open issue, unless its row says work on another requirement covers it or it depends on a trial that has its own issue. Check each issue's *Acceptance criteria covered* section, not just its FR numbers
- Set the Roadmap's FR and Phase fields only for work that delivers or tests a requirement (NFRs have no phase); leave them blank for publishing tasks, and for bugs until it's clear which requirement they affect
- A new requirement gets its row by a PR to `docs/requirements.md` before any issue tracks it; a dropped one moves to Explicitly Out of Scope and its issue closes as not planned
- Use `gh` only for issues, sub-issues, labels, milestones and the Roadmap project, never for PRs, merges, releases or repo settings unless the maintainer says so for that task. PRs are opened by hand from the title and description you give
- Read the order of work from the Roadmap project (`gh project item-list 3 --owner cloud-accelerators`) and check an issue's state with `gh` rather than assuming it

### README.md
- Keep `README.md` in sync with any changes that affect the product name, description, project structure, or Getting Started steps
- Product display name is **GenAI Platform Accelerator** — use this exact string in the README title and any user-facing copy
- If you add a Lambda, update the directory map in the README
- If you add an API endpoint, update its table in `docs/api-reference.md`
- If you add or change an alarm, or the metric or dimensions it watches, update `docs/guides/alarms-and-metrics.md` (a CDK test fails if an alarm is missing)
- If you change a Getting Started step (install, deploy order, config field), update the relevant README section
- If you add or change a field in `AcceleratorConfig` (`src/infra/lib/config.ts`), update its section's table in `docs/configuration.md` — field name, type, default, scope where the table has one, and a description — and add it to `env.example.json` (an optional field with no default as a commented-out `_<field>` key, which the stacks ignore). Only fields every deployer must fill in also go in the README's Getting Started step 2 table
- If you add a new option to an enum config field (`authMode`, `networkMode`, `vectorStoreBackend`), update the relevant comparison table in `docs/configuration.md`
- If you add an ADR, add its row (status, date, summary) to the ADR index `docs/architecture/adr/README.md`, and update the ADR range in the README's project structure and in this file's directory map
- Never leave a config field undocumented — `docs/configuration.md` is the single source of truth for deployers
- Write dates in docs as `dd-mm-yyyy` (UK format); leave dates in code, config and API examples, and in the generated `CHANGELOG.md`, as they are (see "Dates" in `CONTRIBUTING.md`)
- Never hard-code a stack, resource, environment, account or Region name in docs: commands use `${STACK}<Kind>-${ENV}`, `${APP}-<kind>`, `${REGION}` and `${ACCOUNT}`, set by `accelerator_config.py --shell`, with that setup before a doc's or section's first command; prose writes `<appName>-<kind>` or "the <Kind> stack" (see "Names" in `CONTRIBUTING.md`)

## Environment config (src/infra/config/env.dev.json)

**Never committed.** Copy from `env.example.json`. This file is **infrastructure config only** — networking, model IDs, and runtime thresholds. Use cases are not defined here; they are registered at runtime via `POST /registry` (no CDK deploy needed).

Key values:

| Key | What it controls |
|---|---|
| `deploymentType` | `dev` or `prod` rules (missing = `prod`; anything else fails synth); never decide this from the environment name, use `isProduction(config)` |
| `enableWafThreatRules` | WAF known bad inputs and IP reputation rule groups: optional in dev, required in production |
| `logRetentionDays` | Days every log group keeps its logs (default: 90); shortening it deletes older logs |
| `bedrockModelId` | Primary LLM for inference |
| `judgeModelId` | Cheaper model for LLM-as-Judge (default: Haiku); fallback `judgeFallbackModelId` (default: `bedrockModelId`) |
| `similarityThreshold` | Cache hit threshold 0–1 (default: 0.92) |
| `judgeConfidenceThreshold` | Min score 1–6 before HITL (default: 3; 6 sends every answer to review) |
| `fallbackModelId` | Retried on a failed call; called first while `bedrockModelId` keeps failing |
| `modelFailoverThreshold` | Failures of a model in 15 minutes before its fallback is called first |
| `allowedModelIds` | Models use cases may choose (registry refuses others; unset = any); `resolve_models()` in utils falls back to the default models for one no longer allowed |
| `promptRouters` | Up to 3 named Intelligent Prompt Routing routers (Foundation creates them, or `arn`); a `simple-rag` use case chooses one as `modelId: "prompt-router:<name>"`, resolved to the ARN at runtime from SSM (`prompt_routers()` in utils), never a deployment, fallback or judge model (ADR-016) |
| `guardrail` | Topic deny, PII handling, competitor blocking |

## DynamoDB tables

| Table | Purpose | Key |
|---|---|---|
| `<appName>-semantic-cache` | Embedding vectors + validated answers | `cacheKey` (hash of namespace:query); `byNamespace` index (use case, then expiry) with only what a lookup compares |
| `<appName>-metrics` | Audit log per request (90-day expiry) | `pk=REQUEST#{id}`, `sk=timestamp` |
| `<appName>-hitl-queue` | Pending human reviews | `reviewId` |
| `<appName>-use-case-registry` | Registered use cases + runtime config; also a deletion record per use case deleted for good (`deletion#{useCaseId}#{startedAt}`) | `useCaseId` |
| `<appName>-conversations` | Conversations: one session each, its owner's record at `turnIndex` -1, then its turns; `byUser` index lists a caller's | `sessionId` + `turnIndex` |
| `<appName>-cost-budgets` | Daily token usage counters; also model failure counters in 5-minute slots (`model-failure:{modelId}:{slot}`) for the circuit | `budgetKey` (date- or slot-scoped) |
| `<appName>-ingestion` | Document ingestion status | `documentId` |
| `<appName>-async-results` | Async agent execution results (TTL 24h) | `requestId` |
| `<appName>-ws-connections` | Active WebSocket connections for async result push (TTL 24h) | `connectionId` |

## Adding a new Lambda

1. `mkdir -p src/services/my-lambda/src`
2. Create `src/services/my-lambda/src/handler.py` — import from `utils`, add Powertools decorators
3. Only create `src/services/my-lambda/requirements.txt` if the Lambda needs packages **beyond** what the layer and runtime already provide:
   - `aws-lambda-powertools` → provided by the Powertools Lambda layer — do NOT add
   - `boto3` / `botocore` → provided by the Lambda runtime — do NOT add
   - Anything else (e.g. `pypdf`, `strands-agents`) → add to `requirements.txt` and enable CDK bundling (see below)
4. Add to relevant CDK stack in `src/infra/lib/stacks/` with `layers: [powertoolsLayer, sharedUtilsLayer(this)]` (`lib/shared-utils-layer.ts`)
   - If the Lambda has a `requirements.txt`, use `serviceCode` with bundling:
     ```typescript
     code: serviceCode("../services/my-lambda", {
       bundling: {
         image: lambda.Runtime.PYTHON_3_12.bundlingImage,
         command: ["bash", "-c",
           "pip install -r requirements.txt -t /asset-output --quiet && cp -au . /asset-output",
         ],
       },
     }),
     ```
   - If no `requirements.txt`, use plain `serviceCode("../services/my-lambda")` (`lib/service-code.ts`)
5. Add env vars to `sharedEnv` or function-specific env block
6. Write tests in `src/services/my-lambda/tests/test_handler.py`

## Adding a new use case

Register at runtime (no CDK deploy needed), with an administrator's token, or in the admin console's Use cases tab:
```bash
curl -X POST https://{api}/registry \
  -H "Authorization: Bearer {token}" \
  -d '{
    "useCaseId": "my-use-case",
    "runtime": "simple-rag",
    "allowedGroups": ["*"],
    "knowledgeIndexName": "my-index",
    "systemPrompt": "You are...",
    "chunkStrategy": "semantic"
  }'
```

Set these once per terminal, from the repository root in the virtual environment. They give the commands below your deployment's Region and the names of its stacks and resources (`dev` is the environment; use yours):

```bash
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py dev --shell)"
```

Upload documents — ingestion is automatic:
```bash
aws s3 cp ./docs/ s3://${APP}-knowledge-${ACCOUNT}-${REGION}/documents/my-use-case/ --recursive
```

## Common tasks

Commands that name stacks or resources use the variables `eval "$(python src/scripts/accelerator_config.py dev --shell)"` sets (README step 3): `ENV`, `REGION`, `ACCOUNT`, `APP` and `STACK`.

**Run tests:**
```bash
pip install -r requirements-dev.txt
cd src/services && pytest .
```

**Deploy a single stack:**
```bash
cd src/infra && npx cdk deploy ${STACK}Orchestration-${ENV} --context env=${ENV}
```

**Check what CDK will change:**
```bash
cd src/infra && npx cdk diff --all --context env=${ENV}
```

**Seed knowledge base manually:**
```bash
python src/scripts/seed_knowledge_base.py \
  --source-dir ./my-docs \
  --endpoint {opensearch-endpoint} \
  --index my-use-case
```

**Test a query locally (with real AWS credentials):**
```bash
aws lambda invoke \
  --function-name ${APP}-runtime-router \
  --payload '{"body":"{\"query\":\"test\",\"useCaseId\":\"policy-assistant\"}","requestContext":{"authorizer":{"claims":{"sub":"test-user"}}}}' \
  response.json && cat response.json
```
