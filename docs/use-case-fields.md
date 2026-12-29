# Use case fields

Every field a use case's registry record can have, the value it takes when it's left out, and which runtimes use it. Use cases are registered and changed through the [use case registry](api-reference.md#use-case-registry) endpoints, in the admin console or with the [CDK constructs](guides/cdk-constructs.md); [Building use cases](guides/building-use-cases.md) explains the settings in context.

---

## Fields

Only `useCaseId`, `runtime` and `allowedGroups` are required, `pipeline` for a pipeline, and `allowedTools` for an agent in the shared Strands container. A setting you leave out uses the deployment's value from [`env.<env>.json`](configuration.md), where there is one. It isn't stored: the use case's record in the registry table has no attribute for it, never `null` or an empty string, and a text setting sent as `""` is refused with `400`. Setting a field to `null` in a `PUT` removes the attribute, so the deployment's value applies again. A use case without `modelId` and `fallbackModelId` follows the deployment's default models in AppConfig (`activeModel` and `fallbackModel`), so changing them there reaches it within about 15 seconds, with no deploy; one with its own keeps them ([changing settings without a deploy](configuration.md#changing-settings-without-a-deploy-appconfig)). If its own model is later taken off `allowedModelIds`, its questions are answered with the deployment's model instead, so it keeps working.

| Field | Type | Default | Description |
|---|---|---|---|
| `active` | boolean | `true` | `PUT` only: `false` deregisters it, like `DELETE` |
| `allowedGroups` | list of group names, or `["*"]` | — | Who may ask it: members of at least one of these groups, or every signed-in caller with `["*"]`, which can't be mixed with groups. Required, so a use case is open only on purpose, and can't be removed. Administrators need one of the groups too. A caller outside them doesn't see it listed, gets `404` fetching it and `403` asking it, and for a pipeline must be allowed on every step as well. Shown only to administrators. |
| `allowedTools` | list of `gateway:<target name>` and `mcp:<server name>` entries, `["*"]` or `[]` | — | `strands` in the shared container and `managed-agent` only: the tools its agent may use. A `managed-agent` use case takes `gateway:` entries only (`["*"]` is every Gateway tool), and without `allowedTools` has none; it uses an MCP server as a Gateway target, so an `mcp:` entry is refused with `400` saying so. `gateway:<target name>` gives every tool of that target of the deployment's AgentCore Gateway, including tools added to it later; `mcp:<server name>` every tool of that server in `mcpServers`. `["*"]` gives every tool the deployment has, now and later, and can't be mixed with names; `[]` none. The knowledge base search is always available. Required for an agent in the shared container, including when a change moves one there, and can't be removed; each name must exist in the deployment. Shown only to administrators. Pipeline steps use their own ([tools per use case](security.md#tools-per-use-case)) |
| `chunkStrategy` | `fixed` \| `semantic` \| `hierarchical` | `defaultChunkStrategy` | How its documents are split when ingested |
| `dailyTokenBudget` | number | no cap | Tokens a day across all the use case's users; `0` means no cap ([cost budgets](guides/cost-budgets.md)) |
| `displayName`, `description`, `category`, `tags` | string, string, string, list | the ID, empty | Shown in UIs and returned by the registry. Chat UIs show the description when a conversation starts |
| `enableContentCheck` | boolean | `false` | Check document passages and tool results for prompt attacks before the model reads them, and leave out any that fail ([checking for hidden instructions](guides/documents-and-knowledge-indexes.md#checking-for-hidden-instructions)) |
| `enableConversationMemory` | boolean | `enableConversationMemory` | Keep the conversation, so follow-up questions make sense |
| `enableHitlEscalation` | boolean | `true` | Send answers scored below the threshold to human review |
| `enableKeywordSearch` | boolean | on when the use case's store is OpenSearch Serverless | Search by keyword as well as by meaning; has no effect on the other stores ([keyword search](guides/documents-and-knowledge-indexes.md#keyword-search)) |
| `enableLlmJudge` | boolean | `true` | Have the judge score each answer ([which settings to use](guides/judge-and-human-review.md#which-settings-to-use)) |
| `enableReranking` | boolean | on when the deployment has `rerankModelId` | Rerank each search's passages before the model reads them ([reranking search results](guides/documents-and-knowledge-indexes.md#reranking-search-results)) |
| `enableSemanticCache` | boolean | `true` | Answer repeat questions from the semantic cache |
| `enableStreaming` | boolean | `false` | `simple-rag` only: stream the answer over the WebSocket as it's written. Has no effect while the judge and human review are both on ([streaming](configuration.md#streaming)) |
| `fallbackModelId` | string | `fallbackModelId` (`fallbackModel` in AppConfig) | The model tried when that one fails, and called first while that one keeps failing. Checked against `allowedModelIds` in the same way |
| `guardrailId` | string | the deployment's guardrail | A different Bedrock guardrail |
| `judgeConfidenceThreshold` | whole number, 1–6 | `judgeConfidenceThreshold` | The lowest score the use case accepts; 6 sends every answer to human review ([confidence thresholds](guides/judge-and-human-review.md#confidence-thresholds)) |
| `judgeGroundingMode` | `grounded` \| `coherence` | `grounded` | How strictly the judge checks answers ([grounding modes](guides/judge-and-human-review.md#grounding-modes)) |
| `judgePromptId`, `judgePromptVersion` | string | —, `"1"` | A [custom judge prompt](guides/judge-and-human-review.md#per-use-case-judge-prompts) |
| `knowledgeIndexName` | string | the `useCaseId` | Where its documents are kept and searched. It can't be one that an active use case with other `allowedGroups` uses ([knowledge indexes](guides/documents-and-knowledge-indexes.md#knowledge-indexes)) |
| `maxConversationTurns` | whole number, 1–50 | `maxConversationTurns` | How many turns of the conversation are kept |
| `maxTokens` | whole number, 1–8192 | `maxTokens` | The most tokens each model call can write |
| `modelId` | string | `bedrockModelId` (`activeModel` in AppConfig) | The model that answers. With `allowedModelIds` set, it must be one of them or the request gets `400`, naming the allowed models |
| `pipeline` | list of `{stepId, useCaseId, description}` | — | `pipeline` only: the steps, in order ([building a pipeline](guides/building-pipelines.md)). Each `useCaseId` must be a registered use case that isn't a pipeline, and each `stepId` unique, or the request gets `400` |
| `promptId`, `promptVersion` | string | —, `"1"` | Instructions from Bedrock Prompt Management instead ([prompt management](guides/prompt-management.md)) |
| `ragTopK` | whole number, 1–50 | `ragTopK` | How many passages each search returns |
| `rerankModelId` | string | `rerankModelId` | The rerank model for its searches, such as `cohere.rerank-v3-5:0`, called in the deployment's `rerankRegion`. It must be one the deployment allows (`allowedRerankModelIds`, or either rerank model the platform knows when that's unset), or the request gets `400`, naming the allowed models; also `400` when the deployment has no `rerankModelId`. A model later taken off the list is replaced by the deployment's ([reranking search results](guides/documents-and-knowledge-indexes.md#reranking-search-results)) |
| `runtime` | `simple-rag` \| `strands` \| `pipeline` \| `managed-agent` | — | How it answers ([choosing a runtime](guides/choosing-a-runtime.md)). `managed-agent` is refused when the deployment has `managedAgentRuntime: false` |
| `similarityThreshold` | number, 0–1 | `similarityThreshold` | How close a question must be to a cached one to use its answer |
| `strandsAgentFunctionName` | string | — | `strands` only: the agent Lambda to run. Its name must start with `<appName>-strands-`, as the platform can't invoke any other, and can end with an alias or version (`:live`). An ARN is refused. Without it, the agent runs in the shared AgentCore container |
| `suggestedQuestions` | list of up to 4 strings, each 1–200 characters | none | Example questions a chat UI offers when a conversation starts |
| `systemPrompt` | string | — | The model's instructions, written inline, up to 20,000 characters |
| `useCaseId` | string | — | The use case's ID, such as `policy-assistant`: 3–63 lowercase letters, numbers or hyphens, starting and ending with a letter or number. Used in requests, as its documents' folder and, by default, as its knowledge index. Can't be changed |
| `userFacing` | boolean | `true` | `false` for a use case people don't ask directly, such as a pipeline step that needs the previous step's answer, or one only another system calls. Apps that let people choose an assistant leave it out; it can still be called by its ID. It doesn't restrict access |
| `vectorStoreBackend` | `s3vectors` \| `opensearch` \| `bedrock-kb` | the deployment's | A different backend for this use case, one the deployment created ([letting use cases choose](guides/choosing-a-vector-store.md#letting-use-cases-choose)) |

`enableKeywordSearch`, `enableLlmJudge`, `enableHitlEscalation`, `enableReranking` and `enableSemanticCache` can only turn a feature off for the use case: when the deployment has it off, or for `enableReranking` has no `rerankModelId`, it's off for every use case, and `enableKeywordSearch` is off for any use case whose store isn't OpenSearch Serverless.

## Which runtimes use each setting

`allowedGroups`, the judge, human review, cache, conversation and budget settings, `suggestedQuestions` and `userFacing` work the same for every runtime. The rest depend on the runtime:

| Setting | `simple-rag` | `strands` in the shared container | `strands` in its own Lambda | `managed-agent` | `pipeline` |
|---|---|---|---|---|---|
| `allowedTools` | No | Yes | No: its tools are in its code | Yes, `gateway:` entries and `["*"]` only | No: each step uses its own |
| `enableContentCheck` | Yes | Yes, for passages and tool results | Passed to it; used if its code does | Passages only, not its Gateway tools' results | No: each step uses its own |
| `enableStreaming` | Yes | No: answers arrive whole | No | No | No |
| `knowledgeIndexName`, `vectorStoreBackend`, `chunkStrategy`, `enableKeywordSearch`, `enableReranking`, `rerankModelId` | Yes | Yes, in its search tool | Passed to it; used if its code does | Yes, in its search tool | No: each step uses its own |
| `modelId`, `fallbackModelId`, `maxTokens`, `guardrailId`, `ragTopK` | Yes | Yes | Passed to it; used if its code does | Yes | No: each step uses its own |
| `systemPrompt`, `promptId`, `promptVersion` | Yes | Yes | Passed to it; used if its code does | Yes | No: each step uses its own |
