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
| Lambdas | `src/services/<lambda>/tests/` | `cd src/services && pytest .` |
| Shared utilities | `src/services/shared/tests/` | as above |
| CDK stacks and constructs | `src/infra/tests/` | `cd src/infra && npm test` |
| Developer scripts | `src/scripts/tests/` | `pytest src/scripts/tests` |
| Example frontends | `src/frontend/<app>/src/tests/` | `npm run test:hitl-review`, `npm run test:use-case-chat` |

Run the Python tests with the repository's virtual environment active (`source .venv/bin/activate`, once per shell), after installing the test dependencies once with `pip install -r requirements-dev.txt`. Run the frontend tests from the repository root, after `npm ci` there. To run one Lambda's tests, name its folder: `cd src/services && pytest runtime-router/tests/`.

### Debugging in VS Code

`.vscode/launch.json` has three debug configurations (Ctrl+Shift+D):

| Configuration | What it does |
|---|---|
| **Debug pytest (all tests)** | Runs the full unit test suite with the debugger attached |
| **Debug pytest (current file)** | Debugs whichever test file is open |
| **Debug Lambda (direct)** | Invokes a handler directly: edit `SERVICE` and `EVENT` in `src/scripts/debug_lambda.py`, then press F5. It calls real AWS services, so it needs AWS credentials |

---

## System tests

