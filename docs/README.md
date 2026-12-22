# Documentation

Everything about the GenAI Platform Accelerator beyond the [README](../README.md), grouped in the order you're likely to need it: understanding it, deploying and testing it, using it, operating it, building on it, seeing what's built, and contributing. Each folder has its own introduction: [architecture](architecture/README.md), [guides](guides/README.md), [runbooks](runbooks/README.md) and [examples](examples/README.md).

**Understanding it, and whether it fits**
- [Architecture](architecture/README.md): overview, [request flows](architecture/request-flows.md), [data flows](architecture/data-flows.md) and [AgentCore features](architecture/agentcore.md)
- [Design Envelope](design-envelope.md): what it's built for, scale and latency targets, availability, prerequisites, and what it doesn't own
- [Running costs](running-costs.md): rough monthly costs for dev and small production
- [Security](security.md): built-in controls, what your Landing Zone provides, secrets, audit records, gaps and regulated data
- [Responsible AI](responsible-ai.md): what the platform does for each of AWS's responsible AI dimensions, what each use case's owner still has to do, and what isn't built yet
- [Glossary](glossary.md): the terms the docs use, such as RAG, semantic cache and LLM-as-Judge

**Deploying and testing it**
- [Getting started](getting-started.md): the steps in order, from a clone to a first answer, on either route
- [Deployment guide](guides/deployment.md): what to set up first, what `cdk deploy` does for you, the first deploy and what to do after it, your users, updating, cleaning up and removing a deployment
- [Configuration reference](configuration.md): every `env.<env>.json` field, with network, auth and vector store options compared
- [Testing guide](guides/testing.md): unit, system and load tests, and what a change needs
- [What the system tests check](guides/what-the-system-tests-check.md): every system test folder and what its tests check

**Using it, and trying the examples**
- [API reference](api-reference.md): every endpoint's request and response, async answers, conversations and human review
- [Use case fields](use-case-fields.md): every field a use case can have, its default and which runtimes use it
- [Example use cases](examples/README.md): at least one per runtime, answering from sample HR, IT service desk, travel and expenses, and airline documents, with [the airline example](examples/airline-assistant.md) and [the example tools](examples/example-tools.md), a Gateway and a mock MCP server
- [Example frontends](guides/example-frontends.md): the example chat app and admin console, and running them against a deployment

**Operating it**
- [Alarms and metrics](guides/alarms-and-metrics.md): every alarm, the metric and dimensions it watches, the other alert emails and the dashboard
- [Running on OpenSearch Serverless](guides/opensearch-serverless.md): what the `opensearch` store creates, switching to it and back, checking it works, and looking after a collection reachable only from inside the VPC
- [Runbooks](runbooks/README.md): what to do when something goes wrong in operation, from model failover and exhausted budgets to ingestion failures, guardrail false positives, security incidents, failed deploys and stalled teardowns
- [Managing users](runbooks/managing-users.md): adding, resetting and removing users, roles, and what an erasure request deletes

**Building on it**
- [Building use cases](guides/building-use-cases.md): where to start: the steps to build any use case, registering, naming, who can ask it, and updating or removing one
- [Choosing a runtime](guides/choosing-a-runtime.md): `simple-rag`, `strands`, `managed-agent` and `pipeline` compared, and when to use each
- [Building use cases — RAG](guides/building-rag-use-cases.md), [Building use cases — agents](guides/building-agents.md) and [Building use cases — pipelines](guides/building-pipelines.md): a page per runtime: `simple-rag`, `strands` and `managed-agent`, and chaining use cases
- [CDK constructs](guides/cdk-constructs.md): defining use cases in CDK
- [Cost budgets](guides/cost-budgets.md): daily token budgets, what counts towards them and sizing them
- [Documents and knowledge indexes](guides/documents-and-knowledge-indexes.md): document types, knowledge indexes, keyword search and reranking
- [Prompt management](guides/prompt-management.md): versioned prompts and testing a version before promoting it
- [Real-time results](guides/real-time-results.md): WebSocket push and streaming answers
- [The judge and human review](guides/judge-and-human-review.md): judge settings, scores, thresholds and when answers go to review
- [Connecting an MCP server](guides/connecting-an-mcp-server.md): what the platform expects of an MCP server, designing its tools, keeping its key in Secrets Manager and giving it to agents
- [Intelligent prompt routing](guides/intelligent-prompt-routing.md): defining prompt routers and choosing one per use case
- [Claude Code skills](guides/claude-code-skills.md): the repository's skills for common tasks, how to run them and what each one needs

**What's built, and what's planned**
- [Requirements](requirements.md): what's built and what's planned, with priorities and a permanent ID for each requirement
- [Roadmap project](https://github.com/orgs/cloud-accelerators/projects/3): planned and open work, in order, with milestones for each stage and a Backlog. Requirement issues link to the requirements
- [Changelog](../CHANGELOG.md): every release and what changed in it
- [Decision records (ADRs)](architecture/adr/README.md): why it's built the way it is, and the designs agreed but not built yet

**Contributing and feedback**
- [Status and feedback](../README.md#-status-and-feedback), in the README: how mature it is, and where to report bugs, ask questions and share how it went
- [CONTRIBUTING.md](../CONTRIBUTING.md): how to make a change, from agreeing it to opening a pull request
- [Project structure](project-structure.md): every folder, Lambda, script and top-level document, and what each is for
- [Maintainer guide](guides/maintaining.md): running the Roadmap, CI, releases and deploys
- [SECURITY.md](../SECURITY.md): reporting a vulnerability privately
- [Licence](../LICENSE): Apache License 2.0
