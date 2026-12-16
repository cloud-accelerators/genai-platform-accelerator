# GenAI Platform Accelerator

[![License](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)
[![Latest release](https://img.shields.io/github/v/release/cloud-accelerators/genai-platform-accelerator)](https://github.com/cloud-accelerators/genai-platform-accelerator/releases/latest)

A structured starting point for safe, responsible enterprise GenAI on AWS — deploy it, learn from it, adapt what fits, replace what doesn't.

An independent open-source project, not affiliated with, sponsored or endorsed by Amazon Web Services (AWS).

> **Status: public alpha.** The core platform works and has been tested in a development account, but it isn't ready for production. There's still plenty to build and test, and settings and APIs may change. See the [Roadmap](https://github.com/orgs/cloud-accelerators/projects/3) for what's next and the [requirements](docs/requirements.md) for what's built. **Feedback and contributions are welcome.** A good place to start is an issue marked [help wanted](../../issues?q=is%3Aissue+is%3Aopen+label%3A%22help+wanted%22).

---

## 🎯 What it is

The GenAI Platform Accelerator is a **platform for running AI assistants on AWS**. You deploy it once into your own AWS account, and it provides the foundational layers that every assistant needs: secure access, routing, the AI patterns themselves, your knowledge, answer checking, and cost and quality controls. Each new assistant, such as an HR assistant for staff or a product help assistant for customers, is then registered on the platform rather than built from scratch, and can use all of those layers without building them. The API and the rest of these docs call an assistant a **use case**.

![GenAI Platform Accelerator platform layers. Client applications (web or intranet apps, chat apps, other systems) call the platform, whose layers run top to bottom: entry and sign-in (REST and WebSocket API, AWS WAF, Cognito or your own identity provider); runtime router (budget check, semantic cache, use case registry); runtimes, per use case (Simple RAG, Strands agent, Managed agent, Pipeline); knowledge and models (Amazon Bedrock models, a vector store in S3 Vectors, OpenSearch Serverless or Bedrock Knowledge Bases, AgentCore Memory); and checks (Bedrock Guardrails, LLM-as-Judge, human review). Across every assistant: cost controls, a nightly evaluation of answers from documents, observability, and an audit record of every request.](docs/architecture/accelerator-layers.drawio.svg)

Each box is described in [docs/architecture/](docs/architecture/), with request and data flow diagrams.

### The foundational layers

Terms such as RAG, semantic cache and LLM-as-Judge are explained in the [glossary](docs/glossary.md).

| Layer | What it provides | Why you want it |
|---|---|---|
| **Entry and sign-in** | One REST and WebSocket API for every assistant, behind AWS WAF, with sign-in through Cognito (with MFA) or your own identity provider, or IAM and API keys for other systems. Simple RAG answers that can't be sent for human review can stream over the WebSocket as they're written | Only approved people and systems can reach any assistant, and there's one front door to secure and monitor instead of one per assistant |
| **Runtime router** | For every request: a check against the user's and the assistant's daily token budget, a semantic cache that answers repeated questions, and the registry that holds each assistant's settings | Budgets are checked before any AI model is called, to limit spending (not a hard cap: questions already running can go over), repeated questions cost almost nothing, and a new assistant is a registration through the API, with no code or redeploy |
| **Runtimes** | Four ways for an assistant to work, chosen per assistant: Simple RAG (answers from your documents), a Strands agent (reasons and calls tools, including MCP servers and AgentCore Gateway tools), a managed agent (an agent defined only by settings, run on AgentCore Harness, that searches your documents and calls AgentCore Gateway tools) and Pipeline (chains assistants, each step feeding the next) | Each assistant uses the pattern it needs without anyone building it, and can switch pattern without a redeploy |
| **Knowledge and models** | Amazon Bedrock models (Claude by default, changed in config), automatic ingestion of your documents, including PDF, Word, HTML and CSV files, into a vector store (S3 Vectors, OpenSearch Serverless or Bedrock Knowledge Bases), conversation history, and AgentCore Memory for Strands agents | Upload documents and they become searchable; models can change without code changes; assistants remember the conversation, and Strands agents remember each user across conversations |
| **Checks** | Bedrock Guardrails (blocked topics, personal data, prompt attacks), an LLM-as-Judge that scores answers from documents against their sources, and human review for low-scoring answers | Unsafe questions and answers are blocked, doubtful answers from documents go to an expert before the user sees them (no check catches everything), and experts can add approved answers to the assistant's knowledge |
| **Across every assistant** | Daily token budgets per user, per assistant and overall; a nightly evaluation that asks each assistant answering from documents (`simple-rag`) the questions in its golden dataset and scores its answers ([RAGAS](docs/runbooks/ragas-evaluation.md#what-ragas-is)-style), with alerts when scores drop; tracing and metrics (X-Ray, CloudWatch); and an audit record of every request (see [Security](docs/security.md#audit-records)) | You can limit and see token use, see how each assistant's answers are judged, notice when a document assistant's answers get worse, and show who asked what. A report of each assistant's cost is planned |

### Why a platform

Every AI assistant faces the same risks: people trying to trick it into ignoring its rules or revealing what it shouldn't, personal data leaking into answers or logs, answers that are confident but wrong, costs that run away, and agents taking actions nobody approved. Organisations also have to show they use AI responsibly: answers are checked, people can see where they came from, someone reviews the doubtful ones, and every request can be accounted for. These are the risks in the [OWASP Top 10 for LLM Applications 2026](https://genai.owasp.org/top-10-for-llm-applications-2026/) and the areas [AWS's responsible AI dimensions](https://aws.amazon.com/ai/responsible-ai/) cover.

Left to each team, these controls get built differently, partly, or not at all, and nobody can check them across assistants. That's why the platform exists. The controls are built once, sit between every assistant and the models, and apply to every request whether or not the team building the assistant thought of them. A security or risk reviewer checks one platform instead of every assistant. Teams also stop rebuilding the same sign-in, spending limits and monitoring, and spend their time on what makes their assistant useful: its instructions, its documents and the questions it's tested with.

Not every control is built yet. [Security](docs/security.md) lists what's in place and what isn't, and the [requirements](docs/requirements.md) say what's planned.

**An example.** HR uploads its policy documents and registers an "HR assistant" with a name, instructions for the AI and where its documents are. When a member of staff asks "How many days of annual leave do I get?" from your intranet, the platform checks who they are and their daily allowance, searches the HR documents, has an AI model write the answer, has a second model check it against the documents, and returns it with its sources. If the check fails, an HR expert reviews it first. Every step is recorded.

**What it isn't.** It isn't a chat app: it's an API, and you build the screens your users see (example apps are included to start from). And it isn't a hosted service: it runs in your AWS account, and you own and operate it. Nor is it a finished product: it's a working starting point that you adapt, swapping, removing or extending any layer to fit your compliance needs, scale and organisation.

**What you still need to build:**

- Your UI or client application — the platform is an API (REST and WebSocket); the `src/frontend/` examples show how to call it but are not production systems
- The actual use cases — system prompts, knowledge bases, evaluation datasets
- Your own integrations (data sources, auth providers, downstream systems)
- Production hardening for your specific scale and compliance requirements
- Before a customer-facing use case: the extra controls in [ADR-022](docs/architecture/adr/ADR-022-use-case-audience.md), such as a customer sign-in kept apart from staff sign-in, caching per user, telling users they're talking to AI, and erasing all of a user's data. They're designed but not built yet; the [requirements](docs/requirements.md#2-release-gates) list them

**Who it's for:**

| Who | What it gives you | Start with |
|---|---|---|
| Architects and security reviewers | The design decisions and their trade-offs, the security controls, and what your Landing Zone must provide | [Architecture](docs/architecture/README.md), [Security](docs/security.md), the [ADRs](docs/architecture/adr/README.md) |
| Engineers learning GenAI on AWS | Real patterns, end to end: retrieval-augmented answers, agents on AgentCore, guardrails, evaluation and human review, deployable to a dev account | [Route A in Getting started](docs/getting-started.md#route-a-everything-in-a-dev-account), then [Architecture](docs/architecture/README.md) |
| Platform and cloud teams | A governed AI layer you run once and offer to every team in the organisation, instead of each team building its own | [Design Envelope](docs/design-envelope.md), then [route A in Getting started](docs/getting-started.md#route-a-everything-in-a-dev-account) |
| Teams building an assistant | Register an assistant, upload its documents and call one API; sign-in, budgets, answer checks and human review come with it | [Example use cases](docs/examples/README.md), [Building use cases](docs/guides/building-use-cases.md), [API reference](docs/api-reference.md) |

### Models

At runtime, the platform calls Amazon Bedrock using the [Converse API](https://docs.aws.amazon.com/bedrock/latest/userguide/conversation-inference.html), which is model-agnostic. The models are settings, `bedrockModelId` for answers and `judgeModelId` for the judge, each with a fallback that's called first while it keeps failing: point them at any Bedrock model the Converse API supports (Titan, Llama, Mistral, Command or Claude) with a config change and redeploy, or change them in AppConfig without one — no code changes needed. Reasoning models, which put their reasoning before the answer, don't work yet. A use case can choose its own model, from the models the deployment allows (`allowedModelIds`).

Bedrock retires models over time, and a retired model makes every call fail, so the platform checks every model it uses each day and emails the alert address when one is scheduled for retirement — see [Retirement alerts](docs/runbooks/bedrock-model-access.md#retirement-alerts). Check a model is Active before you switch to it ([Model lifecycle](docs/runbooks/bedrock-model-access.md#model-lifecycle--models-are-retired-over-time)).

### How it relates to other projects

The main difference is shape. This project is one deployment that every assistant shares: each request goes through the same API and router, where sign-in, daily budgets, answer checks, human review and the audit record happen, so they're applied the same way to every assistant and a reviewer checks them in one place. A new assistant is an entry in the registry, added through the API without a deployment.

- **[Generative AI Application Builder on AWS](https://docs.aws.amazon.com/solutions/generative-ai-application-builder-on-aws/)** is an AWS Solution with a web dashboard that deploys each chat or agent application as its own stack, with its own API, web UI and settings. AWS is retiring it on 28-02-2027.
- **[Amazon Bedrock AgentCore samples](https://github.com/awslabs/agentcore-samples)** show how to build, deploy and run individual agents on AgentCore, across frameworks. This project uses AgentCore services (Runtime, Memory, Identity, Gateway and Harness) to run two of its four runtimes, the Strands agent and the managed agent, alongside answers from documents and pipelines, all behind the same shared layers.

---

## 📚 Documentation

| I want to… | Start with |
|---|---|
| Understand what it is and whether it fits | This page, then [Architecture](docs/architecture/README.md), the [Design Envelope](docs/design-envelope.md), [Running costs](docs/running-costs.md) and [Security](docs/security.md) |
| Deploy it and check it works | [Getting started](docs/getting-started.md), then the [deployment guide](docs/guides/deployment.md) and the [testing guide](docs/guides/testing.md). To choose the network, sign-in and vector store: [network setup](docs/guides/choosing-a-network.md), [sign-in and access](docs/guides/sign-in-and-access.md) and [vector store](docs/guides/choosing-a-vector-store.md) |
| Use it, and try the examples | The [API reference](docs/api-reference.md), the [example use cases](docs/examples/README.md) and the [example frontends](docs/guides/example-frontends.md) |
| Operate it | [Alarms and metrics](docs/guides/alarms-and-metrics.md), the [runbooks](docs/runbooks/README.md) and [managing users](docs/runbooks/managing-users.md) |
| Build on it | [Choosing a runtime](docs/guides/choosing-a-runtime.md), [Building use cases](docs/guides/building-use-cases.md) and the [configuration reference](docs/configuration.md) |
| See what's built and what's planned | The [requirements](docs/requirements.md), the [Roadmap project](https://github.com/orgs/cloud-accelerators/projects/3), the [changelog](CHANGELOG.md) and the [decision records](docs/architecture/adr/README.md) |
| Contribute, report a bug or give feedback | [Status and feedback](#-status-and-feedback), [Contributing](#-contributing) and [SECURITY.md](SECURITY.md) for vulnerabilities |

The [documentation map](docs/README.md) lists every document, and each folder in [`docs/`](docs/) has its own introduction.

---

## 💰 Running costs

A rough guide, not a quote: about $15–100/month for a low-traffic dev deployment with `serviceNetwork: "public"` (about $45 more with `vpc`, plus a NAT or other egress), and ~$1,000–3,000/month for small production at ~5,000 questions a day. Most of it is the AI models, at about $0.015–0.03 for each question they answer. OpenSearch Serverless adds at least ~$350/month, and the nightly evaluation roughly $10–100/month for each use case with a golden dataset, depending on how many questions it has. Daily token budgets limit spend: they're checked before any model is called, but questions already running can go over. The breakdown and assumptions are in [Running costs](docs/running-costs.md).

---

## 🔒 Security

Every AWS service call is authenticated by the Lambdas' IAM roles, so the platform stores no AWS credentials. [Security](docs/security.md) covers the built-in controls, what your Landing Zone is expected to provide, where sensitive values are kept, audit records, what isn't provided yet (such as customer-managed KMS keys) and regulated data. To report a vulnerability, see [SECURITY.md](SECURITY.md).

---

## 🚀 Getting started

[Getting started](docs/getting-started.md) has every step and command. In short, for a dev account:

1. **Check the prerequisites:** an AWS account, Node.js 20.11+, Python 3.12 or 3.13, the AWS CLI, Docker, and Bedrock model access in the account.
2. **Clone, configure and install:** copy `env.example.json` to `env.dev.json`, fill in the two email addresses and set `deploymentType` to `"dev"`. The example's models are `eu.*` inference profiles, so outside the EU, change their prefix. Then run `npm ci` and set up a Python virtual environment.
3. **Bootstrap CDK** in the account and Region.
4. **Deploy everything:** the example tools first, then the rest with `cdk deploy --all`, about 30 minutes in all.
5. **Run the system tests,** about $1–1.50 in model calls, then ask the example use cases questions.

For anything other than a dev account, deploy the five platform stacks on their own and register a use case of your own ([route B](docs/getting-started.md#two-ways-through)). To remove a deployment, see [Removing a deployment](docs/getting-started.md#removing-a-deployment).

---

## 📁 Project structure

The code is under `src/`, and documentation is under `docs/`. [Project structure](docs/project-structure.md) lists every Lambda, script and top-level document, and what each is for.

```
genai-platform-accelerator/
├── .claude/skills/      ← Claude Code skills (see below)
├── .github/             ← Issue forms, PR template, CI and release workflows, Dependabot
├── docs/                ← Documentation; docs/README.md is the map
└── src/
    ├── eval/            ← Sample golden datasets for the nightly evaluation
    ├── frontend/        ← Example admin console and chat UI (not production)
    ├── infra/           ← CDK TypeScript: 5 platform stacks and 3 optional example stacks
    ├── scripts/         ← Developer scripts, including the verification gate and teardown
    ├── services/        ← One folder per Lambda; shared/src/utils.py is the key file
    └── tests/           ← Tests against a deployed environment: system/ and optional load/
```

---

## ⚡ Claude Code skills

Using Claude Code is optional: nothing in the platform depends on it. If you do use it, the repository is set up as a worked example of Claude Code speeding up work on a CDK/Lambda codebase. It reads `CLAUDE.md` for the architecture and conventions, and the [skills](https://code.claude.com/docs/en/skills) in `.claude/skills/` handle common extension tasks without you explaining the codebase each time. In a Claude Code session started in the repository folder, type a skill with what it should work on, such as `/explain src/services/semantic-cache/src/handler.py`, or describe the task and Claude Code picks the matching skill; type `/` to list them. [Claude Code skills](docs/guides/claude-code-skills.md) says what each one needs, what it costs and what Claude Code can run on its own.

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

---

## 🚦 Status and feedback

The accelerator is an open-source starting point, not a finished product, and still before version 1.0. Settings and API fields can change between releases, and the [changelog](CHANGELOG.md) marks every breaking change. It has been deployed to a dev account and tested end to end with the [system tests](docs/guides/testing.md#system-tests), but not yet run in production. Reasoning models, which put their reasoning before the answer, don't work yet ([Models](#models)). Options not yet tested on a deployment have an [untested-path issue](../../issues?q=is%3Aissue+is%3Aopen+label%3Auntested-path), and known bugs are tracked as [issues](../../issues?q=is%3Aissue+is%3Aopen+label%3Abug). The [requirements](docs/requirements.md) say what's built and what's still to do. There's no support agreement.

Feedback is very welcome, all on GitHub:

- **Bugs and documentation problems:** open an [issue](../../issues/new/choose); the forms ask for what's needed to reproduce it.
- **Questions, ideas and how it went for you:** start a [discussion](../../discussions). Whether Getting started worked, in which Region and network mode, and what was confusing, helps most.
- **Security vulnerabilities:** report them privately, as [SECURITY.md](SECURITY.md) explains, never in an issue.

---

## 🤝 Contributing

**Contributing:** fork the repository and open a pull request. If your change affects what's deployed or how it behaves in AWS, test it in your own AWS account and include the results ([testing in AWS](CONTRIBUTING.md#testing-in-aws)).

**Running your own:** use a release in your own AWS accounts. You're responsible for its configuration, deployment, upgrades, security and costs. Keep private configuration in a private repository, not a public fork ([your own copy](docs/guides/deployment.md#your-own-copy)).

Contributions are welcome. Everyone taking part follows the [Code of Conduct](CODE_OF_CONDUCT.md). [CONTRIBUTING.md](CONTRIBUTING.md) takes you from agreeing a change to opening a pull request, including from a fork. To find something to work on, look for issues marked [help wanted](../../issues?q=is%3Aissue+is%3Aopen+label%3A%22help+wanted%22), or see the [Roadmap](https://github.com/orgs/cloud-accelerators/projects/3) for what's planned and in what order ([how the Roadmap works](docs/guides/maintaining.md#the-roadmap-labels-and-milestones)). Comment on an issue before you start work on it. For anything larger than a fix that doesn't have an issue, open an issue or a discussion first, so the approach can be agreed before you build it.

---

## 📄 Licence

Licensed under the [Apache License 2.0](LICENSE). You can use, change and redistribute it, including commercially, under the terms of the licence. [NOTICE](NOTICE) has the copyright and trademark notices.
