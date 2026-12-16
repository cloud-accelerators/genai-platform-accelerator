# Claude Code skills

The repository includes thirteen [Claude Code](https://code.claude.com/docs/en/overview) skills for common tasks: adding a config field, a Lambda, a runtime or a use case, explaining how part of the platform works, working out which tests a change needs, debugging a request, deploying, replacing a retiring model, and more. Each one is a set of instructions in `.claude/skills/<name>/SKILL.md` that Claude Code follows when you run it, so you don't have to explain the codebase each time.

Claude Code is optional: nothing in the platform depends on it, and every task the skills help with can be done by hand with the guides and runbooks. This page says what each skill does, how to run one and what each needs from you.

---

## The skills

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

## Running a skill

1. **Start Claude Code in the repository folder**, in the terminal (`claude`), in VS Code or JetBrains with the Claude Code extension, or in the desktop app with the folder open. The skills only load in a session started there, along with `CLAUDE.md`, which gives Claude the architecture and conventions.
2. **Run the skill**, in either of two ways:
   - **Type it with what it should work on**, such as `/explain src/services/semantic-cache/src/handler.py`. Type `/` on its own to list the skills.
   - **Describe the task in plain words**, such as "how does the semantic cache work?" or "why isn't my document showing up in answers?". Claude Code picks the matching skill from its description.
3. **Answer its questions.** A skill that needs more, such as a use case's ID or which environment, asks for it.

Run on its own, with nothing after it, a skill that needs a subject, like `/explain`, can only ask what you meant.

## What each skill needs

Skills that work against a deployment need AWS credentials for its account in the terminal, and give their commands with the variables from `accelerator_config.py --shell` ([Getting started](../getting-started.md), step 3). The ones that call the API also need the `API` and `TOKEN` variables from step 6, for a user in an administrator group.

| Skill | Give it | Needs | Costs | Example |
|---|---|---|---|---|
| `/add-config-field` | The field's name, type, default and what it does, or the change to an existing one | The repository only | Nothing | `/add-config-field` for a limit on the length of the judge's verdicts |
| `/add-lambda` | The function's name, what it does and what triggers it | The repository only | Nothing | `/add-lambda` for a Lambda that tidies old sessions every night |
| `/add-runtime` | The runtime's name, and whether it answers within the API's 29 seconds | The repository only | Nothing | `/add-runtime` for a LangGraph runtime |
| `/add-use-case` | What the use case is for: what it answers or does, where its answers come from, whether it acts on anything, and who uses it. Then its ID and name, and any settings of its own | A deployment and an administrator's token, to run the commands it gives | Nothing until you upload documents or ask it questions | `/add-use-case` for a contracts assistant that answers from signed contracts, for everyone signed in |
| `/debug-request` | The request's `requestId` and the environment | AWS credentials for the deployment's account | Logs Insights charges per GB scanned, usually a fraction of a cent | `/debug-request 3f2b8c1e-5d4a-4e9b-a7c6-1b2d3e4f5a6b dev` |
| `/deploy` | The environment, and which stacks changed | AWS credentials, Docker running, and `src/infra/config/env.<env>.json` | What the deployment costs to run ([running costs](../running-costs.md)) | `/deploy` to dev after a change to the router |
| `/explain` | A file, a concept or a flow | The repository only | Nothing | `/explain what happens when a judge score is low` |
| `/golden-dataset` | The use case's ID, a few excerpts from its documents, and its subject | A deployment and AWS credentials, to upload the dataset and run an evaluation | Each evaluation question costs Bedrock tokens, to answer it and to score it | `/golden-dataset` for `policy-assistant` |
| `/test-plan` | Nothing for the current branch, or a PR, commit or files | The repository only; AWS credentials and a deployment to run the system tests it gives | Nothing to plan; the system tests it gives cost what they say, a rough estimate | `/test-plan` before pushing a change to the judge |
| `/test-prompt` | A Prompt Management prompt's ID and version, or a use case's ID, and some test questions | A deployment, AWS credentials and an administrator's token | Bedrock tokens for each question and evaluation run | `/test-prompt useCaseId=policy-assistant` |
| `/troubleshoot-ingestion` | The document, its use case, the environment and the vector store | AWS credentials for the deployment's account | Nothing, unless you re-ingest the document | `/troubleshoot-ingestion` for a PDF that never shows up in answers |
| `/update-model` | The change: a default model, a model to add to or remove from `allowedModelIds` or replace there, or a prompt router's model. The model that's going, or the setting that names it, and the new one if you know it | The repository; AWS credentials for the deployment's account to check a new model (read-only is enough) and, before removing one, to read AppConfig; and an administrator's token to find the use cases on a model | Nothing to make the change; the evaluation it suggests after the deploy costs Bedrock tokens | `/update-model` to replace Claude Haiku 4.5 before it retires, or to take a model no use case needs off the allowed list |
| `/write-test` | The Lambda, by name or path | The repository only; the tests run locally with no AWS credentials | Nothing | `/write-test src/services/semantic-cache` |

## What Claude Code can do on its own

The skills that change code write the files themselves: the config field and its docs, the Lambda and its tests, the runtime adapter, the CDK wiring and the README entries, as the repository's conventions ask. Review the change as you would anyone's, and run the [verification gate](../../CONTRIBUTING.md#verification-gate) before opening a pull request.

The skills that work against a deployment give you the commands to run, one per block, ready to paste into the terminal, and work out what's wrong from the results you paste back. Claude Code can also run a command itself if you allow it when it asks. The project's `.claude/settings.json` lets it run the unit tests, `ruff`, the CDK type check and tests, and read-only `git` commands without asking, and never lets it deploy, destroy a stack, or delete buckets, tables or keys: `/deploy` always hands you the deploy commands to run yourself. Your own `.claude/settings.local.json`, which isn't committed, can allow more.

## Changing a skill or adding one

A skill is a Markdown file with a short header: its `name`, and a `description` that Claude Code reads to decide when the skill fits a request ([Anthropic's skills documentation](https://code.claude.com/docs/en/skills)). Change the instructions in `.claude/skills/<name>/SKILL.md`, or add a folder with its own `SKILL.md` for a new skill, and start a new session to load it.

Don't write `$` before a digit in a skill, as in a price: Claude Code replaces `$0`, `$1` and so on with the words typed after the skill's name, so `$1–1.50` can turn into a word from the request. Write `USD 1–1.50` instead. Keep a skill in step with the platform: one that names a file, setting, function or command needs changing when that does, like any other doc. A new skill also gets a row in the README's [Claude Code skills](../../README.md#-claude-code-skills) table and in the table above.

---

To work on the platform itself, see [CONTRIBUTING.md](../../CONTRIBUTING.md); to build use cases on it, [Building use cases](building-use-cases.md).
