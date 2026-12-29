# Testing

How the Accelerator is tested: what each kind of test checks, where it lives, how to run it, and what a change needs to come with.

---

## Kinds of test

| Kind | What it checks | Where | Needs AWS? | Run by |
|---|---|---|---|---|
| **Unit** | One Lambda, stack, construct, script or UI component on its own, with AWS mocked | Next to the code it tests (below) | No | The [verification gate](../../CONTRIBUTING.md#verification-gate), before every push |
| **System** | The whole deployed platform, with nothing mocked: real sign-in, Bedrock, IAM, networking and quotas | `src/tests/system/` | Yes, and a deployment | You, after a deploy |
| **Load** | Many requests at once: they all finish, and throttled calls are retried | `src/tests/load/` | Yes, and a deployment | You, occasionally ([optional](#load-tests-optional)) |

Unit tests are fast and catch logic errors. System tests catch what only a real deployment shows: permissions, networking, quotas, model behaviour and how the services fit together. Integration tests, running several services together against mocked or local AWS, aren't used: the services this platform depends on most (Bedrock, AgentCore, S3 Vectors) can't be emulated well, and most problems found so far only showed in a real deployment. `src/tests/integration/` is kept free for them if that changes, and `src/tests/ui/` for browser tests of the example frontends.

### Where unit tests live

| Code | Tests | Run |
|---|---|---|
| CDK stacks and constructs | `src/infra/tests/` | `cd src/infra && npm test` |
| Developer scripts | `src/scripts/tests/` | `pytest src/scripts/tests` |
| Example frontends | `src/frontend/<app>/src/tests/` | `npm run test:hitl-review`, `npm run test:use-case-chat` |
| Lambdas | `src/services/<lambda>/tests/` | `cd src/services && pytest .` |
| Shared utilities | `src/services/shared/tests/` | `cd src/services && pytest .` |

Run the Python tests with the repository's virtual environment active (`source .venv/bin/activate`, once per shell), after installing the test dependencies once with `pip install -r requirements-dev.txt`. Run the frontend tests from the repository root, after `npm ci` there. To run one Lambda's tests, name its folder: `cd src/services && pytest runtime-router/tests/`.

### Coverage

Coverage isn't measured by the gate or CI, and there's no target to meet: the unit tests mock AWS, so they can run every line and still miss what only a deployment shows, which is what the system tests are for. Take a reading now and then instead, such as before a release, and look at the files with the lowest coverage for untested branches that matter, such as error handling in a Lambda that every question or document goes through.

For the Lambdas, the shared utilities and the Strands container, with the virtual environment active, install `pytest-cov` once, then run the tests with it. The report lists the least-covered files first:

```bash
pip install pytest-cov
(cd src/services && pytest . -q --cov=. --cov-report= && coverage report --omit='*/tests/*' --sort=cover)
```

For the CDK stacks and constructs. The report covers every file in `src/infra/lib`, and Jest also writes an HTML report to `src/infra/coverage/`:

```bash
(cd src/infra && npx jest --coverage --collectCoverageFrom='lib/**/*.ts')
```

Both leave their data in files `.gitignore` already ignores (`.coverage`, `coverage/`). The frontends' coverage isn't measured, because Vitest needs an extra package for it.

### Debugging

The repository doesn't include editor settings: `.vscode/` is in `.gitignore`. In VS Code, the Python extension's Testing view runs and debugs the unit tests: point it at the repository's `.venv`, and run the Lambda tests from `src/services`, whose `pytest.ini` sets the import mode they need.

To step through a Lambda handler against real AWS services, `src/scripts/debug_lambda.py` calls one directly with a test event. Set `SERVICE` and `EVENT` in it, set the environment variables that handler reads, as its stack does, and run it under the debugger. It calls real AWS services, so it needs credentials for a deployment.

---

## System tests

System tests check a deployed environment as a whole: real sign-in, Bedrock, IAM, networking and quotas, with nothing mocked. They live in `src/tests/system/`, in one folder per area of the platform, and share their setup with the [load tests](#load-tests-optional):

```
src/tests/
  conftest.py      shared setup: finds the deployment, signs in, checks the token budget, registers
                   the test use cases, uploads the test documents, cleans up afterwards
  pytest.ini       markers and settings
  data/            the test use cases and documents, including scanned, mixed and one-sentence PDFs, an HTML page and a CSV file
  system/
    api/           sign-in, roles, the API's refusals and the WebSocket API
    runtimes/      simple-rag, the Strands agent, the managed agent, pipelines, Gateway and MCP server tools, caller identity and prompt routing
    knowledge/     ingestion, and a use case on a Bedrock Knowledge Base
    checks/        guardrails and human review
    operations/    the daily model lifecycle check and its alarm, model failover, allowed models and
                   point-in-time recovery
    network/       the deployment's network matches its settings
    use_cases/     the example use cases, when the UseCases stack is deployed
  load/            many requests at once; optional
```

### The folders

Run them all after every deploy; together they take 40 minutes to an hour or more, depending on the deployment. Run one folder when you've changed only that area.

| Folder | What it checks | Time and cost | Changes the deployment? |
|---|---|---|---|
| `api/` | Sign-in, sessions, async answers, input checks, the WAF and roles | Seconds | Yes, for the run ([below](#test-data-and-clean-up)) |
| `checks/` | Pre-validation, guardrails, the judge, human review, scrubbing personal details from audit records and a use case's token budget | About a minute | Yes, for the run |
| `knowledge/` | Ingestion of every document type, documents and golden datasets, Knowledge Bases and index moves | About a minute, plus up to five for the index move; up to five more with a Knowledge Base, while it syncs | Yes, for the run |
| `network/` | The network matches `serviceNetwork`, `agentcoreInVpc` and `networkMode` | Seconds; free | No, it only reads |
| `operations/` | The model lifecycle check, model failover, allowed models, AppConfig switches, alarm emails, the failure alarms, point-in-time recovery, and how long logs and old file versions are kept | A few minutes; the failover test asks two questions, the incident-switches test waits up to 90 seconds for the circuit breaker to re-read AppConfig, the alarm email test up to 90 seconds for its result, the failure alarms up to 5 minutes, and the dead-letter queue alarms up to 20, since SQS can take 15 minutes to publish an empty queue's metrics again. The disruptive test takes about two minutes and asks a few questions | Yes, briefly: see below |
| `runtimes/` | Every runtime answering, agents' tools, caller identity and prompt routers | About a minute | Yes, for the run |
| `use_cases/` | The example use cases, the airline example, deleting a use case, and the nightly evaluation | About three minutes; the evaluation runs twice (once in the background), each about 40 model and embedding calls, a few cents, outside the test user's budget | Yes, briefly: see below |

The tests in `api/`, `runtimes/`, `knowledge/` and `checks/` ask questions, which count against the test user's [token budget](#the-token-budget), and cost a few cents in model calls.

What every test in each folder checks is listed in [What the system tests check](what-the-system-tests-check.md).

### Running them

Set these once per terminal, from the repository root in the virtual environment. They give the commands below your deployment's Region and the names of its stacks and resources (`dev` is the environment; use yours):

```bash
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py dev --shell)"
```

From the repository root, in the virtual environment, with AWS credentials for the deployment's account:

```bash
pytest src/tests/system --env ${ENV} -v -rs
pytest src/tests/system/runtimes --env ${ENV} -v -rs
pytest src/tests/system/network --env ${ENV} -v -rs
```

`-v` lists each test and its result. `-rs` adds a short block at the end listing every skipped test and why, such as `this deployment has no WebSocket API`; the last line counts them (`16 passed, 2 skipped`).

`--env` picks `src/infra/config/env.<env>.json`; everything else (API address, user pool, bucket, stack names) comes from the deployment's stack outputs.

### Before they run

- **They refuse** to run while any stack is deploying, or against a deployment whose `deploymentType` isn't `"dev"` unless you add `--allow-prod`. That includes a test environment that mirrors production.
- **Tests that call the API sign in as the test user**, `system-test@example.com`, which is in the first `adminGroups` group so it can register the test use cases. Two more users check the roles: `system-test-reviewer@example.com`, in the first `reviewerGroups` group, decides the test reviews, because no one may decide a review of their own question; `system-test-member@example.com`, in no group, checks what ordinary users are refused. `system-test-frontends@example.com`, also in no group, signs in through the ExampleFrontends stack's app client instead of the platform's. Each is created on first use, with a shared password and its own MFA secret kept in `~/.accelerator` (`system-test-password`, `system-test-totp`, `system-test-reviewer-totp`, `system-test-member-totp`, `system-test-frontends-totp`), so later runs sign in without setting up MFA again. Each signs in once per run. Its token lasts an hour, so it's renewed a few minutes before it runs out, with Cognito's refresh token, or by signing in again if that fails; a run of any length keeps working. To use the test user from the command line, see [A test user for scripts](../runbooks/managing-users.md#a-test-user-for-scripts).
- **They check the test user's token budget.** See below.

### The token budget

Every question the tests ask counts against the test user's daily token budget, `perUserDailyTokenBudget` (100,000 by default), like any other user's. "Daily" is a UTC day: the counter starts again at midnight UTC. A full run uses about 256,000 tokens with the example stacks and about 85,000 without them, so with the default, a run with the example stacks can't finish and one without them fits once a day. A few test runs, or one [load test](#load-tests-optional), can use it up.

- **Before a run,** the tests read what the test user has left. With fewer than 20,000 tokens left, they stop at once, saying so, instead of failing test by test.
- **After a run,** the last line says what it used, for example `Token budget: this run used 18,400 tokens; 61,600 of 100,000 left today (UTC)`.
- **The limit they read** is the one the deployment applies: AppConfig's deployed value, or `env.<env>.json` if AppConfig can't be read.

For a dev or test deployment, raise the budget so a day of testing fits: set `perUserDailyTokenBudget` in AppConfig for an immediate change, and in `env.<env>.json` so a deploy doesn't put it back ([changing settings without a deploy](../configuration.md#changing-settings-without-a-deploy-appconfig)) ([Cost Budget Exhaustion](../runbooks/cost-budget-exhaustion.md)). In production it's every user's budget too, so choose a value that suits them and leaves room for the test runs you plan, or raise it in AppConfig for the day you test and put it back afterwards.

### Test data and clean-up

Tests that ask questions register their own use cases, `system-test`, `system-test-hitl`, `system-test-no-judge`, `system-test-agent`, `system-test-pipeline`, `system-test-agent-pipeline` and `system-test-broken-agent`, among others (defined in `data/use-cases.json`), and upload the documents in `data/documents/` to `documents/system-test/` in the knowledge bucket. Where the deployment has a Bedrock Knowledge Base, the Knowledge Base tests add `system-test-kb`, with one document in `documents/system-test-kb/`. If the use cases already exist, they're updated to those definitions. Each question starts a fresh conversation, so runs don't affect each other, and the use cases have the semantic cache off, so every run exercises the runtimes. The `api/`, `runtimes/`, `knowledge/` and `checks/` tests and the load tests use them; as does the failover test in `operations/`; the other `network/` and `operations/` tests create nothing. The `use_cases/` tests ask the example use cases instead, so their audit records and conversation turns stay with those use cases, as any user's would, and expire on the usual schedule. They first wait for the sample documents the UseCases stack uploads to be indexed. If `documents/hr-assistant/` or `documents/research-assistant/` is empty, such as after its documents were deleted, they upload the sample HR policy to it, the sample IT service desk guide to an empty `documents/it-service-desk/` where the deployment has the managed-agent runtime, the sample travel and expenses policy to an empty `documents/expenses-assistant/` where it has the example MCP server, and the sample airline policy to an empty `documents/airline-assistant/` where it has `agentcoreGatewayId`, as the UseCases stack does when it deploys ([the sample documents](../examples/README.md#the-sample-documents)); if `hr-assistant` has no golden dataset, they upload the sample one from `src/eval/hr-assistant/`, as the `knowledge/` test that starts an evaluation does. Both are kept, like files you upload yourself, and the tests never replace files already there. The evaluation test also adds a day's scores to the evaluation metrics, as the nightly run does.

**After the last test, the run cleans up automatically, even when tests fail.** It runs the clean-up script, `src/scripts/clean_up_system_test.py`, for the test use cases:

| Left by a run | After the run |
|---|---|
| Async results from agent and pipeline requests | Expire after 24 hours |
| Audit records, conversations (their records and turns) and cached answers from their requests | Deleted |
| Human reviews their requests opened, and correction files | Deleted; pending reviews' workflows are stopped first |
| Ingestion status records for those documents | Deleted |
| Lambda logs, X-Ray traces and Step Functions history | Kept for their retention periods |
| Records of their deletions, which `system-test-delete` leaves on every run | Deleted, so they don't pile up. A real use case's deletion records are kept for good |
| The test use cases' registry records | Deleted |
| The test use cases' recorded changes | Deleted, apart from the entry that deleting each registry record adds a moment later, which the next run's clean-up deletes |
| The test user and its files in `~/.accelerator` | Kept, so the next run doesn't set up MFA again |
| The test user's AgentCore Memory: events and extracted memories, from every session | Deleted. AgentCore extracts memories a few minutes after each question, often after the run's clean-up, so the next run's clean-up deletes those |
| Their chunks in a Bedrock Knowledge Base | Removed at the sync the clean-up starts |
| Their documents in `documents/system-test/` and `documents/system-test-kb/`, with any Knowledge Base metadata files, and the `system-test` index in S3 Vectors or OpenSearch Serverless | Deleted |

**To keep what a run created,** for example to look into a failure, add `--keep`:

```bash
pytest src/tests/system/checks --env ${ENV} -v --keep
```

**To clean up by hand,** after `--keep` or when a run didn't finish (stopped with Ctrl-C, or the machine slept), run the clean-up script. It covers every test use case, including `system-test-kb`, and touches nothing else. It needs no sign-in token. The first command lists what's left; the second deletes it:

```bash
python src/scripts/clean_up_system_test.py ${ENV}
python src/scripts/clean_up_system_test.py ${ENV} --delete
```

If it deleted documents and the deployment has a Knowledge Base, it starts a sync so their chunks leave it; if a sync is already running it says so, and running it again a few minutes later starts one. A review still `PENDING` has a human review workflow waiting for a decision; the script stops that workflow first, then deletes the review. A stopped workflow ends as aborted, not failed, so the review workflow failure alarm isn't set off; one it can't find by its request is ended with a `SystemTestCleanUp` failure instead.

The same script cleans up any other test use case, such as one created to try the [example frontends](example-frontends.md): name it with `--use-case`, repeated for more than one. It deletes everything belonging to that use case, so only use it for test use cases:

```bash
python src/scripts/clean_up_system_test.py ${ENV} --use-case hitl-demo
python src/scripts/clean_up_system_test.py ${ENV} --use-case hitl-demo --delete
```

**To remove the test users as well,** delete them from the user pool and remove their local files. The next run creates them again and sets up MFA:

```bash
eval "$(python src/scripts/accelerator_config.py dev --shell)"
POOL=$(aws cloudformation describe-stacks --region ${REGION} --stack-name ${STACK}Security-${ENV} --query "Stacks[0].Outputs[?OutputKey=='UserPoolId'].OutputValue" --output text)
aws cognito-idp admin-delete-user --region ${REGION} --user-pool-id ${POOL} --username system-test@example.com
aws cognito-idp admin-delete-user --region ${REGION} --user-pool-id ${POOL} --username system-test-reviewer@example.com
aws cognito-idp admin-delete-user --region ${REGION} --user-pool-id ${POOL} --username system-test-member@example.com
aws cognito-idp admin-delete-user --region ${REGION} --user-pool-id ${POOL} --username system-test-frontends@example.com
rm -f ~/.accelerator/system-test-password ~/.accelerator/system-test-totp ~/.accelerator/system-test-reviewer-totp ~/.accelerator/system-test-member-totp ~/.accelerator/system-test-frontends-totp ~/.accelerator/id-token
```

### Markers

Tests for a feature a deployment doesn't have skip themselves, saying why (shown with `-rs`), and tests that cost more or change the deployment only run when you ask:

| Marker | Meaning |
|---|---|
| `agentcore` | Needs the Strands container on AgentCore Runtime |
| `costly` | Sends many requests; runs only with `-m costly` |
| `disruptive` | Changes the live deployment for a moment; runs only with `-m disruptive` |
| `example_frontends` | Needs the ExampleFrontends stack (`authMode: "cognito"`): a test user signs in through its app client ([example frontends](example-frontends.md)) |
| `example_gateway` | Needs the ExampleTools stack's Gateway as `agentcoreGatewayId`: the tests check the configured Gateway has its `office-hours` target ([the example Gateway](../examples/example-tools.md#the-example-gateway)) |
| `example_gateway_mcp` | Needs the ExampleTools stack's Gateway as `agentcoreGatewayId`, with its `expenses-rates` MCP server target ([the example MCP server](../examples/example-tools.md#the-example-mcp-server)) |
| `example_gateway_staff` | Needs the ExampleTools stack's Gateway as `agentcoreGatewayId`, with its `staff-records` target, which checks the caller assertion ([the example Gateway](../examples/example-tools.md#the-example-gateway)) |
| `example_mcp_server` | Needs the ExampleTools stack's mock MCP server as an `mcpServers` entry named `expenses-rates` ([the example MCP server](../examples/example-tools.md#the-example-mcp-server)) |
| `example_use_cases` | Needs the UseCases stack. Waits for its sample documents to be indexed, and uploads one to any of its document folders that's empty |
| `knowledge_base` | Needs a Bedrock Knowledge Base: `vectorStoreBackend: "bedrock-kb"`, `enableBedrockKnowledgeBase: true` or `bedrockKnowledgeBaseId` |
| `websocket` | Needs the WebSocket API; skipped with `networkMode` other than `regional-waf`, or `authMode: "api-key"` |

The markers are checked for each test, after its module and session fixtures are set up. A module or session fixture that needs one of these features calls `skip_without("<marker>", deployment)` from `conftest.py` first; otherwise, on a deployment without the feature, its tests fail during setup instead of skipping.

### When one fails

Each test is named for what it proves, and each file's docstring says what it checks, so the failure line says what broke. Add `--keep` and rerun to look at what the failing run created; [Debugging a request](../../.claude/skills/debug-request/SKILL.md) traces one request through the logs, and the [runbooks](../runbooks/README.md) go further. Names below start with your `appName` (`<appName>`).

| Symptom | Likely cause | Where to look |
|---|---|---|
| `401 Unauthorized` | The test user's token is for another user pool, for example after a teardown and redeploy | Delete the test user's local files ([above](#test-data-and-clean-up)) so the next run creates it again |
| `403` that is in the access log | API resource policy or a missing route | [CDK Deploy Failures](../runbooks/cdk-deploy-failures.md#the-api-returns-403-messageforbidden) |
| `403 {"message":"Forbidden"}`, and nothing in `/<appName>/api-access` | WAF blocked the request | WAF sampled requests ([CDK Deploy Failures](../runbooks/cdk-deploy-failures.md#the-api-returns-403-messageforbidden)) |
| `500 "An internal error occurred."` | The router failed | `<appName>-runtime-router` log, `router_unhandled_error` |
| `500 "Runtime <appName>-runtime-simple-rag failed"` | The runtime Lambda stopped with an unhandled error, such as a missing permission | `<appName>-runtime-simple-rag` log, the error at the end of the request |
| `500 "Simple RAG runtime failed"` | Usually a Bedrock permission or model access | `<appName>-runtime-simple-rag` log; [Bedrock Model Access](../runbooks/bedrock-model-access.md) for Marketplace errors |
| A guardrail test gets an ordinary answer | The guardrail didn't block it | The guardrail's filters and denied topics in the Security stack ([Guardrails False Positives](../runbooks/guardrails-false-positives.md) covers the other direction) |
| An agent or pipeline test times out while `RUNNING` | The agent is still running, or the workflow failed before writing a result | The `<appName>-agent-execution` execution in the Step Functions console |
| An agent test ends `ESCALATED` | The judge scored below the confidence threshold; with `judgeGroundingMode: "grounded"` an answer without retrieved chunks always does | The review's `judgeReasoning` in `<appName>-hitl-queue`; the container log shows whether `search_knowledge_base` ran |
| An agent test ends `FAILED`, saying an action may already have been made | The agent called a tool other than document search before it failed, or the run failed without saying which tools it called: the dispatcher or post-processor failed (often a missing permission), or the container or an agent Lambda returned an error | The `<appName>-agent-execution` execution's failed step in the Step Functions console; the `/aws/bedrock-agentcore/runtimes/<appName>_strands_agent-…` log group |
| An agent test ends `FAILED` with `Runtime … failed` or `AgentCore Runtime returned no result` | The runtime stopped with an unhandled error | `<appName>-agent-dispatcher` log (or `<appName>-async-postprocessor`, as `agent_run_crashed`, for an error in the Strands container), then the runtime's or container's log. If the image changed in the last few minutes, see [sessions after an update](../runbooks/agentcore-container-deployment.md#sessions-after-an-update) |
| `escalated: true` on `system-test` | The judge scored below the threshold or failed | `<appName>-llm-judge` log; the review's `judgeReasoning` says which |
| Ingestion `FAILED` | See the record's `errorMessage` | `<appName>-ingestion` log; [Document Ingestion Failures](../runbooks/document-ingestion-failures.md) |
| Knowledge Base document `COMPLETE` but never in `sources` | Its `.metadata.json` is missing or names another `indexName`, so retrieval's filter excludes it | The metadata file beside the document under `documents/system-test-kb/` |
| Knowledge Base ingestion stuck at `WAITING_FOR_SYNC` | Another Knowledge Base sync ran for the Lambda's whole run; SQS retries the document | The data source's sync jobs in the Bedrock console; [Document Ingestion Failures](../runbooks/document-ingestion-failures.md) |
| No pushed result in a WebSocket test | The router didn't accept the connection as the caller's, or the push failed | `<appName>-runtime-router` log: `ws_connection_not_owned` or `ws_push_failed` |
| Review approval returns `500` | A step after claiming the review failed; the review is back to `PENDING` | `<appName>-hitl-review-api` log, `hitl_review_not_applied` |
| The run stops: "The sign-in of … expired and couldn't be renewed" | Neither the refresh token nor a new sign-in worked, for example because the user, its password file or its MFA secret file changed during the run | The message gives both errors. Fix the cause, or delete the user's local files as for `401`, and run again |

By folder:

- **`use_cases/`:** the tests check behaviour, not exact figures, so they work with your own documents in place of the sample ones. For the evaluation tests, see [RAGAS Evaluation Alerts](../runbooks/ragas-evaluation.md): a metric listed as unscored means the judge couldn't score it, and a failed question means the use case didn't answer, so look for warnings in the `model-eval` Lambda's log.
- **`operations/`:** a model Bedrock can't find fails the test, because every call to it fails; a Legacy model doesn't. See [Retirement alerts](../runbooks/bedrock-model-access.md#retirement-alerts).
- **`network/`:** the failure message says what doesn't match the settings and what to do. Security groups left behind by a teardown are covered by [Teardown and Network Clean-up Failures](../runbooks/teardown-failures.md).

---

## Load tests (optional)

`src/tests/load/` sends many requests at once and checks they all finish, with none left showing `RUNNING`; with a low Lambda concurrency quota it also exercises the [retries and back-off](../architecture/data-flows.md#retries-and-back-off) for real. It's **not part of the routine system tests**: it sits outside `src/tests/system/`, so running the system tests never includes it, and it's marked `costly`, so it only runs when you ask:

```bash
eval "$(python src/scripts/accelerator_config.py dev --shell)"
pytest src/tests/load --env ${ENV} -v -rs -m costly
```

Run it occasionally: after changing the retry code or the account's Lambda quota, or before a release. One run sends eight pipelines, about 24 model calls, which uses a good share of the test user's [daily token budget](#the-token-budget). With the account's Lambda concurrency quota at 100 or more, every request must complete; with a new account's low quota, some can fail, but none may be left without a final status.

---

## Not covered yet

- **A document that fails to ingest.** Ingestion retries a failed document for over 30 minutes before its dead-letter queue, outliving a test run and its clean-up, so there's no test that uploads one.
- **Forcing throttling on purpose** with a short concurrency limit on one function, for the back-off: AWS doesn't allow it while the account's Lambda concurrency quota is below the default.

---

## Writing tests

- **Unit tests** follow "Tests" in [CLAUDE.md](../../CLAUDE.md): next to the code, AWS mocked, no credentials.
- **System tests** go in the folder for their area of the platform (`api/`, `runtimes/`, `knowledge/`, `checks/`, `operations/`, `network/`, `use_cases/`), and load tests in `src/tests/load/`, one file per feature (`test_<feature>.py`). Name each test for what it proves, as a sentence: `test_prompt_injection_is_blocked`, `test_says_so_when_documents_dont_cover_the_question`, and start each file with a docstring saying what it checks. A new area that fits none of the folders gets its own.
- Use the fixtures in `conftest.py` (`deployment`, `api`, `test_use_cases`, `test_documents`, `upload_and_ingest`) rather than calling AWS or the API directly, and `api.ask()` for questions: it starts a fresh conversation and waits for async answers.
- Mark a test with the feature it needs, so it skips where that feature isn't deployed.

### What a change needs

- **A change in what a deployment does** adds or updates a system test in the same PR, and its **Validation** section says which system tests ran on dev and their result.
- **A bug found on a deployment** gets a test that would have caught it, so it can't come back unnoticed.
- **A path that has never been deployed** (issues labelled `untested-path`) is checked before its first deploy: read each AWS call it makes against the service's documentation, for the operations, headers and permissions that service needs. Unit tests mock AWS, so they can't find a call the service refuses; for OpenSearch Serverless this found six such bugs before the collection, which bills by the hour, was created.
- **A test that checks stored data works on every vector store it can run on.** Read through the platform (the API, or a Lambda such as `knowledge-index`) rather than the store's own API: an OpenSearch Serverless collection can't be reached from outside the VPC, so a test that calls the store directly skips there.
- **The system tests stay quick enough to run after every deploy,** a few minutes in all. A check that sends many requests is marked `costly`, and one that changes the live deployment `disruptive`, so they only run when asked.
