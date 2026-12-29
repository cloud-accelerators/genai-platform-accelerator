---
name: test-plan
description: Work out which tests a change needs — unit, CDK, script and frontend tests, then the system test folders or files and any load test — with the commands to run them and a rough cost for the system tests. Use before pushing a change, or before testing one on a deployment.
---

Read a change and say which tests it needs, cheapest first: the free local checks, then the system tests on a deployment, with their commands and a rough cost. Follow [the testing guide](../../../docs/guides/testing.md) (`docs/guides/testing.md`), which says what each folder checks, what it costs and what it changes; this skill doesn't repeat it, so read the parts you need.

## What to read

1. **The change.** By default the current branch against `main`, committed or not: `git diff --name-only $(git merge-base origin/main HEAD)` and `git status --short`. If the user names a PR, a commit or files, use those instead (`git show --stat <commit>`). Read the diff itself, not only the file names: a change to one function in `utils.py` needs far fewer tests than one to `invoke_model`
2. **What each changed file affects.** For a Lambda, which requests reach it ("How a request flows" in `CLAUDE.md`); for a stack, the resources and settings it changes; for `src/services/shared/src/utils.py`, which Lambdas call the changed functions (`grep -rn "<function>" src/services --include=*.py`)
3. **Which system tests cover that.** Search the tests, not only the map below: `grep -rln "<lambda name, setting, endpoint or function>" src/tests/system`, and each file's docstring. The guide's "What each folder checks" lists what every folder proves

## The plan

Give it in this order, one block per step, with the commands ready to paste. Say why each test is in it, in a few words, and name the tests you left out on purpose when someone might expect them.

### 1. Free local checks

