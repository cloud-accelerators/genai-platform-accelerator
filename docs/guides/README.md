# Guides

How to deploy and test the platform, build on it and run it. Each guide explains one task from start to finish. For what to do when something goes wrong, see the [runbooks](../runbooks/README.md); for every setting, the [configuration reference](../configuration.md); for every endpoint, the [API reference](../api-reference.md).

**Deploying and testing the platform**

| Guide | Read it when |
|---|---|
| [Deploying the Accelerator](deployment.md) | Deploying for the first time, updating a deployment, or cleaning up or removing one. The README's [Getting started](../../README.md#-getting-started) is the short version |
| [Testing](testing.md) | Running the unit, system or load tests, or working out what tests a change needs |

**Choosing the deployment's setup**

| Guide | Read it when |
|---|---|
| [Choosing a Network Setup](choosing-a-network.md) | Deciding how clients reach the API (`networkMode`) and where the Lambdas run (`serviceNetwork`), or switching a running deployment between `vpc` and `public` |
| [Choosing a Vector Store](choosing-a-vector-store.md) | Deciding between S3 Vectors, OpenSearch Serverless and a Bedrock Knowledge Base, setting one up (including a Knowledge Base of your own), or changing it later |
| [Running on OpenSearch Serverless](opensearch-serverless.md) | Switching a deployment to OpenSearch Serverless or back, checking its indexes and documents, and looking after a collection you can only reach from inside the VPC |
| [Sign-in and Access](sign-in-and-access.md) | Choosing how callers sign in (`authMode`), and setting up administrators, reviewers and who may ask each use case |

**Building use cases**

| Guide | Read it when |
|---|---|
| [Choosing a Runtime](choosing-a-runtime.md) | Deciding between `simple-rag`, `strands`, `managed-agent` and `pipeline` for a use case |
| [Building use cases and agents](building-use-cases.md) | Registering a use case and building it on its runtime: agents, pipelines, CDK constructs, WebSocket push, the judge, prompts and updating a use case |
| [Connecting an MCP server](connecting-an-mcp-server.md) | Building an MCP server for agents to call, or connecting one that another team or a supplier runs |
| [Intelligent Prompt Routing](intelligent-prompt-routing.md) | Letting Bedrock pick the cheaper of two models for each question to a `simple-rag` use case |
| [Example frontends](example-frontends.md) | Running the example chat app and admin console against a deployment, or building a browser UI of your own |

**Running the platform**

| Guide | Read it when |
|---|---|
| [Alarms and Metrics](alarms-and-metrics.md) | An alarm email arrives, or you want to know what's watched, which metrics each alarm uses, and what's on the dashboard |

**Working on it with Claude Code**

| Guide | Read it when |
|---|---|
| [Claude Code skills](claude-code-skills.md) | Using the repository's skills to add a Lambda, runtime or use case, explain the code, debug a request or deploy |

**Maintaining the project**

| Guide | Read it when |
|---|---|
| [Maintaining the Accelerator](maintaining.md) | Running the Roadmap, making a release, deploying one, or working on CI |

