# Documentation

Everything about the GenAI Platform Accelerator beyond the [README](../README.md), grouped by what you're doing. Each folder has its own introduction: [architecture](architecture/README.md), [guides](guides/README.md), [runbooks](runbooks/README.md) and [examples](examples/README.md).

**Deciding whether it fits**
- [Architecture](architecture/README.md): overview, [request flows](architecture/request-flows.md), [data flows](architecture/data-flows.md), [AgentCore features](architecture/agentcore.md) and the [decision records (ADRs)](architecture/adr/README.md)
- [Design Envelope](design-envelope.md): what it's built for, scale and latency targets, availability, prerequisites, and what it doesn't own
- [Requirements](requirements.md): what's built and what's planned, with priorities and a permanent ID for each requirement, and a [glossary](requirements.md#glossary) of the terms used
- [Running costs](running-costs.md): rough monthly costs for dev and small production
- [Security](security.md): built-in controls, what your Landing Zone provides, secrets, audit records, gaps and regulated data

**Deploying it**
- [Getting started](../README.md#-getting-started), in the README: the steps in order
- [Configuration reference](configuration.md): every `env.dev.json` field, with network, auth and vector store options compared
- [Deployment guide](guides/deployment.md): what to set up first, what `cdk deploy` does for you, the first deploy and what to do after it, updating, cleaning up and removing a deployment

**Building on it**
- [API reference](api-reference.md): every endpoint's request and response, async answers, conversations, human review, and every field a use case can have
- [Choosing a runtime](guides/choosing-a-runtime.md): `simple-rag`, `strands`, `managed-agent` and `pipeline` compared, and when to use each
- [Building use cases](guides/building-use-cases.md): building each runtime, CDK constructs, WebSocket push, the judge, prompts and updating a use case
- [Connecting an MCP server](guides/connecting-an-mcp-server.md): what the platform expects of an MCP server, designing its tools, keeping its key in Secrets Manager and giving it to agents
- [Intelligent prompt routing](guides/intelligent-prompt-routing.md): defining prompt routers and choosing one per use case
- [Example use cases](examples/README.md): at least one per runtime, answering from sample HR, IT service desk, travel and expenses, and airline documents; with [the airline example](examples/airline-assistant.md) and [the example tools](examples/example-tools.md), a Gateway and a mock MCP server
- [Example frontends](guides/example-frontends.md): the example chat app and admin console, and running them against a deployment

**Running it**
- [Alarms and metrics](guides/alarms-and-metrics.md): every alarm, the metric and dimensions it watches, and the other alert emails
- [Runbooks](runbooks/README.md): what to do when something goes wrong in operation, from model failover and exhausted budgets to ingestion failures, guardrail false positives, security incidents, failed deploys and stalled teardowns, and managing users

**Changing it**
- [CONTRIBUTING.md](../CONTRIBUTING.md): branching, commits, the verification gate and pull requests
- [Testing guide](guides/testing.md): unit, system and load tests, and what a change needs
- [Claude Code skills](../README.md#-claude-code-skills), in the README: the repository's skills for common tasks