Only what the change touches, so the user gets an answer in seconds; the pre-push hook still runs the whole [verification gate](../../../CONTRIBUTING.md#verification-gate) on push.

| Changed | Run |
|---|---|
| A Lambda, `src/services/<lambda>/` | `cd src/services && pytest <lambda>/tests/` |
| `src/services/shared/src/utils.py` | `cd src/services && pytest .`: every Lambda imports it |
| Python anywhere | `ruff check src/` and `python src/scripts/type_check.py` |
| `src/infra/` (stacks, constructs, config) | `cd src/infra && npx tsc --noEmit && npm run lint && npm test && npm run synth:ci`. A single test file runs with `npx jest tests/<stack>.test.ts` |
| A frontend, `src/frontend/<app>/` | `npm run test:<app>` from the repository root, and `(cd src/frontend/<app> && npm run build)` |
| A script, `src/scripts/` | `pytest src/scripts/tests` |
| A requirements file or `package.json` | The security checks in the gate (`pip-audit`, `npm run security:audit`) |
| `docs/requirements.md` or an ADR | `python src/scripts/requirements.py --check` |
| Only `docs/` or `*.md` | Nothing else: the hook skips the gate. Check links and that the docs match the code they describe |

Python commands run in the repository's virtual environment (`source .venv/bin/activate`). A change with no unit test for what it changes needs one ("Tests" in `CLAUDE.md`; `/write-test` for a Lambda).

### 2. Does it need a deployment?

System tests are needed when the change alters what a deployment does: a Lambda's code, a stack, the Strands container, a config setting, IAM, the network, or a system test itself. They aren't needed for documentation, unit tests alone, developer scripts (below), the example frontends (try those by hand), or CI and gate settings. "What a change needs" in the testing guide says when a PR must add or update a system test.

If it does, the change must be deployed first: say which stacks (`/deploy` covers how), then the tests.

**Scripts that act on a deployment** (`teardown_environment.py`, `clean_up_network.py`, `clean_up_system_test.py`, `accelerator_config.py`, `frontend_config.py`, `get_test_token.py`) have no system tests and need no deploy. Check one by running it against dev: the delete scripts without `--delete`, which is a dry run listing what they'd remove. A real delete is the user's to run, so say what to look for after the next one they do.

### 3. System tests

Pick the narrowest set that covers the change: a file or a few files, a folder, or every folder. Start from this map and confirm it by searching the tests:

| Changed | System tests |
|---|---|
| `runtime-router`, `circuit-breaker`, budgets in `utils.py` | `api/`, `runtimes/test_simple_rag.py`, `checks/test_use_case_budget.py`; failover and AppConfig: `operations/test_model_failover.py`, `operations/test_master_switches.py` |
| `runtimes/simple-rag`, `inbound-rag`, `semantic-cache` | `runtimes/test_simple_rag.py`, `checks/test_semantic_cache.py`; the content check: `checks/test_content_check.py` |
| The Strands container (`runtimes/strands`), `agent-dispatcher`, `async-postprocessor` | `runtimes/` except `test_simple_rag.py` and `test_prompt_routing.py` (agents, pipelines, Gateway, MCP server, memory, caller identity, managed agents) |
| `managed_agent.py` in `agent-dispatcher` | `runtimes/test_managed_agent.py`, which holds its Gateway and caller identity tests too, and `use_cases/test_airline.py` |
| `pipeline-executor` | `runtimes/test_pipeline.py`, and the pipeline chains in `use_cases/test_examples.py` |
| `llm-judge`, `quality-exception`, `hitl-*`, `feedback-loop` | `checks/test_judge.py`, `checks/test_human_review.py` |
| `pre-validation`, the guardrail (Security stack) | `checks/test_pre_validation.py`, `checks/test_guardrails.py` |
| `scrub_pii` or `write_audit_record` in `utils.py`, `enablePiiScrubbing` | `checks/test_pii_scrubbing.py`, on a deployment with `enablePiiScrubbing: true` |
| `ingestion`, `knowledge-index`, `documents`, the vector store | `knowledge/` |
| `use-case-registry` | `api/test_validation.py`, `api/test_roles.py`, plus the tests for the field that changed |
| `sessions`, `ws-handler`, `query-status` | `api/test_sessions.py`, `api/test_session_erasure.py`, `api/test_websocket.py`, `api/test_async_answer_ownership.py` |
| `evaluation`, golden datasets | `knowledge/test_golden_dataset_api.py`, `use_cases/test_evaluation.py` |
| `promptRouters`, `prompt_routers()` in `utils.py` | `runtimes/test_prompt_routing.py` |
| `model-lifecycle`, `allowedModelIds`, model settings | `operations/test_model_lifecycle.py`, `operations/test_allowed_models.py` |
| Alarms, metrics, log groups (Observability stack, `log-groups.ts`) | `operations/test_failure_alarms.py`, `operations/test_alarm_emails.py`, `operations/test_log_retention.py` |
| Capacity settings | `operations/test_capacity_settings.py` |
| `serviceNetwork`, `agentcoreInVpc`, `networkMode`, the WAF, VPC endpoints | `network/` (run it on its own, and after a teardown) |
| The UseCases or ExampleTools stack, `src/services/use-cases/`, the example Gateway or MCP server | `use_cases/`, and `runtimes/test_gateway.py`, `runtimes/test_mcp_server.py` |
| `use-case-deletion` | `use_cases/test_deletion.py` |
| `use-case-history` | `api/test_use_case_history.py`, `use_cases/test_deletion.py` |
| `src/tests/conftest.py` | A full run: every test uses it |
| A system test file | That file |
| Something every request passes through (`invoke_model`, auth, `sharedEnv`, the API) | A full run |

Commands, from the repository root in the virtual environment, after `eval "$(python src/scripts/accelerator_config.py <env> --shell)"`:

```bash
pytest src/tests/system/checks/test_judge.py --env ${ENV} -v -rs
pytest src/tests/system/runtimes --env ${ENV} -v -rs
pytest src/tests/system --env ${ENV} -v -rs
```

Add `-k <name>` for one test, `-m disruptive` only when the change is to what a disruptive test checks, and `--allow-prod` only for a deployment whose `deploymentType` is `prod`, saying so.

**What no test checks.** Some changes alter what a deployment does in ways no system test asserts: log lines and their fields, metric names and dimensions, alarm descriptions, email text, a dashboard. Passing tests only show those paths still run. Add the manual check that proves the change, after the tests, such as a Logs Insights query for one request (`/debug-request`), the metric in CloudWatch, or the email in the inbox, and say whether a system test should be added for it ("What a change needs" in the testing guide).

**Markers.** Tests for a feature the deployment doesn't have skip themselves ("Markers" in the testing guide). Say when a test in the plan needs a feature, such as the UseCases stack or a Knowledge Base, so the user knows a skip isn't a pass.

### 4. Cost and time

Give a rough estimate, and say it's rough: what a run costs depends on the models, the documents and how long the answers are. Take the figures from the testing guide's folder table and token budget section rather than from memory, for example:

- a full run: about 30 minutes, about USD 1–1.50 in model calls and about 256,000 of the test user's tokens with the example stacks, about 85,000 without them
- `api/`, `runtimes/`, `knowledge/` and `checks/` ask questions: a few cents each, against the test user's daily token budget
- `network/` only reads, and is free
- `use_cases/` runs the evaluation twice, a few cents outside the test user's budget
- `operations/` sends an alarm email on purpose, and the allowed-models test sets off an alarm that emails; say so

Check the budget the run needs fits what the test user has left today ("The token budget" in the testing guide): say how much the plan uses against `perUserDailyTokenBudget`.

**Ask before a wider run.** Offer the narrow set first. Suggest a full run only when the change reaches every request, and ask before giving it.

### 5. Load test

Only after changing the retry and back-off code, the account's Lambda quota or concurrency settings, or before a release: `pytest src/tests/load --env ${ENV} -v -rs -m costly`. It sends about 24 model calls, a good share of the test user's daily budget. Leave it out otherwise, and say so.

## Finish

End with the plan's total: which local checks, which stacks to deploy, which system tests with their rough time, tokens and cost, and what they change on the deployment. Keep it to what the user runs; the reasons go beside each step, not in a separate essay.
