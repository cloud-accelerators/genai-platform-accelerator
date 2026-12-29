# CDK constructs

This guide is for defining use cases in CDK, beside the platform's stacks, instead of in the admin console or through the API ([three ways to register a use case](building-use-cases.md#three-ways-to-register-a-use-case)).

Four constructs in [src/infra/lib/constructs/](../../src/infra/lib/constructs/) wrap the four runtimes: `SimpleRagUseCase`, `StrandsUseCase`, `ManagedAgentUseCase` and `MultiAgentPipeline`. They create the underlying AWS resources and register the use case in DynamoDB in a single `cdk deploy`.

**Import them:**
```typescript
import { ManagedAgentUseCase, MultiAgentPipeline, SimpleRagUseCase, StrandsUseCase } from "../constructs";
```

Each section below gives what the construct creates, an example and its own props. The props every construct takes are in [Props every construct takes](#props-every-construct-takes), and the judge, human review and cache props in [Judge, human review and cache props](#judge-human-review-and-cache-props).

## Props every construct takes

| Prop | Type | Description |
|---|---|---|
| `allowedGroups` | string[] | Who can ask it: `["*"]` for everyone signed in, or a list of group names ([who can ask it](building-use-cases.md#who-can-ask-it)). Required, and checked at synth as the registry checks it |
| `category` | string | A category to group it by in UIs |
| `description` | string | What it's for, shown in UIs. Required |
| `displayName` | string | The name UIs show. Required |
| `registryTable` | `dynamodb.ITable` | The use case registry table (`fo.useCaseRegistryTable`). Required |
| `suggestedQuestions` | string[] | Up to 4 example questions a chat app offers |
| `useCaseId` | string | The use case's ID, such as `policy-assistant`: lowercase letters, numbers and hyphens ([naming](building-use-cases.md#use-case-naming-and-identity)). Required, and can't be changed |
| `userFacing` | boolean | `false` keeps a use case people don't ask directly, such as a pipeline step, out of chat apps' lists |

`allowedTools` entries are checked for their form at synth; whether each Gateway target or MCP server exists is checked only by the registry API. A deploy writes the construct's settings to the registry, over any change made to them through the API since.

---

## `SimpleRagUseCase`

Creates a registry entry for a document Q&A use case backed by Accelerator's own vector store. Upload documents to S3 — ingestion is automatic.

```typescript
new SimpleRagUseCase(this, "PolicyAssistant", {
  useCaseId:   "policy-assistant",
  displayName: "Policy Assistant",
  description: "Answers questions about company policies",
  allowedGroups: ["staff"],
  category:    "Policies",

  systemPrompt: `You are a policy assistant. Answer ONLY from the provided documents.
If the answer is not in the documents, say so clearly. Cite sources for every claim.`,

  judgeGroundingMode:       "grounded",
  judgeConfidenceThreshold: 4,
  enableSemanticCache:      true,

  // seedDocumentsPath: "../seed-docs/policy-assistant",  // uploads its documents on deploy

  registryTable:   fo.useCaseRegistryTable,
  knowledgeBucket: fo.knowledgeBucket,
});
```

**Key props:**

| Prop | Type | Description |
|---|---|---|
| `chunkStrategy` | `fixed` \| `semantic` \| `hierarchical` | How its documents are split into passages. Left out, the deployment's `defaultChunkStrategy`. Ignored on a Knowledge Base |
| `dailyTokenBudget` | number | Its own daily token budget ([cost budgets](cost-budgets.md#setting-a-per-use-case-budget)) |
| `enableContentCheck` | boolean | Check its documents' passages for prompt attacks, and leave out any that fail ([checking for hidden instructions](documents-and-knowledge-indexes.md#checking-for-hidden-instructions)). Off by default |
| `enableReranking` | boolean | `false` turns [reranking](documents-and-knowledge-indexes.md#reranking-search-results) off for the use case. Left out, it follows the deployment: on when `rerankModelId` is set |
| `enableStreaming` | boolean | [Stream answers](real-time-results.md#streaming-tokens-simple-rag) over the WebSocket as they're written. Off by default, and has no effect while the judge and human review are both on |
| `guardrailId` | string | A guardrail of its own, instead of the deployment's |
| `knowledgeBucket` | `s3.IBucket` | The knowledge bucket (`fo.knowledgeBucket`), for `seedDocumentsPath` |
| `knowledgeIndexName` | string | The use case's [knowledge index](documents-and-knowledge-indexes.md#knowledge-indexes). Defaults to `useCaseId` |
| `modelId`, `fallbackModelId` | string | Its own models, instead of the deployment's ([choosing a model](building-use-cases.md#choosing-a-model)) |
| `promptId`, `promptVersion` | string | A Bedrock Prompt Management prompt for its instructions, instead of `systemPrompt` ([prompt management](prompt-management.md)). `promptVersion` defaults to `1` |
| `ragTopK` | number | Passages each search returns, 1–50. If it's left out, the construct saves 5, so the use case doesn't follow the deployment's value ([changing these values](../configuration.md#changing-answer-settings)) |
| `seedDocumentsPath` | string | Local directory, relative to `src/infra`, whose files are uploaded to the use case's folder, `documents/<useCaseId>/`, at deploy time. Other files in the folder are never deleted, deleting the stack leaves the documents in place, and a later deploy uploads a file again only when it has changed. For a `strands` or `managed-agent` use case, or to upload only some of a directory's files, use the [`SeedDocuments`](../../src/infra/lib/constructs/seed-documents.ts) construct |
| `systemPrompt` | string | Inline prompt — use for dev/test |
| `vectorStoreBackend` | `s3vectors` \| `bedrock-kb` | This use case's backend, if not the deployment's. Must be one the deployment created ([letting use cases choose](choosing-a-vector-store.md#letting-use-cases-choose)) |

---

## `StrandsUseCase`

Registers a Strands agent. With `handlerPath`, it creates a Lambda function from a local source directory, bundles it with Docker, and registers it with `strandsAgentFunctionName` set, so the use case runs in that Lambda: use this when the agent's tools and logic belong in their own code. Without `handlerPath`, no Lambda is created and the agent runs in the platform's shared AgentCore container, with `systemPrompt` as its instructions and knowledge base search as its tool; the layers, `vpc` and `securityGroup` aren't needed then. The Lambda's role can call the model (including streaming), apply the guardrail and invoke `inbound-rag`; add anything else with `additionalPolicies`. The construct tags the Lambda `AcceleratorRole: agent`, so the admin console offers it by name; give an agent Lambda you deploy yourself the same tag, and a name starting with the deployment's `appName`, for the same. Deleting the stack removes the use case from the registry.

```typescript
new StrandsUseCase(this, "ResearchAgent", {
  useCaseId:   "research-agent",
  displayName: "Research Agent",
  description: "Synthesises answers from multiple knowledge base sources",
  allowedGroups: ["*"],
  category:    "Research",

  handlerPath:        "../services/use-cases/research-agent",
  knowledgeIndexName: "research-agent",   // optional; defaults to the useCaseId

  judgeGroundingMode:       "grounded",
  judgeConfidenceThreshold: 3,
  enableSemanticCache:      false,

  registryTable:    fo.useCaseRegistryTable,
  powertoolsLayer,
  sharedUtilsLayer: sharedUtilsLayer(this),
  vpc:              fo.vpc,         // both unset with serviceNetwork "public"
  securityGroup:    fo.lambdaSg,
  sharedEnv:        oo.sharedEnv,
});

// In the shared AgentCore container, with the judge off: answers from the model's own knowledge
new StrandsUseCase(this, "GeneralChat", {
  useCaseId:      "general-chat",
  displayName:    "General Chat",
  description:    "Answers general workplace questions from the model's own knowledge",
  allowedGroups: ["*"],
  allowedTools:   [],   // no Gateway or MCP tools
  systemPrompt:   "You are a helpful workplace assistant. Answer from your own knowledge. Don't search the knowledge base.",
  enableLlmJudge: false,
  registryTable:  fo.useCaseRegistryTable,
  sharedEnv:      oo.sharedEnv,
});
```

**Key props:**

| Prop | Type | Description |
|---|---|---|
| `additionalPolicies` | `iam.PolicyStatement[]` | More permissions for the agent Lambda's role, such as a table its tools use |
| `allowedTools` | string[] | The tools an agent in the shared container may use: `"gateway:<target name>"`, `"mcp:<server name>"`, `["*"]` for every tool, or `[]` for none. Required without `handlerPath` ([which agents get the tools](../architecture/agentcore.md#which-agents-get-the-tools)) |
| `dailyTokenBudget` | number | Its own daily token budget ([cost budgets](cost-budgets.md#setting-a-per-use-case-budget)) |
| `enableContentCheck` | boolean | Check passages and tool results for prompt attacks, and leave out any that fail. An agent Lambda's own code must do it ([checking for hidden instructions](documents-and-knowledge-indexes.md#checking-for-hidden-instructions)). Off by default |
| `environment` | object | More environment variables for the agent Lambda, beside `sharedEnv` |
| `guardrailId` | string | A guardrail of its own, instead of the deployment's |
| `handler` | string | The agent Lambda's entry point. Defaults to `src/handler.handler` |
| `handlerPath` | string | The agent Lambda's source folder, relative to `src/infra`, with `src/handler.py` and any `requirements.txt`. Leave out to run the agent in the shared container |
| `knowledgeIndexName` | string | The index its agent searches. Defaults to `useCaseId` |
| `powertoolsLayer`, `sharedUtilsLayer` | `lambda.ILayerVersion` | The agent Lambda's layers; required with `handlerPath` |
| `promptId`, `promptVersion` | string | A Bedrock Prompt Management prompt for the instructions of an agent in the shared container, instead of `systemPrompt`. `promptVersion` defaults to `1` |
| `sharedEnv` | object | The Orchestration stack's shared environment (`oo.sharedEnv`) |
| `systemPrompt` | string | The instructions of an agent in the shared container. An agent Lambda sets its own in its code |
| `vpc`, `securityGroup` | `ec2.IVpc`, `ec2.ISecurityGroup` | Where the agent Lambda runs: `fo.vpc` and `fo.lambdaSg`, or both left out with `serviceNetwork: "public"` |

The agent Lambda's handler contract is in [building a `strands` use case](building-agents.md#building-a-strands-use-case).

---

## `ManagedAgentUseCase`

Registers a `managed-agent` use case: an agent defined only by its settings, run on the deployment's AgentCore Harness. It creates no AWS resources of its own. The judge and human review are always off, as for agents generally, so it takes none of the [judge props](#judge-human-review-and-cache-props).

```typescript
new ManagedAgentUseCase(this, "OrdersAgent", {
  useCaseId:     "orders-agent",
  displayName:   "Orders Agent",
  description:   "Answers questions about customers' orders",
  allowedGroups: ["customer-service"],
  category:      "Customer service",

  systemPrompt: "You help customer service staff with orders. Use the order tools for an order's status, and the documents for policy.",
  allowedTools: ["gateway:orders"],   // the tools of the Gateway target "orders"

  registryTable: fo.useCaseRegistryTable,
});
```

**Key props:**

| Prop | Type | Description |
|---|---|---|
| `allowedTools` | string[] | The Gateway targets whose tools its agent may use: `"gateway:<target name>"`, `["*"]` for every Gateway tool, or `[]` for none (the default). It can't name MCP servers directly: add one to the Gateway as a target ([managed agents and the Gateway](connecting-an-mcp-server.md#managed-agents-and-the-gateway)). Document search is always given |
| `dailyTokenBudget` | number | Its own daily token budget ([cost budgets](cost-budgets.md#setting-a-per-use-case-budget)) |
| `enableContentCheck` | boolean | Check its documents' passages for prompt attacks, and leave out any that fail. Its Gateway tools' results aren't checked ([checking for hidden instructions](documents-and-knowledge-indexes.md#checking-for-hidden-instructions)). Off by default |
| `enableSemanticCache` | boolean | Cache its answers for others who ask the same question. Defaults to `false` |
| `guardrailId` | string | A guardrail of its own, instead of the deployment's |
| `knowledgeIndexName` | string | The index its agent searches. Defaults to `useCaseId` |
| `promptId`, `promptVersion` | string | A Bedrock Prompt Management prompt for its instructions, instead of `systemPrompt`. `promptVersion` defaults to `1` |
| `systemPrompt` | string | Its agent's instructions |

How a managed agent runs, and what it can and can't do, is in [building a `managed-agent` use case](building-agents.md#building-a-managed-agent-use-case).

---

## `MultiAgentPipeline`

Registers a pipeline: a list of use cases that run one after another, each step's answer feeding the next. It creates no AWS resources of its own. Each step must already be registered, and how pipelines run is in [Building use cases — pipelines](building-pipelines.md).

```typescript
new MultiAgentPipeline(this, "ResearchPipeline", {
  useCaseId:     "research-pipeline",
  displayName:   "Research Pipeline",
  description:   "Researches, analyses, and summarises complex topics across three agents",
  allowedGroups: ["*"],
  category:      "Research",

  pipeline: [
    { stepId: "research",     useCaseId: "research-agent",   description: "Find relevant information in the knowledge base" },
    { stepId: "policy-check", useCaseId: "policy-checker",   description: "Identify any policy constraints relevant to the findings" },
    { stepId: "summarise",    useCaseId: "policy-assistant", description: "Write a concise executive summary for the user" },
  ],

  judgeGroundingMode:       "grounded",
  judgeConfidenceThreshold: 3,
  registryTable: fo.useCaseRegistryTable,
});
```

The judge, human review and cache props are the same as on the other constructs ([judge, human review and cache props](#judge-human-review-and-cache-props)), and apply to the pipeline as a whole ([how a pipeline is judged](building-pipelines.md#how-a-pipeline-is-judged)).

**Key props:**

| Prop | Type | Description |
|---|---|---|
| `dailyTokenBudget` | number | Its own daily token budget, for the whole pipeline ([cost budgets](cost-budgets.md#setting-a-per-use-case-budget)) |
| `guardrailId` | string | A guardrail of its own, instead of the deployment's |
| `pipeline` | `PipelineStep[]` | The steps, in the order they run |

Each `PipelineStep`:

| Prop | Type | Description |
|---|---|---|
| `description` | string | Injected as `Your task for this step:` |
| `stepId` | string | Unique step identifier (shown in context headers to later steps) |
| `useCaseId` | string | Must be an already-registered non-pipeline use case |

---

## Judge, human review and cache props

`SimpleRagUseCase`, `StrandsUseCase` and `MultiAgentPipeline` take the same props for the judge, human review and the semantic cache; `ManagedAgentUseCase` takes only `enableSemanticCache`. Leave them out to get the defaults.

| Prop | Type | Default | Description |
|---|---|---|---|
| `enableHitlEscalation` | boolean | `true` | Send answers scored below the confidence threshold to human review ([when an answer goes to human review](judge-and-human-review.md#when-an-answer-goes-to-human-review)) |
| `enableLlmJudge` | boolean | `true` | Have the judge score each answer. Turn it off for agents that use more than their knowledge base ([which settings to use](judge-and-human-review.md#which-settings-to-use)) |
| `enableSemanticCache` | boolean | `true`; `false` on `StrandsUseCase` and `ManagedAgentUseCase` | Answer repeat questions from the [semantic cache](../configuration.md#semantic-cache). An agent's answer that used any tool other than document search, or shaped by the user's long-term memories, is never cached. Turn it off when answers depend on live data the agent gets without a tool |
| `judgeConfidenceThreshold` | number | `3` | The [confidence threshold](judge-and-human-review.md#confidence-thresholds), 1–6: an answer scored below it goes to human review; 6 sends every answer |
| `judgeGroundingMode` | `"grounded"` \| `"coherence"` | `"grounded"` | The [grounding mode](judge-and-human-review.md#grounding-modes): how strictly the judge checks answers |
| `judgePromptId`, `judgePromptVersion` | string | — | A [custom judge prompt](judge-and-human-review.md#per-use-case-judge-prompts) in Bedrock Prompt Management |

`enableLlmJudge`, `enableHitlEscalation` and `enableSemanticCache` can only turn a feature off for the use case: when the deployment has it off, it's off for every use case ([configuration](../configuration.md#quality-and-hitl)).

---

**Next:** once a use case is deployed, change it as in [updating a use case](building-use-cases.md#updating-a-use-case).
