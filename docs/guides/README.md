# Guides

How to deploy and test the platform, build on it and run it. Each guide explains one task from start to finish. For what to do when something goes wrong, see the [runbooks](../runbooks/README.md); for every setting, the [configuration reference](../configuration.md); for every endpoint, the [API reference](../api-reference.md).

| Guide | Read it when |
|---|---|
| **Deploying and testing the platform** | |
| [Deploying the Accelerator](deployment.md) | Deploying for the first time, updating a deployment, or cleaning up or removing one. [Getting started](../getting-started.md) is the short version |
| [Testing](testing.md) | Running the unit, system or load tests, or working out what tests a change needs |
| [What the system tests check](what-the-system-tests-check.md) | Finding which system tests cover an area of the platform, and what each folder's tests check |
| **Choosing the deployment's setup** | |
| [Choosing a Network Setup](choosing-a-network.md) | Deciding how clients reach the API (`networkMode`) and where the Lambdas run (`serviceNetwork`), or switching a running deployment between `vpc` and `public` |
| [Choosing a Vector Store](choosing-a-vector-store.md) | Deciding between S3 Vectors, OpenSearch Serverless and a Bedrock Knowledge Base, setting one up (including a Knowledge Base of your own), or changing it later |
| [Choosing an Encryption Key](encryption-keys.md) | Deciding whether the deployment's stores use keys AWS manages, a key the platform creates or a key of your own (`kmsEncryptionKey`), setting up your own key's policy, and what happens to the key when a deployment is removed |
| [Running on OpenSearch Serverless](opensearch-serverless.md) | Switching a deployment to OpenSearch Serverless or back, checking its indexes and documents, and looking after a collection you can only reach from inside the VPC |
| [Sign-in and Access](sign-in-and-access.md) | Choosing how callers sign in (`authMode`), and setting up administrators, reviewers and who may ask each use case |
| **Building use cases** | |
| [Building use cases](building-use-cases.md) | Starting here: the steps to build any use case and which page covers each runtime, registering, choosing a model, naming, who can ask it, and updating or removing one |
| [Building use cases — agents](building-agents.md) | Building a `strands` or `managed-agent` use case, giving it tools, and designing agents whose tools change things |
| [Building use cases — pipelines](building-pipelines.md) | Chaining use cases one after another, and how a pipeline is judged |
| [Building use cases — RAG](building-rag-use-cases.md) | Building a `simple-rag` use case that answers from your documents: its instructions, registering it, uploading its documents and asking it |
| [CDK constructs](cdk-constructs.md) | Defining use cases in CDK, beside the platform's stacks |
| [Choosing a Runtime](choosing-a-runtime.md) | Deciding between `simple-rag`, `strands`, `managed-agent` and `pipeline` for a use case |
| [Connecting an MCP server](connecting-an-mcp-server.md) | Building an MCP server for agents to call, or connecting one that another team or a supplier runs |
| [Cost budgets](cost-budgets.md) | Setting daily token budgets for the deployment, each user and each use case, what counts towards them, and sizing them |
| [Documents and knowledge indexes](documents-and-knowledge-indexes.md) | Where a use case's documents are kept and searched, the types each vector store reads, sharing or changing an index, keyword search and reranking |
| [Example frontends](example-frontends.md) | Running the example chat app and admin console against a deployment, or building a browser UI of your own |
| [Intelligent Prompt Routing](intelligent-prompt-routing.md) | Letting Bedrock pick the cheaper of two models for each question to a `simple-rag` use case |
| [Prompt management](prompt-management.md) | Keeping a use case's instructions in Bedrock Prompt Management, and testing a version before promoting it |
| [Real-time results](real-time-results.md) | Getting agent answers pushed over a WebSocket instead of polling, and streaming `simple-rag` answers |
| [The judge and human review](judge-and-human-review.md) | Choosing a use case's judge settings, what scores mean, when answers go to human review, judge prompts, and checking answers against a separate Knowledge Base |
| **Running the platform** | |
| [Alarms and Metrics](alarms-and-metrics.md) | An alarm email arrives, or you want to know what's watched, which metrics each alarm uses, and what's on the dashboard |
| **Working on it with Claude Code** | |
| [Claude Code skills](claude-code-skills.md) | Using the repository's skills to add a Lambda, runtime or use case, explain the code, debug a request or deploy |
| **Maintaining the project** | |
| [Maintaining the Accelerator](maintaining.md) | Running the Roadmap, making a release, deploying one, or working on CI |