System tests check a deployed environment as a whole: real sign-in, Bedrock, IAM, networking and quotas, with nothing mocked. They live in `src/tests/system/`, in one folder per purpose, and share their setup with the [load tests](#load-tests-optional):

```
src/tests/
  conftest.py      shared setup: finds the deployment, signs in, checks the token budget, registers
                   the test use cases, uploads the test documents, cleans up afterwards
  pytest.ini       markers and settings
  data/            the test use cases and documents, including a scanned PDF
  system/
    smoke/         the essentials, after every deploy
    network/       the deployment's network matches its settings
    use_cases/     the example use cases, when the UseCases stack is deployed
  load/            many requests at once; optional
```

### The groups

| Group | What it checks | When to run it | Time and cost | Changes the deployment? |
|---|---|---|---|---|
| `smoke/` | Sign-in and its refusals (no token, a tampered token, an unknown use case); simple-rag answering from its documents, listing sources and saying when they don't cover a question; the Strands agent on AgentCore, and an agent whose Lambda is missing ending `FAILED`; a pipeline; ingestion of a text file and a scanned PDF; guardrails blocking a prompt attack and a denied topic; human review (escalate, approve, the correction reaching the feedback loop, reject); the WebSocket API; the daily model lifecycle check finding every model in use and publishing the metric its alarm watches | After every deploy | About a minute | Yes, for the run: it registers test use cases and uploads documents, then deletes them ([clean-up](#test-data-and-clean-up)) |
| `network/` | Where the Lambdas run, which VPC endpoints exist and the AgentCore Runtime's network, against `serviceNetwork` and `agentcoreInVpc`; the API type, WebSocket API and WAF against `networkMode`; security groups left behind by a teardown, skipped while AgentCore still holds them | After changing `serviceNetwork`, `agentcoreInVpc` or `networkMode`, and after a teardown | Seconds; free | No, it only reads |
| `use_cases/` | The example use cases are registered and each answers through its runtime; the pipeline chains, including a repeated question in one conversation; the nightly evaluation scores every metric and publishes the scores its alarms watch | After deploying the UseCases stack | About two minutes; the evaluation makes about 50 model calls, a few cents, outside the test user's budget | Its requests leave records against the example use cases, and it uploads sample documents and a golden dataset where there are none ([below](#test-data-and-clean-up)) |

### Running them

From the repository root, in the virtual environment, with AWS credentials for the deployment's account:

```bash
pytest src/tests/system --env dev -v -rs
pytest src/tests/system/smoke --env dev -v -rs
pytest src/tests/system/network --env dev -v -rs
```

`-v` lists each test and its result. `-rs` adds a short block at the end listing every skipped test and why, such as `this deployment has no WebSocket API`; the last line counts them (`16 passed, 2 skipped`).

`--env` picks `src/infra/config/env.<env>.json`; everything else (API address, user pool, bucket, stack names) comes from the deployment's stack outputs.

### Before they run

- **They refuse** to run while any stack is deploying, or against `prod` unless you add `--allow-prod`.
- **Tests that call the API sign in as the test user**, `smoke-test@example.com`, the same user as the [smoke test guide](smoke-test.md). It's created on first use, and its password and MFA secret are kept in `~/.accelerator` so later runs sign in without setting up MFA again.
- **They check the test user's token budget.** See below.

### The token budget

Every question the tests ask counts against the test user's daily token budget, `perUserDailyTokenBudget` (100,000 by default), like any other user's. "Daily" is a UTC day: the counter starts again at midnight UTC. A few test runs, or one [load test](#load-tests-optional), can use it up.

- **Before a run,** the tests read what the test user has left. With fewer than 20,000 tokens left, they stop at once, saying so, instead of failing test by test.
- **After a run,** the last line says what it used, for example `Token budget: this run used 18,400 tokens; 61,600 of 100,000 left today (UTC)`.
- **The limit they read** is the one the deployment applies: AppConfig's deployed value, or `env.<env>.json` if AppConfig can't be read.

For a dev or test deployment, raise the budget so a day of testing fits: set `perUserDailyTokenBudget` in AppConfig for an immediate change, and in `env.<env>.json` so the next deploy keeps it ([Cost Budget Exhaustion](../runbooks/cost-budget-exhaustion.md)). Keep production's at the value you chose for real users.

### Test data and clean-up

Tests that ask questions register their own use cases, `system-test`, `system-test-hitl`, `system-test-agent`, `system-test-pipeline` and `system-test-broken-agent` (defined in `data/use-cases.json`), and upload the documents in `data/documents/` to `documents/system-test/` in the knowledge bucket. If the use cases already exist, they're updated to those definitions. Each question starts a fresh conversation, so runs don't affect each other, and the use cases have the semantic cache off, so every run exercises the runtimes. The smoke and load tests use them; the network tests create nothing. The `use_cases/` tests ask the example use cases instead, so their audit records and conversation turns stay with those use cases, as any user's would, and expire on the usual schedule. If `documents/hr-assistant/` or `documents/research-assistant/` is empty, they first upload the sample HR policy to it, as [getting started](../examples/getting-started.md) does; if there's no golden dataset, they upload the sample one from `src/eval/`. Both are kept, like files you upload yourself, and the tests never replace files already there. The evaluation test also adds a day's scores to the evaluation metrics, as the nightly run does.

**After the last test, the run cleans up automatically, even when tests fail.** It runs the [smoke test clean-up script](smoke-test.md#full-clean-up) for the test use cases:

| Left by a run | After the run |
|---|---|
| The test use cases' registry records | Deleted |
| Their documents in `documents/system-test/` and the `system-test` S3 Vectors index | Deleted |
| Ingestion status records for those documents | Deleted |
| Audit records, conversation turns and cached answers from their requests | Deleted |
| Human reviews their requests opened, and correction files | Deleted; pending reviews' workflows are stopped first |
| Async results from agent and pipeline requests | Expire after 24 hours |
| AgentCore Memory events | Expire after 90 days: AgentCore Memory has no per-session delete |
| Lambda logs, X-Ray traces and Step Functions history | Kept for their retention periods |
| The test user and its files in `~/.accelerator` | Kept, so the next run doesn't set up MFA again |

**To keep what a run created,** for example to look into a failure, add `--keep`:

```bash
pytest src/tests/system/smoke --env dev -v --keep
```

**To clean up by hand,** after `--keep` or when a run didn't finish (stopped with Ctrl-C, or the machine slept), run the clean-up script for the test use cases. The first command lists what's left; the second deletes it:

```bash
python src/scripts/clean_up_smoke_test.py dev --use-case system-test --use-case system-test-hitl --use-case system-test-agent --use-case system-test-pipeline --use-case system-test-broken-agent
python src/scripts/clean_up_smoke_test.py dev --use-case system-test --use-case system-test-hitl --use-case system-test-agent --use-case system-test-pipeline --use-case system-test-broken-agent --delete
```

**To remove the test user as well,** delete it from the user pool and remove its local files. It's shared with the smoke test guide, so the next run of either creates it again and sets up MFA:

```bash
REGION=$(node -p "require('./src/infra/config/env.dev.json').region")
APP=$(node -p "require('./src/infra/config/env.dev.json').appName || 'genai-accelerator'")
STACK=$(node -p "'${APP}'.split('-').map(p => p[0].toUpperCase() + p.slice(1)).join('')")
POOL=$(aws cloudformation describe-stacks --region ${REGION} --stack-name ${STACK}Security-dev --query "Stacks[0].Outputs[?OutputKey=='UserPoolId'].OutputValue" --output text)
aws cognito-idp admin-delete-user --region ${REGION} --user-pool-id ${POOL} --username smoke-test@example.com
rm -f ~/.accelerator/smoke-test-password ~/.accelerator/smoke-test-totp ~/.accelerator/id-token
```

### Markers

Tests for a feature a deployment doesn't have skip themselves, saying why (shown with `-rs`), and tests that cost more or change the deployment only run when you ask:

| Marker | Meaning |
|---|---|
| `agentcore` | Needs the Strands container on AgentCore Runtime |
| `websocket` | Needs the WebSocket API; skipped with `networkMode` other than `regional-waf`, or `authMode: "api-key"` |
| `example_use_cases` | Needs the UseCases stack. Uploads the sample documents to its empty document folders |
| `costly` | Sends many requests; runs only with `-m costly` |
| `disruptive` | Changes the live deployment for a moment; runs only with `-m disruptive` |

### When one fails

Each test is named for what it proves, so the failure line says what broke.

- **`smoke/`:** each file's docstring names the [smoke test guide](smoke-test.md) step it automates. That step explains what's being checked and what to look at; [Debugging a request](../../.claude/skills/debug-request/SKILL.md) and the [runbooks](../runbooks/README.md) go further. Add `--keep` and rerun to look at what the failing run created.
- **`use_cases/`:** the tests check behaviour, not exact figures, so they work with your own documents in place of the sample ones. For the evaluation tests, see [RAGAS Evaluation Alerts](../runbooks/ragas-evaluation.md): a metric scored 0 means its scoring failed, so look for errors in the `model-eval` Lambda's log.
- **`network/`:** the failure message says what doesn't match the settings and what to do. Security groups left behind by a teardown are covered by [Teardown and Network Clean-up Failures](../runbooks/teardown-failures.md).

---

## Load tests (optional)

`src/tests/load/` sends many requests at once and checks they all finish, with none left showing `RUNNING`; with a low Lambda concurrency quota it also exercises the [retries and back-off](../architecture/data-flows.md#retries-and-back-off) for real. It's **not part of the routine system tests**: it sits outside `src/tests/system/`, so running the system tests never includes it, and it's marked `costly`, so it only runs when you ask:

```bash
pytest src/tests/load --env dev -v -rs -m costly
```

Run it occasionally: after changing the retry code or the account's Lambda quota, or before a release. One run sends eight pipelines, about 24 model calls, which uses a good share of the test user's [daily token budget](#the-token-budget). With the account's Lambda concurrency quota at 100 or more, every request must complete; with a new account's low quota, some can fail, but none may be left without a final status.

---

## Not covered yet

- **A document that fails to ingest.** Ingestion retries a failed document for over 30 minutes before its dead-letter queue, outliving a test run and its clean-up, so there's no test that uploads one.
- **Exhausted budgets** returning `429`, and **one user's requests and sessions refused to another**: they need a way to set a small budget on a test use case, and checks the router doesn't make yet.
- **Forcing throttling on purpose** with a short concurrency limit on one function, for the back-off: AWS doesn't allow it while the account's Lambda concurrency quota is below the default.

---

## Writing tests

- **Unit tests** follow "Tests" in [CLAUDE.md](../../CLAUDE.md): next to the code, AWS mocked, no credentials.
- **System tests** go in the folder for their purpose (`smoke/`, `network/`, `use_cases/`), and load tests in `src/tests/load/`, one file per area (`test_<area>.py`). Name each test for what it proves, as a sentence: `test_prompt_injection_is_blocked`, `test_says_so_when_documents_dont_cover_the_question`. A smoke test's module docstring names the smoke test guide step it automates.
- Use the fixtures in `conftest.py` (`deployment`, `api`, `test_use_cases`, `test_documents`) rather than calling AWS or the API directly, and `api.ask()` for questions: it starts a fresh conversation and waits for async answers.
- Mark a test with the feature it needs, so it skips where that feature isn't deployed.

### What a change needs

- **A change in what a deployment does** adds or updates a system test in the same PR, and its **Validation** section says which system tests ran on dev and their result.
- **A bug found on a deployment** gets a test that would have caught it, so it can't come back unnoticed.
- **Smoke stays under about five minutes.** A slower or narrower check goes in its own folder.
