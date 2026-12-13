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
    operations/    the daily model lifecycle check and its alarm, model failover and allowed models
    network/       the deployment's network matches its settings
    use_cases/     the example use cases, when the UseCases stack is deployed
  load/            many requests at once; optional
```

### The folders

Run them all after every deploy; together they take 40 minutes to an hour or more, depending on the deployment. Run one folder when you've changed only that area.

| Folder | What it checks | Time and cost | Changes the deployment? |
|---|---|---|---|
| `api/` | Sign-in, sessions, async answers, input checks, the WAF and roles | Seconds | Yes, for the run ([below](#test-data-and-clean-up)) |
| `checks/` | Pre-validation, guardrails, the judge, human review and a use case's token budget | About a minute | Yes, for the run |
| `knowledge/` | Ingestion of every document type, documents and golden datasets, Knowledge Bases and index moves | About a minute, plus up to five for the index move; up to five more with a Knowledge Base, while it syncs | Yes, for the run |
| `network/` | The network matches `serviceNetwork`, `agentcoreInVpc` and `networkMode` | Seconds; free | No, it only reads |
| `operations/` | The model lifecycle check, model failover, allowed models, AppConfig switches, alarm emails, the failure alarms, and how long logs and old file versions are kept | A few minutes; the failover test asks two questions, the incident-switches test waits up to 90 seconds for the circuit breaker to re-read AppConfig, the alarm email test up to 90 seconds for its result, the failure alarms up to 5 minutes, and the dead-letter queue alarms up to 20, since SQS can take 15 minutes to publish an empty queue's metrics again. The disruptive test takes about two minutes and asks a few questions | Yes, briefly: see below |
| `runtimes/` | Every runtime answering, agents' tools, caller identity and prompt routers | About a minute | Yes, for the run |
| `use_cases/` | The example use cases, the airline example, deleting a use case, and the nightly evaluation | About three minutes; the evaluation runs twice (once in the background), each about 40 model and embedding calls, a few cents, outside the test user's budget | Yes, briefly: see below |

The tests in `api/`, `runtimes/`, `knowledge/` and `checks/` ask questions, which count against the test user's [token budget](#the-token-budget), and cost a few cents in model calls.

### What each folder checks

#### `api/`

- Sign-in and its refusals (no token, a tampered token, an unknown use case), and a renewed token being accepted
- The WebSocket API refusing a connection without a sign-in, logging a refused one without its token, accepting a token from another app client on the user pool (the ExampleFrontends stack's), and pushing a result to the caller's own connection
- An answer sent for human review never being streamed, with only the review message sent over the WebSocket, and an answer being streamed when human review is off
- Each conversation being its own session, which only its owner can list, read, continue or erase, and which can't move to another use case
- Erasing a session deleting its conversation turns and AgentCore Memory events
- Only the caller who asked being able to read an async answer
- A question that names no use case refused with `400`, and one naming `default` with `404`, as it isn't a registered use case
- Bad input refused with `400` and a reason (a body that isn't a JSON object, a question that isn't text or is missing, a misspelt registry field, registry values of the wrong type, out of range or above their maximum, a system prompt over its limit)
- Two identical requests with the same idempotency key sent together being processed once, sync and async, a later retry getting the first response, and the key refused for a different question
- Questions and system prompts over 8 KB getting through the WAF
- The registry refusing to share an index with a use case that other groups may ask
- Administrator and reviewer roles: only administrators changing use cases or seeing their full settings, and only reviewers seeing reviews

#### `runtimes/`

- Simple-rag answering from its documents, listing sources and saying when they don't cover a question
- Simple-rag keeping an email in an earlier message hidden from the model, blocking an attack in one and allowing a harmless follow-up (sent straight to its Lambda, with the deployment's guardrail). The email test asks for the whole message back: asked for the email, a model can say it's hidden when it isn't
- The Strands agent on AgentCore, including a follow-up question answered from the conversation, and an agent whose Lambda is missing ending `FAILED`
- A pipeline running every step, including one whose agent step runs in the Strands container, and the registry refusing a pipeline with an unregistered step
- With the ExampleTools stack's Gateway as `agentcoreGatewayId`, an agent answering with a tool from it, an agent answering with the `flight-status` tool the UseCases stack adds to it, and an agent whose `allowedTools` doesn't name it unable to use it, both in the Strands container and as managed agents on AgentCore Harness
- With the ExampleTools stack's mock MCP server in `mcpServers`, an agent answering with a tool from it, an agent whose `allowedTools` doesn't name it unable to use it, and the server refusing a caller without its API key
- With the example Gateway's `expenses-rates` target, the same server's tool used through the Gateway by an agent in the Strands container and by a managed agent
- A memory extracted from a conversation being filed under its user, use case and session, not being found for another use case, and being erased with the session, and memories having a 90-day expiry. AgentCore extracts memories in the background, so this can take up to 10 minutes
- The registry refusing MCP servers for a managed agent
- The Strands container's and managed-agent harness's logs not holding a question or its answer, and being kept for `logRetentionDays`. Each request's other log lines must arrive first, so a slow log can't pass the test
- The registry refusing an agent without `allowedTools` or with a tool source the deployment doesn't have
- An agent's answer that used a Gateway tool not being cached, and one from document search alone still being cached
- With the example Gateway's `staff-records` target, a tool for the signed-in user giving the test user their own staff number, through an agent in the Strands container and a managed agent, even when the question claims to be someone else, and, called on the Gateway directly, refusing a caller assertion that's missing or signed with another key (these direct calls use your own credentials, which need `bedrock-agentcore:InvokeGateway`). Unit tests cover changed and expired ones
- The caller assertion key refusing to sign for your own credentials, even an administrator's
- With `promptRouters` defined, each router existing and published by name, the example `hr-quick-answers` answered by one of its router's models, the registry keeping routers to a `simple-rag` use case's model, and a use case whose router was removed still answering, flagged in the registry listing and reported by the daily model check

#### `knowledge/`

- Ingestion of a text file, scanned PDFs of one and two pages (read with Textract), a digital PDF with one scanned page, a one-sentence PDF, an HTML page and a CSV file. Each run changes the PDFs slightly, so Textract starts new jobs instead of reusing an earlier run's
- A file uploaded outside any use case's folder recorded as `SKIPPED` and not indexed
- Each chunk recording the deployment's embedding model (S3 Vectors only)
- Administrators uploading, listing and deleting a document through the documents API, with its refusals and the bucket accepting a browser's upload
- Uploading, reading and deleting a golden dataset through the API, a file with problems refused line by line, an agent use case refused one, and, with the UseCases stack, an evaluation of `hr-assistant` started and its result shown (with the sample golden dataset uploaded first if it has none)
- A deleted document no longer retrieved
- With `rerankModelId` set, a search's passages reranked by the rerank model in `rerankRegion`, the best kept in order and the call's time printed (with `-s`), a search with `enableReranking: false` not reranked, a search naming a rerank model the deployment doesn't allow reranked with the deployment's instead, and the registry refusing a rerank model the deployment doesn't allow
- On OpenSearch Serverless, a search for an exact policy number finding the one passage of ten look-alike notices that holds it, a search with `enableKeywordSearch: false` searching by meaning only (whether it still found the passage is printed with `-s`), and the notices deleted afterwards
- The registry refusing a backend the deployment doesn't have
- Where the deployment has a Bedrock Knowledge Base, a use case on it answering only from its own documents, other use cases not seeing them, and a deleted document leaving it
- With S3 Vectors, two use cases sharing an index named on each other, a use case's documents moving when its index changes (the old index kept while another use case uses it, then deleted), and the daily orphaned index check reporting neither (`system-test-move` and `system-test-move-reader`, registered by the test and moved between `system-test-move-a` and `system-test-move-b` each run)

#### `checks/`

- Guardrails blocking a prompt attack and a denied topic
- Pre-validation refusing a card number, and a card or passport number late in a long question, before anything is stored
- The judge scoring answers when it's on, its tokens counting towards the use case's budget and kept apart in the audit record, and an answer with it off marked as not judged and not escalated
- Human review: escalate, the asker refused a decision on their own question, another reviewer approving, a general question with personal details refused, the review's workflow saving the correction for the feedback loop with only its general question, and its saved copy deleted when it's removed, an answer approved without a general question not being added, and reject, with a correction saved for the rejected review never added, with the asker's conversation showing the answer as waiting and then the decision
- A repeated question answered from the semantic cache, but not for another use case, and the cache's index being ready and holding no questions or answers
- A use case's own daily token budget, set through the registry, refusing questions once used up

#### `operations/`

- The deployed capacity settings (the ingestion limit and the router's reserved concurrency), the personal data check setting and the Strands Runtime's idle timeout matching the config and the stack
- The daily model lifecycle check finding every model in use, without emailing, and publishing the metric its alarm watches
- A use case's own model that keeps failing being switched to its fallback once its circuit opens (with `allowedModelIds` set it uses an allowed model the deployment doesn't use itself, and skips if there's none)
- With `allowedModelIds` set: the registry refusing a model that isn't allowed and offering only the allowed ones, and a use case whose model was taken off the list answering with the deployment's model
- With `-m disruptive`: turning human review off for the deployment in AppConfig delivering a low-scored answer instead of escalating it
- A model override set in the `incident-switches` AppConfig profile reaching the circuit breaker
- Every log group the deployment writes to keeping its logs for `logRetentionDays`, and both buckets deleting old file versions after 90 days
- A CloudWatch alarm, set to `ALARM` by hand, publishing to the alert topic. It skips if that alarm is already in `ALARM`. It can't check that the email arrived, so check the alert address's inbox
- Each alarm on a platform failure metric, and each dead-letter queue alarm, going into `ALARM` once its series gets a datapoint or its queue a message, and the API and review workflow alarms naming the deployed API and state machine. An alarm already in `ALARM` is left out

**What it changes:**

| Test | What it changes |
|---|---|
| Alarm email | Sets `<appName>-knowledge-index-errors` to `ALARM`, which **sends one email to the alert address on each run**, saying it's a test, then sets it back to `OK` |
| Allowed models | Writes a model that isn't allowed straight into the use case's registry record for one question, then puts it back. This sets off `<appName>-use-case-model-not-allowed`, which **emails**, and goes back to `OK` by itself a few hours later |
| Disruptive (`-m disruptive`) | Turns human review off for every use case for about a minute, then puts the flags back |
| Failure alarms | Sends no email. Turns each alarm's actions off, puts one datapoint on its metric, or one marked message in its dead-letter queue (deleted afterwards), and turns the actions on again once it's in `ALARM`. The alarm then stays in `ALARM` until the datapoint or message ages out: a few minutes, or up to a few hours for `<appName>-cache-entries-skipped`. Meanwhile a real failure of the same kind doesn't email |
| Incident switches | Overrides a model ID nothing calls, then puts the profile back |
| Model failover | Gives `system-test-no-judge` a model of its own for a minute (one Bedrock doesn't have, or a spare from `allowedModelIds`), and records failures against that model ID. Its circuit is open for every use case on it for up to 15 minutes unless the test's clean-up runs. The model is put back |
| Model lifecycle | Makes no model calls; adds a datapoint to the `ModelsRetiring` metric |

#### `network/`

- Where the Lambdas run, which VPC endpoints exist and the networks of the AgentCore Runtime and the managed-agent harness, against `serviceNetwork` and `agentcoreInVpc`
- The API type, WebSocket API and WAF against `networkMode`, and the WAF's rule groups against `enableWafThreatRules`
- Security groups left behind by a teardown, skipped while AgentCore still holds them
- With `serviceNetwork: "vpc"`, a pipeline asked again after seven minutes still completing, while questions to the Strands agent on AgentCore keep the agent dispatcher warm: a connection to Lambda dropped while idle once failed it. It takes about eight minutes

Run it on its own after changing `serviceNetwork`, `agentcoreInVpc`, `networkMode` or `enableWafThreatRules`, and after a teardown.

#### `use_cases/`

- The example use cases being registered, the UseCases stack having uploaded each one's sample document, and each answering through its runtime
- The airline assistants, as a Strands agent and a managed agent. The tests delete the bookings and travellers they make:
  - answering from the policy and flight status
  - showing the test user their own bookings
  - giving nothing of another customer's even when the question claims to be them
  - refusing a seat change on someone else's booking, and keeping one on the user's own (kept in the example's bookings table for 30 days, like any user's)
  - booking a flight and cancelling it only once the user confirms
  - booking for a traveller on the account, with the total price and no privacy mask in place of a name
  - refusing a question with a passport number before anything is stored
  - the airline guardrail blocking passport and National Insurance numbers in questions but not booking references
  - the guardrail allowing a reply to a booking summary it would block as user input, and blocking an attack in the newest message or an earlier one (sent straight to agent-dispatcher, with no booking tools)
  - setting the user's own name
  - adding a traveller by name and deleting the user's details once they confirm
- A deregistered use case deleted for good, with its documents, golden dataset, index and conversation gone and the record of its deletion kept
- The pipeline chains, including a repeated question in one conversation
- The nightly evaluation asking `hr-assistant` its golden questions, scoring every metric and publishing the scores its alarms watch, and the nightly run starting it

The whole folder is skipped without the UseCases stack.

**What it changes:** its requests leave records against the example use cases, and it uploads sample documents and a golden dataset where there are none ([below](#test-data-and-clean-up)).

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
| An agent test ends `FAILED` with `Agent execution failed` | The dispatcher or post-processor failed, often a missing permission, or the container returned an error | The `<appName>-agent-execution` execution's failed step in the Step Functions console; the `/aws/bedrock-agentcore/runtimes/<appName>_strands_agent-…` log group |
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
