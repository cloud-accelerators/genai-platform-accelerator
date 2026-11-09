# Testing

How the Accelerator is tested: what each kind of test checks, where it lives, how to run it, and what a change needs to come with.

---

## Kinds of test

| Kind | What it checks | Where | Needs AWS? | Run by |
|---|---|---|---|---|
| **Unit** | One Lambda, stack, construct, script or UI component on its own, with AWS mocked | Next to the code it tests (below) | No | The [verification gate](../../CONTRIBUTING.md#verification-gate), before every push |
| **System** | The whole deployed platform, with nothing mocked: real sign-in, Bedrock, IAM, networking and quotas | `src/tests/system/` | Yes, and a deployment | You, after a deploy |

Unit tests are fast and catch logic errors. System tests catch what only a real deployment shows: permissions, networking, quotas, model behaviour and how the services fit together. Integration tests, running several services together against mocked or local AWS, aren't used: the services this platform depends on most (Bedrock, AgentCore, S3 Vectors) can't be emulated well, and most problems found so far only showed in a real deployment. `src/tests/integration/` is kept free for them if that changes, and `src/tests/ui/` for browser tests of the example frontends.

### Where unit tests live

| Code | Tests | Run |
|---|---|---|
| Lambdas | `src/services/<lambda>/tests/` | `cd src/services && pytest .` |
| Shared utilities | `src/services/shared/tests/` | as above |
| CDK stacks and constructs | `src/infra/test/` | `cd src/infra && npm test` |
| Developer scripts | `src/scripts/tests/` | `pytest src/scripts/tests` |
| Example frontends | `src/frontend/<app>/src/test/` | `npm run test:hitl-review`, `npm run test:use-case-chat` |

---

## System tests

```
src/tests/system/
  conftest.py      finds the deployment, signs in the test user, registers the test use cases,
                   uploads the test documents
  pytest.ini       markers and settings
  data/            the test use cases and documents, including a scanned PDF
  smoke/           after every deploy: sign-in, each runtime, ingestion, guardrails, WebSocket
  network/         the deployment matches serviceNetwork and agentcoreInVpc
```

### Running them

From the repository root, in the virtual environment, with AWS credentials for the deployment's account:

```bash
pytest src/tests/system/smoke --env dev -v
pytest src/tests/system/network --env dev -v
pytest src/tests/system --env dev -v
```

`--env` picks `src/infra/config/env.<env>.json`; everything else (API address, user pool, bucket, stack names) comes from the deployment's stack outputs. The smoke tests take about a minute and cost a few cents in Bedrock calls; the network tests only read, and take seconds.

The tests won't run while any stack is deploying, or against `prod` unless you add `--allow-prod`. They sign in as the smoke test user, `smoke-test@example.com`, creating it on first use, and keep its password and MFA secret in `~/.accelerator`, as the [smoke test guide](smoke-test.md) does.

### What they leave behind

Nothing, unless you ask. The smoke tests register their own use cases, `system-test`, `system-test-agent` and `system-test-pipeline` (from `data/use-cases.json`), and upload their documents to `documents/system-test/` in the knowledge bucket. Each question starts a fresh conversation, so runs don't affect each other. When the tests finish, everything those use cases left behind is deleted: their registry records, documents and vector index, and the audit records, ingestion records, conversation turns, cached answers and reviews their requests created. The test user stays, so the next run doesn't set up MFA again.

To look at what a failed run left, add `--keep`. Clean up afterwards with the [smoke test clean-up script](smoke-test.md#clean-up), naming the test use cases:

```bash
python src/scripts/clean_up_smoke_test.py dev --use-case system-test --use-case system-test-agent --use-case system-test-pipeline --delete
```

AgentCore Memory events, logs and traces aren't deleted; they expire on their own.

### Markers

Tests for a feature a deployment doesn't have skip themselves, and tests that cost more or change the deployment only run when you ask:

| Marker | Meaning |
|---|---|
| `agentcore` | Needs the Strands container on AgentCore Runtime |
| `websocket` | Needs the WebSocket API; skipped with `networkMode` other than `regional-waf`, or `authMode: "api-key"` |
| `costly` | Sends many requests; runs only with `-m costly` |
| `disruptive` | Changes the live deployment for a moment; runs only with `-m disruptive` |

### When one fails

Each test is named for what it proves, and smoke tests name the [smoke test guide](smoke-test.md) step they automate. That step explains what's being checked and what to look at when it fails; [Debugging a request](../../.claude/skills/debug-request/SKILL.md) and the [runbooks](../runbooks/README.md) go further.

---

## Writing tests

- **Unit tests** follow "Tests" in [CLAUDE.md](../../CLAUDE.md): next to the code, AWS mocked, no credentials.
- **System tests** go in the folder for their purpose (`smoke/`, `network/`), one file per area (`test_<area>.py`). Name each test for what it proves, as a sentence: `test_prompt_injection_is_blocked`, `test_says_so_when_documents_dont_cover_the_question`. A smoke test's module docstring names the smoke test guide step it automates.
- Use the fixtures in `conftest.py` (`deployment`, `api`, `test_use_cases`, `test_documents`) rather than calling AWS or the API directly, and `api.ask()` for questions: it starts a fresh conversation and waits for async answers.
- Mark a test with the feature it needs, so it skips where that feature isn't deployed.

### What a change needs

- **A change in what a deployment does** adds or updates a system test in the same PR, and its **Validation** section says which system tests ran on dev and their result.
- **A bug found on a deployment** gets a test that would have caught it, so it can't come back unnoticed.
- **Smoke stays under about five minutes.** A slower or narrower check goes in its own folder.
