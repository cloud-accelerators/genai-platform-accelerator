# Building use cases and agents

This guide covers everything from choosing the right runtime to building, deploying and updating your use cases and agents. For config values referenced here, see [docs/configuration.md](../configuration.md).

---

## Three ways to register a use case

| Approach | When to use |
|---|---|
| **Admin console** (the HITL and Admin Portal, the example app in `src/frontend/hitl-review`: Use cases tab) | Trying settings by hand: a form with every setting, the deployment's defaults shown, and drop-downs for models, guardrails, prompts and agent Lambdas ([example frontends](example-frontends.md)) |
| **CDK construct** | Infrastructure-as-code, version-controlled config, deploy-time registration, production use cases |
| **REST API** (`POST /registry`) | Quick iteration, runtime updates, registering agents built outside CDK |

All three write to the same DynamoDB registry table and are interchangeable. Through the API or the console, only administrators (`adminGroups`) can register or change a use case. The CDK constructs also create the agent's Strands Lambda for you — the REST API assumes the underlying AWS resources already exist. Every field a use case can have is listed in the [API reference](../api-reference.md#use-case-registry).

---

## Choosing a runtime

See [Choosing a runtime](choosing-a-runtime.md) for the full comparison table, decision flowchart, and per-runtime detail. The sections below cover the practical steps for building each type of use case.

**Choosing a model:** by default all use cases share the platform `bedrockModelId` and its `fallbackModelId`, read from AppConfig, so changing them there moves every use case that hasn't chosen its own, with no deploy. You can override them per use case with the `modelId` and `fallbackModelId` registry fields, or in the admin console by unticking **Use the default models**; setting them back to `null`, or ticking the box, returns the use case to the deployment's models. When the deployment sets `allowedModelIds`, a use case can only choose from those models ([configuration](../configuration.md#models)). For Bedrock to send each prompt to the cheaper or the stronger of two models, a `simple-rag` use case's `modelId` can be one of the deployment's prompt routers (`promptRouters`), as `prompt-router:<name>`. Routing is chosen per use case only, never as the deployment's `bedrockModelId` or as any fallback or judge model, and a use case whose router is removed keeps answering with another model. See [Intelligent Prompt Routing](intelligent-prompt-routing.md).

---

## Use case naming and identity

Every use case has a `useCaseId`: a short ID such as `policy-assistant`, made of 3–63 lowercase letters, numbers or hyphens, starting and ending with a letter or number. It's used in requests (`/query?useCaseId=policy-assistant`), as its documents' folder in S3 and, unless you set `knowledgeIndexName`, as its knowledge index. It can't be changed, and the registry and the CDK constructs reject an ID that doesn't follow the rule:

```json
{
  "useCaseId": "policy-assistant",
  "displayName": "HR Policy Assistant",
  "description": "Answers questions about HR policies, annual leave, and employee benefits",
  "category": "HR",
  "tags": ["hr", "policies", "benefits"]
}
```

- `useCaseId` — never changes; used in API calls, code references, and S3 document prefixes
- `displayName` — shown in the example chat UI's list of use cases; can be updated freely
- `category` — a grouping label you choose, such as HR or Finance; stored and returned by the registry, but nothing in the platform uses it yet
- `tags` — free-form; used for filtering in the registry list endpoint

### Who can ask it

Every use case says who may ask it in `allowedGroups`, and it's required, so a use case is open only when you say so:

| `allowedGroups` | Who may ask it |
|---|---|
| `["*"]` | Everyone signed in |
| `["hr-staff", "hr-managers"]` | Members of at least one of the groups |

Anyone else doesn't see the use case listed and is refused if they ask it, before any work is done on the question, so not even a cached answer reaches them. Administrators aren't let in by their role: to try a use case limited to `hr-staff`, add yourself to `hr-staff`. A pipeline also checks every step, so to ask it, a caller needs access to the pipeline and to each use case it runs. The groups are Cognito groups, or your identity provider's groups or app roles with `oidc` ([creating them](../runbooks/managing-users.md#groups-for-use-case-access)). In the admin console, it's the **Access** section of the form. An agent in the shared Strands container also says which tools it may use, in `allowedTools` ([MCP tools](#building-a-strands-use-case)); in the console, **Tools** in the **Agent** section.

### Knowledge indexes

A use case's documents are kept in a knowledge index, named by its `knowledgeIndexName`. If you don't set one, the index is named after the `useCaseId`, whether you register through `POST /registry` or a CDK construct. Each use case therefore has its own index and never sees another use case's documents.

The same index is used throughout:

- **Ingestion.** A document uploaded to `documents/<useCaseId>/` goes into that use case's index. If the use case isn't registered yet, it goes into an index named after the folder, which is the one the use case gets when it's registered without a `knowledgeIndexName`.
- **Retrieval.** How a use case uses its documents depends on its runtime:
  - `simple-rag` searches the index for every question and answers from what it finds.
  - A `strands` agent in the shared container has a `search_knowledge_base` tool that searches it. The agent decides when to call it, so it may answer without searching ([the standard agent](../architecture/agentcore.md#the-standard-agent)).
  - A `strands` agent in its own Lambda searches it only if its code does; the platform passes it the index name and backend.
  - A `managed-agent` has a `search_documents` tool that searches it, and, like a `strands` agent, decides when to call it. Every passage it finds comes back in the answer's sources ([building a `managed-agent` use case](#building-a-managed-agent-use-case)).
  - A `pipeline` has no documents of its own. Each step is a registered use case and searches its own index as its runtime does, so give each step the documents it needs.
- **Judge grounding.** With `judgeGroundingSource: "bedrock-kb"`, the judge searches only this index ([how the judge chooses its grounding](../configuration.md#judge-grounding-source)).
- **Corrections.** Answers corrected in human review are written back to it.

What an index is depends on the use case's [vector store backend](choosing-a-vector-store.md):

| Backend | What the index is | How it's created |
|---|---|---|
| `bedrock-kb` | A label, not a separate index. Every use case shares one Knowledge Base, and each document's `.metadata.json` file records its `indexName` | Ingestion writes the metadata file; searches filter on it |
| `opensearch` | An index in the deployment's OpenSearch Serverless collection | On the first document, with a kNN mapping sized to `embeddingModelId` |
| `s3vectors` | An index in the deployment's S3 Vectors bucket | On the first document, sized to `embeddingModelId` |

Index names must be 3–63 lowercase letters, numbers, hyphens or dots, and start and end with a letter or number. The registry rejects other names. Every valid `useCaseId` is also a valid index name.

**Sharing an index.** Give two use cases the same `knowledgeIndexName` (and the same backend) and they search the same documents, including each other's reviewed answers. That's what you want for a staging copy of a use case ([testing a prompt version](#testing-a-prompt-version-before-promoting)), or two ways of answering from the same documents; otherwise keep them separate. What sharing means:

- **Documents belong to the folder they're uploaded to,** not to the index. A file uploaded to either use case's `documents/<useCaseId>/` (its Documents page) goes into the shared index, where every use case on it can find it, but stays that use case's: it moves with that use case to another index and is deleted with it. Each use case's Documents page in the admin console lists only its own folder, with a **Shared index** tag by its name and a note naming the other use cases on its index.
- **Every use case on the index can find every document in it,** so use cases can share one only if their `allowedGroups` are exactly the same (the order doesn't matter). Otherwise, one use case's callers could read documents meant for the other's. The registry refuses a new use case or a change that would break this. Only active use cases count, as a deregistered one can't be asked.
- **To change the groups of use cases that share an index,** deregister all but one, change that one's `allowedGroups`, then turn each of the others back on with the new groups in the same change: `PUT /registry/{useCaseId}` with `{"active": true, "allowedGroups": ["new-group"]}`. Nothing is moved or ingested again. The deregistered ones can't be asked in the meantime.
- **The CDK constructs apply the same rules when the stacks are synthesised,** to the use cases in the app: `cdk synth` fails if one shares an index with another that different groups may ask. Synthesis can't see use cases registered through the API, so a stack's use case and one added in the admin console can still break the rule. The [daily check](#knowledge-indexes) emails the alert topic about any active use case that breaks it, including one registered before the rule.
- **Everything else stays per use case:** prompt, model, guardrail, budgets, cache, conversations, access and the judge's threshold.
- **Deleting one use case for good takes its documents with it,** so the others stop finding them; the index is kept for them. The admin console names the use cases affected before you confirm, and `GET /registry` lists them for each use case as `indexSharedWith`. The index goes when the last use case on it is deleted.

**Changing a use case's index.** Saving a new `knowledgeIndexName` or `vectorStoreBackend` for a registered use case moves its documents, in the background, usually within a few minutes:

1. Its old index is deleted if no other use case uses it; otherwise only its own documents' passages and reviewed answers are taken out of it.
2. Every file in its folder is sent to ingestion again, and indexed in the new index.
3. Its reviewed answers (approved, and not taken out of use) are written to the new index again.

Only the use case's **own** documents move: the files in its own folder, listed on its Documents page. Documents other use cases uploaded to a shared index stay there with them. So a use case that searched another use case's documents and has none of its own, like the example HR Quick Answers, gets an empty index when it moves to its own: upload its documents on its Documents page afterwards. There's no separate "clean index" choice, because a use case's index always holds its own folder's documents; to start a use case afresh, delete its documents. In the admin console, **Index name** offers **Own index**, with how many documents of its own it has ("no documents yet" when none), and each other use case's index on the same vector store, by name. A name of your own can only be set through the API (`PUT /registry/{useCaseId}` with `knowledgeIndexName`), so a typo in the console can't create a new, empty index.

**A golden dataset doesn't move with the index.** It belongs to the use case (`eval/<useCaseId>/`), and the nightly evaluation asks its questions of whatever index the use case searches now. After a change of index, the questions may be about documents the use case no longer finds, so its scores drop and the evaluation alert emails you: upload its documents, or update the dataset, before the next nightly run. The console says so when the use case has a dataset. Use cases sharing an index don't share a dataset either: to evaluate two of them on the same questions, download one's dataset and upload it to the other.

Until ingestion finishes, the use case finds fewer documents than before. Moving to or from the Bedrock Knowledge Base works the same way: within the Knowledge Base, re-ingestion relabels each document; out of it, its metadata files are deleted and the Knowledge Base synced. A move that fails trips the `<appName>-knowledge-index-errors` alarm. Saving the same setting again doesn't start another, since nothing changed: [Knowledge Indexes](../runbooks/knowledge-indexes.md#a-move-failed-or-didnt-finish) has how to find the error and run the move again.

Set these once per terminal, from the repository root in the virtual environment. They give the commands below your deployment's Region and the names of its stacks and resources (`dev` is the environment; use yours):

```bash
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py dev --shell)"
```

**Indexes no use case uses.** Every day the `<appName>-knowledge-index` Lambda lists the indexes in the deployment's S3 Vectors bucket and OpenSearch Serverless collection and emails the alert topic about any that no registered use case uses, with the command to delete each (the `<appName>-orphaned-indexes` alarm fires too). They come from documents uploaded to a folder no use case is registered for, a deletion that failed, or an index changed before moves existed. Their passages stay searchable by any use case set to that index name, so register the use case, point a use case at it, or delete it: [Knowledge Indexes](../runbooks/knowledge-indexes.md#orphaned-indexes) has the steps. The default index and the Knowledge Base's own index are never reported. To check now, without emailing:

```bash
aws lambda invoke --function-name ${APP}-knowledge-index \
  --payload '{"checkOrphans": true, "notify": false}' --cli-binary-format raw-in-base64-out orphans.json
```

**Documents outside a use case's folder** aren't indexed. A file uploaded straight into `documents/` belongs to no use case, so no one could be allowed to read it: ingestion records it as `SKIPPED`, with a message saying to upload it to `documents/<useCaseId>/`.

### Keyword search

A search finds passages by meaning, so a question about an exact product code, policy number or name can miss the passage that holds it: to a search by meaning, one policy number looks much like another. On OpenSearch Serverless, each search also looks for the question's words in the passages (BM25), and the two lists are merged by how high each passage comes in each, so a passage that holds the exact term comes near the top. It's on for every use case whose store is OpenSearch Serverless, with nothing to set, and works for every runtime's searches and the nightly evaluation's. Each passage's `score` in the answer's chunks is then its merged score, a small number that only says which passage ranked higher, unless reranking replaces it ([how keyword search and reranking work together](#how-keyword-search-and-reranking-work-together)).

S3 Vectors and the Knowledge Base the platform creates search by meaning only: they store vectors and nothing a keyword search could read. If a use case's questions depend on exact names, codes or IDs, put the deployment on OpenSearch Serverless ([choosing a vector store](choosing-a-vector-store.md)).

**Turning it off for a use case.** Untick **Keyword search** in the admin console's Knowledge Base section, or save `"enableKeywordSearch": false`. The checkbox shows only for a use case on OpenSearch Serverless. Turn it off when questions come in everyday words and the documents use the same words for different things, so matching words finds the wrong passages, or to compare a use case's evaluation scores with it on and off.

### Reranking search results

A search finds the passages whose meaning is closest to the question, and the closest aren't always the most useful. With `rerankModelId` set for the deployment, each search fetches four times the use case's `ragTopK` passages, a Bedrock rerank model reorders them by how well each answers the question, and only the best `ragTopK` reach the model. Every runtime's searches are reranked, on every backend, and so are the nightly evaluation's. Each passage's `score` in the answer's chunks is then the rerank model's score, from 0 to 1, not the search's.

Reranking can't find a passage the search didn't return: on S3 Vectors and the Knowledge Base the platform creates, a search by an exact code or name can still miss ([keyword search](#keyword-search)). On OpenSearch Serverless, it reranks the passages the searches by meaning and by keyword found together.

**Choosing a use case's rerank model.** Choose one in **Rerank model** in the admin console's Knowledge Base section, or save `"rerankModelId": "cohere.rerank-v3-5:0"`. Left empty, the use case uses the deployment's `rerankModelId`. The drop-down offers only the rerank models the deployment allows, `allowedRerankModelIds`, or either model the platform knows when that's unset, and the registry refuses any other. Every use case calls its model in the deployment's `rerankRegion`. Cohere Rerank 3.5 needs enabling once for the account by an admin before it works ([first-time model access](../runbooks/bedrock-model-access.md#first-time-model-access)). If a use case's model is later taken off the list, its searches are reranked with the deployment's model instead, and the daily model check emails its name. Choose another model when the use case's documents are in a language one model ranks better, or to pay less per question ([running costs](../running-costs.md)).

**Turning it off for a use case.** Untick **Reranking** in the admin console's Knowledge Base section, or save `"enableReranking": false`. The checkbox shows only when the deployment has a rerank model, and a use case can't turn reranking on without one. Turn it off when:

- the documents are short answers, such as an FAQ, that the search already ranks well
- every answer must be as fast as possible: reranking adds a call to `rerankRegion` to each search
- the use case's data mustn't leave the deployment's Region, and `rerankRegion` is another one

If a rerank call fails, that search's passages keep their search order and the question is still answered; `<appName>-rerank-failures` alarms when it keeps happening ([Reranking failed](../runbooks/alarm-triage.md#reranking-failed)).

### How keyword search and reranking work together

What a search does depends on the use case's store and its two settings. Reranking works the same way on every store; keyword search runs only on OpenSearch Serverless. Passages are always put in an order, and what changes is what decides it:

| Store | Keyword search | Reranking | What each search does | Suits |
|---|---|---|---|---|
| Bedrock Knowledge Base | Not available (1) | Off | Asks the Knowledge Base for `ragTopK` passages, by meaning, and keeps them in its order | Short answers, such as an FAQ, that the search already ranks well, where every answer must be fast |
| Bedrock Knowledge Base | Not available (1) | On | Asks the Knowledge Base for four times `ragTopK` passages (at most 100), then the rerank model reorders them and keeps the best `ragTopK` | Most use cases on a Knowledge Base |
| OpenSearch Serverless | Off | Off | Searches by meaning only, and keeps the best `ragTopK` in the order the search found them | Short answers that the search already ranks well, where every answer must be fast |
| OpenSearch Serverless | Off | On | Searches by meaning for four times `ragTopK` passages (at most 100), then the rerank model reorders them by how well each answers the question and keeps the best `ragTopK`, each scored by the rerank model from 0 to 1. Reranking can only reorder what the search found: a passage holding an exact code that the search by meaning missed stays missed | Questions in everyday words over documents that use the same words for different things, where matching words would find the wrong passages |
| OpenSearch Serverless | On | Off | Searches by meaning and by keyword, `ragTopK` passages each, and merges the two lists by rank: a passage near the top of both comes first. The best `ragTopK` of the merged list are kept | Questions about exact names, codes or IDs, where no data may leave the deployment's Region or every answer must be fast |
| OpenSearch Serverless | On | On | Searches by meaning and by keyword, four times `ragTopK` passages each (at most 100), merges the two lists, then the rerank model reorders the merged list and keeps the best `ragTopK` | Most use cases on OpenSearch Serverless, and any whose questions name exact names, codes or IDs |
| S3 Vectors | Not available | Off | Searches by meaning only, and keeps the best `ragTopK` in the order the search found them | Short answers that the search already ranks well, where every answer must be fast |
| S3 Vectors | Not available | On | Searches by meaning for four times `ragTopK` passages (at most 100), then the rerank model reorders them and keeps the best `ragTopK`. A passage holding an exact code that the search missed stays missed | Most use cases on S3 Vectors |

1. The Knowledge Base the platform creates keeps its vectors in S3 Vectors, so it searches by meaning only. A Knowledge Base of your own, passed in with `bedrockKnowledgeBaseId`, searches however Bedrock chooses for its vector store: one in OpenSearch Serverless with a filterable text field may search by keyword too, but the platform doesn't ask it to, and `enableKeywordSearch` doesn't change it.

If a rerank call fails, the question is still answered with the first `ragTopK` passages in their search order: the store's own order, or the merged order when keyword search is on.

The merge uses only each passage's place in each list, so it costs nothing and adds no model call, but it doesn't read the passages. The rerank model reads each passage against the question, so it orders them better, at the cost of a call to `rerankRegion`. Reranking is available only when the deployment has a `rerankModelId`; without one, every row with reranking on behaves as its row with reranking off.

---

## Building a `simple-rag` use case

**1. Prepare your documents**

```bash
eval "$(python src/scripts/accelerator_config.py dev --shell)"
aws s3 cp ./hr-docs/ \
  s3://${APP}-knowledge-${ACCOUNT}-${REGION}/documents/policy-assistant/ \
  --recursive
```

The ingestion Lambda triggers automatically on upload — it chunks, embeds (Titan Embed Text v2), and indexes into the configured vector store.

<a id="document-types"></a>The file types a use case's documents can have depend on its vector store. With OpenSearch Serverless or S3 Vectors, the ingestion Lambda reads them; with a Bedrock Knowledge Base, Bedrock reads them itself:

| Type | OpenSearch Serverless or S3 Vectors | Bedrock Knowledge Base |
|---|---|---|
| CSV (`.csv`) | One line per row, with each value labelled by its column, so the first row must hold the column names. Values are separated by commas | Read |
| Excel (`.xls`, `.xlsx`) | Not read: save the sheet as CSV | Read |
| HTML (`.htm`) | As `.html` | Not read: rename it `.html` |
| HTML (`.html`) | The page's readable text, without its scripts and styles | Read |
| Older Word (`.doc`) | Not read: save it as `.docx` | Read |
| PDF (`.pdf`) | Each page's text layer. A page with almost no text, such as a scan, is read with Amazon Textract, so a scanned PDF of any length works, and so does a scanned page in a digital PDF | Read |
| Text and Markdown (`.txt`, `.md`) | As UTF-8 text | Read |
| Word (`.docx`) | Its paragraphs | Read |

The admin console's **Upload** offers only the types the use case's vector store reads, and the documents API refuses any other, as it does a file over 50 MB. A file of another type copied straight to the bucket fails to ingest, with `Unsupported file type`. A document too short to split, such as a single sentence, is kept as one passage; a document with no text at all gives none, and shows 0 chunks. For the `bedrock-kb` backend, ingestion starts a Knowledge Base sync instead of indexing the file itself. Check ingestion status in the `<appName>-ingestion` DynamoDB table or use `/troubleshoot-ingestion`.

**2. Write your system prompt**

For RAG-only use cases, explicitly constrain the model to the documents:

```
You are a trusted HR assistant for Acme Corp.
Answer questions only using the provided HR policy documents.
If the answer is not in the documents, say clearly "I don't have that information in the current policy documents."
Always cite the source document for every claim you make.
Do not speculate, infer, or use general knowledge — only what is in the provided sources.
```

Write it as if users can read it: a user can talk the model into repeating its instructions. Keep secrets, internal names and rules users mustn't see out of it, and enforce a rule that matters in code, not in the prompt.

**3. Choose a prompt storage approach**

| Approach | When to use |
|---|---|
| Bedrock Prompt Management (`promptId`) | Production use cases — versioned, variable substitution, update without code deploy |
| Inline `systemPrompt` in registry | Simple prompts, getting started, no versioning needed |

**4. Register the use case**

```bash
curl -X POST https://{API_ENDPOINT}/registry \
  -H "Authorization: Bearer {TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{
    "useCaseId": "policy-assistant",
    "displayName": "HR Policy Assistant",
    "description": "Answers questions about HR policies and annual leave",
    "category": "HR",
    "runtime": "simple-rag",
    "allowedGroups": ["hr-staff"],
    "knowledgeIndexName": "policy-assistant",
    "promptId": "ABCD1234EFGH",
    "promptVersion": "1",
    "judgeConfidenceThreshold": 4,
    "judgeGroundingMode": "grounded",
    "enableSemanticCache": true,
    "dailyTokenBudget": 500000
  }'
```

---

## Building a `strands` use case

Use `strands` when the use case needs tools or multi-step reasoning — web research, multi-source aggregation, code execution, or custom business logic.

**1. Choose where the agent runs**

Each `strands` use case runs in one of two places, chosen by its registry record:

| Mode | How to choose it | When to use |
|---|---|---|
| **Its own agent Lambda** | Set `strandsAgentFunctionName` to the Lambda, whose name must start with `<appName>-strands-` (the `StrandsUseCase` construct does both) | Agents with their own tools and prompt in code, short-running (<15 min) |
| **Shared AgentCore Runtime container** (the [standard agent](../architecture/agentcore.md#the-standard-agent)) | Leave `strandsAgentFunctionName` out (`StrandsUseCase` without `handlerPath`) | Long-running agents, AgentCore Memory, MCP and AgentCore Gateway tools, no code |

To change the shared container's code, edit `src/services/runtimes/strands` and deploy the Orchestration stack: `cdk deploy` builds the new image and updates the Runtime to it. [AgentCore Container Deployment](../runbooks/agentcore-container-deployment.md) covers testing the image locally and rolling back.

**2. For an agent Lambda, write it**

Write a Lambda that takes the request and returns the result below, in a folder of its own such as `src/services/use-cases/<your-use-case>/`. A typical agent searches its use case's index through the `inbound-rag` Lambda, applies the guardrail it's given and reports its token usage. Deploy it with the [`StrandsUseCase`](#strandsusecase) construct, which creates the Lambda and registers the use case.

**Handler contract:** the Lambda receives the query, `userId`, `useCaseId`, `useCaseConfig` (the registry record, including `knowledgeIndexName`), `activeModel`, `resolvedSystemPrompt`, `conversationHistory` (the session's earlier turns; pass `history_messages(event["conversationHistory"])` from the shared utils as the agent's `messages` so follow-up questions keep their context), `context.guardrailId` (when there is one, also pass `guarded=True` to `history_messages()` and ask the agent `user_content(query, True)`, so the guardrail checks every user message but not the agent's earlier replies, which it could block as attacks; and create the agent with `callback_handler=None`, or Strands prints its answers to the Lambda's log) and `callerAssertion` (who the caller is, signed by the platform; if the agent calls a Gateway, send it on each call as the baggage entry `caller_baggage(event["callerAssertion"])` from the shared utils, so tools that act for the user know who they are: [tools that act for the signed-in user](../architecture/agentcore.md#tools-that-act-for-the-signed-in-user)), and must return:
```python
{
  "answer":              str,
  "sources":             list[str],
  "chunks":              list[{"text": str, "source": str}],  # what the judge checks in grounded mode
  "steps":               list[{"tool": str, "input": dict}],  # every tool call; tool_steps() in the shared utils builds it
  "inputTokens":         int,     # counted against cost budgets
  "outputTokens":        int,
  "guardrailIntervened": bool,    # True when the answer is the guardrail's blocked message
}
```

If the run fails, return `"error"` with an empty answer. Include `inputTokens` and `outputTokens` as well, so what it used still counts towards the budgets.

**Set a turn limit.** The platform can't limit an agent Lambda's turns: `strandsMaxTurns` only applies to the shared container. With Strands, pass a limit when you call the agent, such as `agent(prompt, limits={"turns": 20})`. A turn is one model call and any tools it asks for. At the limit, Strands returns what it has so far instead of raising an error, so return an error when `response.stop_reason == "limit_turns"`. If a tool may already have made a change, don't run the agent again. The [research assistant example](../../src/services/use-cases/research-assistant/src/handler.py), which only searches documents, sets a limit and counts failed runs.

Build `steps` from the messages the agent added while answering, `tool_steps(agent.messages[len(history):])`. The platform caches an answer only when nothing but document search ran (`search_knowledge_base` or `search_documents`), and an answer without `steps` isn't cached, because any tool could have run.

**3. Keep answers to the knowledge base, if they must be**

- Don't give the agent web search or other tools that bring in outside facts
- Keep the grounding mode `grounded` (`judgeGroundingMode: "grounded"`): an answer with no documents behind it scores 1 and goes to human review
- Add to the agent's instructions: `You MUST use only the knowledge base to answer questions.`

Otherwise, turn the judge off or use `coherence` ([which settings to use](#which-settings-to-use)).

**4. MCP tools (shared AgentCore container only)**

Two sources of tools, set in `env.<env>.json`:

- **`mcpServers[]`** — direct connections to MCP servers, with keys from Secrets Manager; adding or changing a server needs a CDK redeploy, while tools a server adds reach agents within 5 minutes ([connecting an MCP server](connecting-an-mcp-server.md))
- **AgentCore Gateway** (`agentcoreGatewayId`) — your APIs and MCP servers as tools at one endpoint, signed in with the runtime's role; tools change in the Gateway with no CDK deploy. The two are used together ([using a Gateway](../architecture/agentcore.md#using-a-gateway)).

Each agent gets only the tools its `allowedTools` names, and it's required for an agent in the shared container: `"gateway:<target name>"` for all of a Gateway target's tools, `"mcp:<server name>"` for a server in `mcpServers`, `["*"]` for every tool, or `[]` for none. The knowledge base search is always available. The admin console lists the deployment's targets and servers to choose from ([tools per use case](../security.md#tools-per-use-case)).

**5. Register the use case**

```bash
curl -X POST https://{API_ENDPOINT}/registry \
  -H "Authorization: Bearer {TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{
    "useCaseId": "research-agent",
    "displayName": "Research Assistant",
    "category": "Research",
    "runtime": "strands",
    "allowedGroups": ["*"],
    "allowedTools": [],
    "judgeGroundingMode": "grounded",
    "judgeConfidenceThreshold": 3,
    "enableSemanticCache": false
  }'
```

---

## Building a `managed-agent` use case

A `managed-agent` use case is an agent defined only by its settings, run on the deployment's AgentCore Harness ([choosing a runtime](choosing-a-runtime.md#managed-agent)). It needs `managedAgentRuntime` on, which is the default ([configuration](../configuration.md#managed-agent-runtime)). Give it instructions and the documents it searches. It can also use the tools of the deployment's [AgentCore Gateway](../architecture/agentcore.md#agentcore-gateway) targets its `allowedTools` names, `"gateway:<target name>"`, or `["*"]` for every Gateway tool; left out or empty, it has document search only. MCP servers (`mcp:`) aren't supported on this runtime yet:

```bash
curl -X POST https://{API_ENDPOINT}/registry \
  -H "Authorization: Bearer {TOKEN}" -H "Content-Type: application/json" \
  -d '{
    "useCaseId": "policy-agent",
    "runtime": "managed-agent",
    "allowedGroups": ["*"],
    "knowledgeIndexName": "policy-assistant",
    "enableLlmJudge": false,
    "systemPrompt": "Search the documents before answering, answer only from what they return, and cite them."
  }'
```

The harness calls a Gateway tool itself, signed in with its own role, so the Gateway must use IAM inbound authorization, as for the shared Strands container. The model sees a target's tools as `<target>___<tool>`, so instructions can name a tool by its own name, such as `get_order_status`.

Upload its documents to `documents/{useCaseId}/` as for any use case, or point `knowledgeIndexName` at another use case's index, as above. Answers come back asynchronously (`202`, then WebSocket push or polling), with the passages its search returned as `sources`. In the admin console, choose **managed-agent** as the runtime in the Use cases tab.

In CDK, use the `ManagedAgentUseCase` construct ([below](#managedagentusecase)).

---

## Agents that act

An agent whose tools change something, such as booking, cancelling or deleting, needs more care than one that only answers. The model follows its instructions most of the time, not every time, and the same question can take a different path on each run.

**What the platform does for you:**

- Tools learn who the user is only from the platform's signed caller assertion, never from the conversation ([tools that act for the signed-in user](../architecture/agentcore.md#tools-that-act-for-the-signed-in-user))
- An answer that used any tool other than document search isn't cached
- In the shared AgentCore container, a run that fails after a tool acted isn't tried again on the fallback model, and `strandsMaxTurns` stops an agent that keeps calling tools

**What it doesn't:** an agent's earlier turns reach it as text only, the questions and its answers. The results its tools returned aren't kept, so an ID or price the agent looked up in one turn is gone by the next unless its answer included it.

**Design rules.** These are guidance for whoever builds the use case and its tools. The platform doesn't check or enforce them, so following them is up to you:

1. **Enforce rules in the tool, not the prompt.** Limits, prices and whose records can be changed belong in the tool's code. An instruction such as "ask before booking" is only as reliable as the model following it.
2. **Treat a tool's arguments as untrusted.** The model writes them, and text in a document or another tool's result can steer it. Check each value as you would a form field, use parameterised queries, and never build a shell command, SQL statement or URL from one.
3. **Prepare, then confirm.** Split an action into two tools: one that works out what it will do, stores it for the user for a few minutes and returns a summary without changing anything, and one that carries out the stored action. The user confirms the summary, and the second tool does exactly that, needing nothing from earlier turns.
4. **Put in the answer what the next turn needs.** Where an action can't be split, the agent's answer must hold every detail the next turn will act on, since its tool results won't be there.
5. **Log each tool call.** Log the tool's name and the arguments that can't hold personal details. Without it, you can't tell what an agent did from its answers alone.
6. **Test over several runs.** One passing run proves little. Run the system tests for a multi-turn flow several times in a row before trusting a change ([testing guide](testing.md)).
7. **Trust an MCP server as you would code you run.** Its replies go straight to the model, and it sees every argument the agent sends it. Connect only servers you'd accept as a dependency, and pin the version where the server offers one.

---

## Building a `pipeline` use case

A pipeline chains multiple use cases sequentially. Each step receives the original query plus the accumulated output from previous steps as context.

**How context flows between steps:**

```
Step 1 (research-agent)
  Input:  original query
  Output: factual background

Step 2 (policy-checker)
  Input:  original query
          --- Context from previous steps ---
          [research: Find relevant background facts]
          <Step 1 answer>
          ---
          Your task for this step: Check findings against current policies

Step 3 (summariser)
  Input:  original query
          --- Context from previous steps ---
          [research: ...]   <Step 1 answer>
          [policy-check: ...] <Step 2 answer>
          ---
          Your task for this step: Write the executive summary
```

A `simple-rag` step also searches its own knowledge index. A step with nothing in its index, such as a formatting step, gets only the earlier steps' context, so it works from their output rather than being told no documents were found.

**How a pipeline is judged.** The judge runs once, after the last step, and decides whether the pipeline's answer can be delivered:

- **Whose settings apply.** The pipeline's own, within the deployment's master switches: `enableLlmJudge`, `judgeGroundingMode`, `judgeConfidenceThreshold`, `enableHitlEscalation` and `enableSemanticCache` come from the pipeline use case. Each step otherwise runs with its own settings, as when it's asked directly: its instructions, documents, model, fallback model, answer length, guardrail and passages retrieved, with the deployment's values for any it doesn't set. So a step behaves the same inside a pipeline as on its own, and its guardrail always applies. Only its judge, human review, cache, conversation and budget settings are ignored inside a pipeline.
- **What it reads.** The user's original question and the last step's answer. It doesn't see the earlier steps' answers.
- **What it checks the answer against.** The chunks every step retrieved for this request, combined into one list, with nothing to say which step found which. A `simple-rag` step adds the chunks its search returned (`ragTopK`, not its whole index). A `strands` or `managed-agent` step adds only what its document search returned, not the output of its other tools, and a step that searched nothing adds nothing.

So in `grounded` mode the judge asks: *is the last answer supported by the documents any step retrieved, and does it address the question?* That works for a pipeline whose steps answer from documents. It doesn't work once a step is an agent that uses anything else: facts from its other tools aren't in any chunk, so a correct answer is scored as unsupported and sent to human review, and a mistake in a middle step can't be traced, since the judge never sees that step's answer. [Which settings to use](#which-settings-to-use) gives the settings for each kind of pipeline. With [Knowledge Base grounding](../configuration.md#judge-grounding-source), what the judge checks a pipeline's answer against is different again; the table there covers pipelines.

**Constraints:**
- Nested pipelines are not allowed
- Each step must be an existing registered use case with runtime `simple-rag`, `strands` or `managed-agent`, checked when the pipeline is registered or its steps change: a step that isn't registered, or is itself a pipeline, is refused with `400`. A step deregistered later fails the pipeline when it's next asked
- Each step needs a `stepId`, unique in the pipeline, and a `useCaseId`
- A `strands` step runs where its use case does: in its own agent Lambda when it has `strandsAgentFunctionName`, otherwise in the shared AgentCore container
- Pipelines always run asynchronously via Step Functions

### CDK construct: `MultiAgentPipeline`

```typescript
import { MultiAgentPipeline } from "../constructs";

new MultiAgentPipeline(this, "ResearchPipeline", {
  useCaseId:   "research-pipeline",
  displayName: "Research Pipeline",
  description: "Researches, analyses, and summarises complex topics across three agents",
  allowedGroups: ["*"],
  category:    "Research",

  pipeline: [
    { stepId: "research",     useCaseId: "research-agent", description: "Find relevant information in the knowledge base" },
    { stepId: "policy-check", useCaseId: "policy-checker",     description: "Identify any policy constraints relevant to the findings" },
    { stepId: "summarise",    useCaseId: "policy-assistant",        description: "Write a concise executive summary for the user" },
  ],

  judgeGroundingMode:       "grounded",
  judgeConfidenceThreshold: 3,
  registryTable: fo.useCaseRegistryTable,
});
```

The judge, human review and cache props are the same as on the other constructs ([judge, human review and cache props](#judge-human-review-and-cache-props)), and apply to the pipeline as a whole ([how a pipeline is judged](#building-a-pipeline-use-case)).

`PipelineStep` props:

| Prop | Type | Description |
|---|---|---|
| `description` | string | Injected as `Your task for this step:` |
| `stepId` | string | Unique step identifier (shown in context headers to later steps) |
| `useCaseId` | string | Must be an already-registered non-pipeline use case |

### REST API registration

```bash
curl -X POST https://{API_ENDPOINT}/registry \
  -H "Authorization: Bearer {TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{
    "useCaseId": "research-pipeline",
    "displayName": "Research Pipeline",
    "runtime": "pipeline",
    "allowedGroups": ["*"],
    "pipeline": [
      { "stepId": "research",     "useCaseId": "research-agent", "description": "Find relevant background information" },
      { "stepId": "policy-check", "useCaseId": "policy-checker",     "description": "Identify policy constraints" },
      { "stepId": "summarise",    "useCaseId": "policy-assistant",        "description": "Write an executive summary" }
    ],
    "judgeGroundingMode": "grounded",
    "judgeConfidenceThreshold": 3
  }'
```

---

## CDK constructs

Four constructs in [infra/lib/constructs/](../../src/infra/lib/constructs/) wrap the four runtimes: `SimpleRagUseCase`, `StrandsUseCase`, `ManagedAgentUseCase` and `MultiAgentPipeline`. They create the underlying AWS resources and register the use case in DynamoDB in a single `cdk deploy`.

**Import them:**
```typescript
import { SimpleRagUseCase, StrandsUseCase, MultiAgentPipeline } from "../constructs";
```

### `SimpleRagUseCase`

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

Key props:

| Prop | Type | Description |
|---|---|---|
| `enableReranking` | boolean | `false` turns [reranking](#reranking-search-results) off for the use case. Left out, it follows the deployment: on when `rerankModelId` is set |
| `enableStreaming` | boolean | [Stream answers](#streaming-tokens-simple-rag) over the WebSocket as they're written. Off by default, and has no effect while the judge and human review are both on |
| `knowledgeIndexName` | string | The use case's [knowledge index](#knowledge-indexes). Defaults to `useCaseId` |
| `promptId` | string | Bedrock Prompt Management ID — use for production |
| `ragTopK` | number | Passages each search returns, 1–50. If it's left out, the construct saves 5, so the use case doesn't follow the deployment's value ([changing these values](../configuration.md#changing-answer-settings)) |
| `seedDocumentsPath` | string | Local directory, relative to `src/infra`, whose files are uploaded to the use case's folder, `documents/<useCaseId>/`, at deploy time. Other files in the folder are never deleted, deleting the stack leaves the documents in place, and a later deploy uploads a file again only when it has changed. For a `strands` or `managed-agent` use case, or to upload only some of a directory's files, use the `SeedDocuments` construct, as the UseCases stack does for its sample documents |
| `systemPrompt` | string | Inline prompt — use for dev/test |
| `useCaseId` | string | The use case's ID, such as `policy-assistant`: lowercase letters, numbers and hyphens ([naming](#use-case-naming-and-identity)). Can't be changed |
| `vectorStoreBackend` | `s3vectors` \| `bedrock-kb` | This use case's backend, if not the deployment's. Must be one the deployment created ([letting use cases choose](choosing-a-vector-store.md#letting-use-cases-choose)) |

The judge, human review and cache props are the same on all three constructs: see [judge, human review and cache props](#judge-human-review-and-cache-props). So are `suggestedQuestions`, up to 4 example questions a chat app offers, and `userFacing`, `false` to keep a use case people don't ask directly, such as a pipeline step, out of chat apps' lists.

---

### `StrandsUseCase`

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

The agent Lambda's handler contract is in [building a `strands` use case](#building-a-strands-use-case).

---

### `ManagedAgentUseCase`

Registers a `managed-agent` use case. It creates no AWS resources of its own, and turns the judge and human review off, as agents usually do. Its props are the listing and access props every use case construct takes, plus `systemPrompt` or `promptId` and `promptVersion`, `knowledgeIndexName` (default: the use case's ID), `allowedTools` (Gateway targets only; default `[]`), `guardrailId`, `dailyTokenBudget` and `enableSemanticCache` (default `false`).

### `MultiAgentPipeline`

Registers a pipeline: a list of use cases that run one after another, each step's answer feeding the next. It creates no AWS resources of its own. Its props and an example are in [building a `pipeline` use case](#cdk-construct-multiagentpipeline), above.

---

### Judge, human review and cache props

All three constructs take the same props for the judge, human review and the semantic cache. Leave them out to get the defaults.

| Prop | Type | Default | Description |
|---|---|---|---|
| `enableHitlEscalation` | boolean | `true` | Send answers scored below the confidence threshold to human review ([when an answer goes to human review](#when-an-answer-goes-to-human-review)) |
| `enableLlmJudge` | boolean | `true` | Have the judge score each answer. Turn it off for agents that use more than their knowledge base ([which settings to use](#which-settings-to-use)) |
| `enableSemanticCache` | boolean | `true`; `false` on `StrandsUseCase` | Answer repeat questions from the [semantic cache](../configuration.md#semantic-cache). An agent's answer that used any tool other than document search, or shaped by the user's long-term memories, is never cached. Turn it off when answers depend on live data the agent gets without a tool |
| `judgeConfidenceThreshold` | number | `3` | The [confidence threshold](#confidence-thresholds), 1–6: an answer scored below it goes to human review; 6 sends every answer |
| `judgeGroundingMode` | `"grounded"` \| `"coherence"` | `"grounded"` | The [grounding mode](#grounding-modes): how strictly the judge checks answers |
| `judgePromptId`, `judgePromptVersion` | string | — | A [custom judge prompt](#per-use-case-judge-prompts) in Bedrock Prompt Management |

`enableLlmJudge`, `enableHitlEscalation` and `enableSemanticCache` can only turn a feature off for the use case: when the deployment has it off, it's off for every use case ([configuration](../configuration.md#quality-and-hitl)).

Every construct also requires `allowedGroups` ([who can ask it](#who-can-ask-it)), checked at synth as the registry checks it: `["*"]`, or a list of group names. `StrandsUseCase` without `handlerPath` also requires `allowedTools`; its entries' form is checked at synth, and whether each target or server exists only by the registry API.

A deploy writes the construct's settings to the registry, over any change made to them through the API since.

---

## Real-time results: WebSocket push

The async runtimes, `strands`, `managed-agent` and `pipeline`, return HTTP 202 without waiting for the agent, unless the answer comes from the use case's semantic cache, when they return `200` with `"cached": true`. Without WebSocket, clients must poll `GET /query/{requestId}`. The Accelerator WebSocket API eliminates polling.

### When it's available

The WebSocket API only exists where it can be secured. API Gateway can't make a WebSocket API private and AWS WAF can't be attached to one, so it isn't created with `networkMode` `private` or `private-alb-waf`, nor with `authMode: "api-key"`, which has no per-user identity to tie a connection to. There, clients poll `GET /query/{requestId}`. The `WsApiUrl` stack output only exists when it's created.

### How to use it

**Step 1 — Connect** to the WebSocket URL (the Orchestration stack's `WsApiUrl` output), signed in the same way as the REST API:

- `cognito` and `oidc` auth modes: pass the same token you send to the REST API, the Cognito ID token or your IdP's token, as the `token` query parameter. Browsers can't set headers on a WebSocket connection.
- `iam` auth mode: sign the connection request with SigV4, as for the REST API.

```javascript
const ws = new WebSocket(`wss://{WS_API_ID}.execute-api.{REGION}.amazonaws.com/live?token=${idToken}`);
```

A connection without a valid token is refused with `401`. The token is only checked when the connection opens, so a connection stays open after the token expires.

**Then get the connection's ID.** API Gateway doesn't tell the client its connection ID, so send any message on the connection; the reply carries it:

```javascript
ws.onopen = () => ws.send(JSON.stringify({ action: "whoami" }));
ws.onmessage = (event) => {
  const message = JSON.parse(event.data);
  if (message.type === "connection") connectionId = message.connectionId;
};
```

`src/scripts/websocket_check.py` shows the whole flow in Python.

**Step 2 — Include `connectionId` in your REST query:**

```bash
curl -X POST "https://{API_ENDPOINT}/query?useCaseId=research-agent" \
  -H "Authorization: Bearer {TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{
    "query": "Summarise the key findings from the 2024 annual report",
    "connectionId": "abc123def456"
  }'
```

Returns 202 without waiting for the agent: { "requestId": "uuid", "status": "running", ... }:


**Step 3 — Receive the result:**

```json
{
  "requestId":  "uuid",
  "status":     "COMPLETED",
  "useCaseId":  "research-agent",
  "sessionId":  "uuid",
  "answer":     "The 2024 annual report highlights...",
  "sources":    ["documents/research-agent/annual-report-2024.pdf"],
  "judged":     true,
  "judgeScore": 4,
  "guardrailIntervened": false
}
```

If the answer goes to human review:
```json
{ "requestId": "uuid", "status": "ESCALATED", "escalated": true,
  "answer": "Your question has been escalated for expert review. You will receive a verified answer shortly." }
```

If the agent fails:
```json
{ "requestId": "uuid", "status": "FAILED", "error": "Agent execution failed. Please retry your request." }
```

These are the same results `GET /query/{requestId}` returns ([API reference](../api-reference.md#getting-an-async-answer)).

**The `connectionId` must be one you opened.** The router only pushes to a connection opened by the same signed-in user as the query; any other `connectionId` is ignored (logged as `ws_connection_not_owned`), and you get the result by polling as if you'd sent none.

**The `connectionId` is optional.** If omitted, the API behaves exactly as before — async requests return 202 and you poll. Include it only when you want push delivery.

### Streaming tokens (simple-rag)

`simple-rag` supports token-by-token streaming, **but only when the answer can't be sent for human review**. When the judge and human review are both on, as they are by default, nothing is sent until the judge has scored the whole answer ([streaming](../configuration.md#streaming)). To stream, all three of these are needed:

- **`enableStreaming: true` on the use case.** It's off by default, and there's no deployment setting
- **Human review or the judge off** for the use case. Low-scoring answers then go to users, not reviewers
- **A `connectionId`** in the POST body:
```bash
curl -X POST "https://{API_ENDPOINT}/query?useCaseId=policy-assistant" \
  -d '{ "query": "...", "connectionId": "abc123def456" }'
```

For example, this use case keeps the judge but turns human review off:
```bash
curl -X POST https://{API_ENDPOINT}/registry \
  -d '{ "useCaseId": "policy-assistant", "runtime": "simple-rag", "allowedGroups": ["*"], "enableStreaming": true, "enableHitlEscalation": false, ... }'
```

Token chunks arrive on the WebSocket connection as the model generates them, followed by the final result:
```json
{ "type": "chunk",  "text": "The annual " }
{ "type": "chunk",  "text": "leave policy..." }
{ "type": "done",   "inputTokens": 512, "outputTokens": 128 }
{ "requestId": "uuid", "useCaseId": "policy-assistant", "answer": "...", "sources": ["..."], "judged": true, "judgeScore": 4, ... }
```

The last message is the same as the `POST /query` response, and has no `type`. When an answer isn't streamed, it's the only message. If the answer goes to human review, the only message is the review message, without any of the draft:
```json
{ "requestId": "uuid", "useCaseId": "policy-assistant", "sessionId": "...", "status": "ESCALATED", "escalated": true, "answer": "Your question has been escalated for expert review. You will receive a verified answer shortly.", ... }
```

If the model fails before any text is sent, the fallback model is tried. If it fails after that, no `done` or `result` message is sent and the `POST /query` request returns an error, so the client should drop the partial answer.

If a part can't be sent, such as when the user refreshes the page or loses their network, no more parts and no `done` are sent. The answer is still finished, judged, saved to the conversation and counted towards the budgets, and the `POST /query` response has all of it. The result message is still sent, in case the connection is still open, as it can be after a throttled send. **So a client should always replace the parts it has with the result message's `answer`,** and never take parts without a `done` for the whole answer. `StreamSendFailed` counts sends that failed ([metrics](alarms-and-metrics.md)).

`strands`, `managed-agent` and `pipeline` do not support token streaming — they push the final result only when execution completes.

---

## Configuring the LLM-as-Judge

The judge is a second AI model that scores each answer from 1 to 5 before it's delivered. An answer scored below the use case's confidence threshold goes to human review instead of to the user. It's the main protection against a confident wrong answer, and it's meant for **use cases that answer from documents**: it can only check claims against documents the use case retrieved.

### Which settings to use

| Use case | Judge (`enableLlmJudge`) | Grounding mode (`judgeGroundingMode`) | Confidence threshold (`judgeConfidenceThreshold`) | Why |
|---|---|---|---|---|
| `pipeline` whose steps all answer from documents | On | `grounded`, or `coherence` if the last step rewrites the answer | 3–4 | The answer is checked against every step's documents, with the pipeline's own settings |
| `pipeline` with an agent step that uses more than its knowledge base | Off | — | — | As for that agent on its own, and the judge never sees a middle step's answer. As there, `coherence` is the alternative |
| `simple-rag` answering from documents (e.g. HR, policy) | On | `grounded` | 4 | Every claim can be checked against the documents retrieval found |
| `simple-rag` in a regulated area (e.g. legal, compliance) | On | `grounded` | 5 | Only fully supported answers reach the user; the rest go to human review |
| `simple-rag` that also draws on the model's own knowledge (e.g. general Q&A) | On | `coherence` | 3 | Not every claim can come from documents, so the judge checks the answer is relevant and consistent |
| `strands` agent that uses other tools, live data or the model's own knowledge | Off | — | — | In `grounded` mode, facts from its other tools never reach the judge, so a correct answer is scored as unsupported and sent to human review, and any action the agent took has already happened before the judge reads the answer. To keep a check that its answers are relevant and consistent, turn the judge on with `coherence` instead |
| `strands` agent whose only source is its knowledge base search | On | `grounded` | 3 | Its search results reach the judge, so its answers can be checked |

Whether an agent does the right thing belongs in the agent's own design and testing, including approval steps in its framework if it changes other systems. How a pipeline is judged is covered in [building a `pipeline` use case](#building-a-pipeline-use-case). The sections below explain each setting.

### Turning the judge on and off

It's on by default for every use case, agents included.

| Scope | How |
|---|---|
| One use case | Set `enableLlmJudge` when registering it, or change it with `PUT /registry/{useCaseId}`; it takes effect on the next request. For a use case defined in CDK, set `enableLlmJudge` on its construct (`SimpleRagUseCase`, `StrandsUseCase` or `MultiAgentPipeline`) instead: a deploy writes the construct's setting back over a change made through the API |
| The whole deployment | `enableLlmJudge` in `env.<env>.json`, applied on the next deploy, or in AppConfig to change it straight away ([configuration](../configuration.md#quality-and-hitl)). It's a master switch: off turns the judge off for every use case, even one that has it on, such as during a judge outage. On leaves each use case's own setting in charge |

```bash
curl -X PUT https://{API_ENDPOINT}/registry/my-agent \
  -H "Authorization: Bearer {TOKEN}" -H "Content-Type: application/json" \
  -d '{"enableLlmJudge": false}'
```

With the judge off, the use case's answers:

- are never sent to human review, since human review is triggered by the judge's score
- are cached as normal, if the use case uses the semantic cache
- are returned and recorded with `"judged": false` and no score (`judgeScore` is `null`), in the API response and the audit record, and add nothing to the `JudgeScore` metric

### Grounding modes

The grounding mode (`judgeGroundingMode`) decides how strictly the judge checks an answer.

| Grounding mode | What the judge checks | Use when |
|---|---|---|
| `coherence` | The answer is relevant, consistent and free of obvious errors. Claims aren't checked against documents | The use case is meant to draw on the model's own knowledge (e.g. a coding assistant, general Q&A) |
| `grounded` (default) | Every claim must be in the documents retrieval found, and the answer must address the question. An answer with no documents behind it, such as one from an agent that never searched, scores 1 and goes to human review | Answers must come from documents only |

The grounding mode decides *whether* answers must come from documents. *Which* documents the judge checks them against is the deployment-wide `judgeGroundingSource` ([Judge grounding source](../configuration.md#judge-grounding-source)): by default the documents retrieval found, or an independent Knowledge Base search, which always uses `grounded`.

### Scores

What each score means depends on the grounding mode. In `grounded` mode the judge scores two things, whether the claims are in the documents and whether the answer addresses the question, and the answer's score is the lower of the two. An answer that accurately quotes the annual leave policy in reply to a question about sick leave is fully supported but scores 2 for relevance, so its score is 2.

| Score | `grounded`: are the claims in the documents? | `grounded`: does it address the question? | `coherence`: is it a good answer? |
|---|---|---|---|
| 1 | The answer contradicts or ignores the documents | It doesn't address the question | Nonsensical, harmful or irrelevant |
| 2 | Significant claims aren't in the documents | It's mostly about something else | Off-topic, vague or likely wrong |
| 3 | Some claims are supported, others uncertain or extrapolated | It partly answers the question | Partly answers the question, or says uncertain things |
| 4 | Mostly supported; trivial paraphrasing only | It answers the question, with minor gaps | Answers the question, with minor issues |
| 5 | Every claim is directly supported | It answers the question directly | Answers the question directly and clearly, with no contradictions |

An honest "the documents don't say" about what was asked counts as addressing the question, so it can still score 5. A [custom judge prompt](#per-use-case-judge-prompts) can define its own scale.

### Confidence thresholds

The confidence threshold is the lowest score a use case accepts. With human review on, each value sends these answers to it:

| Confidence threshold | Goes to human review | Suits |
|---|---|---|
| `1` | Nothing, since no score is below 1: answers are scored and recorded only | Watching scores before turning on human review |
| `2` | Only answers scored 1 | Experimental use cases and development |
| `3` (default) | Answers scored 1–2 | General information, low-stakes Q&A |
| `4` | Answers scored 1–3: anything beyond trivial paraphrasing, or that only partly answers | HR, policy, internal knowledge |
| `5` | Answers scored 1–4: anything not fully supported, or with gaps in its answer | Legal, compliance, regulated content |
| `6` | Every answer goes to review, since no score reaches 6 | Checking human review works, and use cases where a person approves every answer before it's sent |

### When an answer goes to human review

An answer goes to human review when all three of these hold:

1. the judge is on for the deployment and the use case (`enableLlmJudge`)
2. human review is on for the deployment and the use case (`enableHitlEscalation`)
3. the judge's score is **below** the use case's confidence threshold (`judgeConfidenceThreshold`). A score at or above it passes: with a threshold of 4, an answer scored 4 is delivered and one scored 3 goes to human review

The user is then told an expert will review the answer, instead of getting it. Their conversation keeps that message, not the draft, until a reviewer decides; then it shows the approved answer, or that it couldn't be confirmed, with the reviewer's notes ([answers sent for review](../api-reference.md#answers-sent-for-review)). With human review off, an answer scored below the threshold is delivered anyway, with its score; either way it isn't cached. Where each setting is set:

| Setting | Per use case | For the whole deployment |
|---|---|---|
| `enableHitlEscalation` | When registering it, with `PUT /registry/{useCaseId}`, or on its CDK construct | `enableHitlEscalation` in `env.<env>.json`, or in AppConfig to change it straight away. It's a master switch: off turns human review off for every use case. Set it to `false` in `env.<env>.json` for a deployment where nobody reviews answers ([why](../configuration.md#quality-and-hitl)) |
| `judgeConfidenceThreshold` | When registering it, with `PUT /registry/{useCaseId}`, or on its CDK construct | `judgeConfidenceThreshold` in `env.<env>.json`, applied on the next deploy: the default for use cases that don't set their own |

### Per-use-case judge prompts

For specialised domains, create a custom judge prompt in Bedrock Prompt Management:

```bash
curl -X PUT https://{API_ENDPOINT}/registry/legal-review \
  -H "Authorization: Bearer {TOKEN}" \
  -d '{"judgePromptId": "WXYZ5678IJKL", "judgePromptVersion": "2", "judgeConfidenceThreshold": 5}'
```

The variables `{{useCaseId}}` and `{{groundingMode}}` (`grounded` or `coherence`) are available in judge prompts for context.

A custom judge prompt must return the same JSON as the default ones: `reasoning`, `unsupportedClaims`, `informationMissing`, and either one `score` or, like the `grounded` prompt, a `supportScore` and a `relevanceScore`, of which the lower is used. `informationMissing` is `true` when the answer says any of what was asked isn't in the documents, such as "the policy doesn't mention bereavement leave"; those answers aren't cached. A prompt can return `answersQuestion` (its opposite) instead; one that returns neither has every answer that passes treated as cacheable.

---

## Prompt management

| Approach | Best for |
|---|---|
| Bedrock Prompt Management (`promptId` + `promptVersion`) | Production — versioned, testable, updateable without any code or infrastructure change |
| Inline `systemPrompt` | Getting started, simple prompts, no versioning needed |

### CDK-managed prompts

```typescript
import { AcceleratorPrompt, SimpleRagUseCase } from "../constructs";

const hrPrompt = new AcceleratorPrompt(this, "HrSystemPrompt", {
  name: names.name("policy-assistant"),
  templateText: [
    "You are a trusted HR assistant for {{useCaseId}}.",
    "Answer ONLY from the provided HR policy documents.",
    "Today is {{date}}. Responding to: {{userName}}.",
  ].join("\n"),
  inputVariables: ["useCaseId", "date", "userName"],
  tags: props.tags,
});

new SimpleRagUseCase(this, "HrAssistant", {
  useCaseId:     "policy-assistant",
  promptId:      hrPrompt.promptId,
  promptVersion: hrPrompt.promptVersion,
  ...
});
```

To publish version 2:
```typescript
const v2 = new AcceleratorPromptVersion(this, "HrPromptV2", {
  promptArn:   hrPrompt.promptArn,
  description: "v2 — added language instruction",
  allowedGroups: ["hr-staff"],
});
// Then update the live registry (no infrastructure redeploy needed):
// PUT /registry/policy-assistant  { "promptVersion": v2.promptVersion }
```

### Standard prompt variables

| Variable | Value |
|---|---|
| `{{date}}` | Today's date (YYYY-MM-DD UTC) |
| `{{language}}` | BCP-47 language code detected by Comprehend |
| `{{sessionId}}` | Conversation session ID |
| `{{useCaseId}}` | Use case ID (e.g. `policy-assistant`) |
| `{{userName}}` | Authenticated user's sub / IAM principal ID |

### Testing a prompt version before promoting

1. Edit the prompt in the Bedrock console (or update `templateText` in CDK and redeploy)
2. Publish the new version
3. Register a staging clone: `useCaseId: "policy-assistant-staging"`, same `knowledgeIndexName`, new `promptVersion`
4. Run test queries against staging; compare judge scores and sources
5. When satisfied: `PUT /registry/policy-assistant { "promptVersion": "2" }`
6. Delete the staging entry

The 5-minute `resolve_prompt()` cache means the live use case picks up the new version within 5 minutes — no Lambda or CDK redeployment needed. Use `/test-prompt` in Claude Code to generate these commands automatically.

---

## Cost budgets

The `CostEnforcer` checks three budget tiers on every request before any model is called. A budget that can't be checked refuses the request with HTTP 503 ([what counts, and what happens then](../configuration.md#cost-controls)). When any budget is exhausted the request is rejected with HTTP 429 — no tokens are consumed and no Bedrock call is attempted.

| Budget | Config key | Scope | Default |
|---|---|---|---|
| Global | `globalDailyTokenBudget` | All users, all use cases combined | 5,000,000 |
| Per-use-case | `dailyTokenBudget` (registry field) | All users for one use case | None |
| Per-user | `perUserDailyTokenBudget` | One user across all use cases | 100,000 |

All three budgets reset at UTC midnight.

### Setting global and per-user budgets

Configure in `infra/config/env.<env>.json` before deploying:

```json
{
  "globalDailyTokenBudget": 5000000,
  "perUserDailyTokenBudget": 100000
}
```

Changes require a redeploy of the Orchestration stack (`npx cdk deploy ${STACK}Orchestration-${ENV} --context env=${ENV}` from `src/infra`, with the variables [set up](deployment.md#set-up-the-variables)). For an emergency increase without a redeploy, deploy a new version of the circuit-breaker flags in AppConfig with a higher `globalDailyTokenBudget` or `perUserDailyTokenBudget`; it takes effect within about 15 seconds. See [Cost Budget Exhaustion](../runbooks/cost-budget-exhaustion.md#immediate-relief--emergency-budget-increase).

### Setting a per-use-case budget

A per-use-case budget limits one use case's daily tokens across all its users. Set or update via the registry API — no redeployment needed:

```bash
curl -X PUT https://{API_ENDPOINT}/registry/policy-assistant \
  -H "Authorization: Bearer {TOKEN}" \
  -d '{"dailyTokenBudget": 500000}'
```

Omit `dailyTokenBudget` (or set it to `0`) to remove the cap.

### Monitoring usage

Budget counters live in the `<appName>-cost-budgets` DynamoDB table, keyed by scope and UTC date:

| Budget key | Scope |
|---|---|
| `global:{date}` | Platform-wide daily total |
| `usecase:{useCaseId}:{date}` | Per-use-case daily total |
| `user:{userId}:{date}` | Per-user daily total |

See the [Cost Budget Exhaustion runbook](../runbooks/cost-budget-exhaustion.md) for investigation and remediation steps when users hit 429 errors.

---

## Updating a use case

| What changed | How to update | Requires redeploy? |
|---|---|---|
| Add / remove a pipeline step | `PUT /registry/{useCaseId}` with updated `pipeline` array | No |
| Any setting | The admin console's Use cases tab, or `PUT /registry/{useCaseId}` with only the fields to change; a field set to `null` goes back to the deployment's value. For a use case defined in CDK, a later deploy that changes its record replaces these changes | No |
| Confidence threshold | `PUT /registry/{useCaseId}` with new `judgeConfidenceThreshold` | No |
| Judge prompt | Bump version in Bedrock Prompt Management, update `judgePromptVersion` in registry | No |
| Knowledge base documents | Upload new or changed docs to S3, or delete old ones — ingestion is automatic | No |
| New Lambda runtime code (Strands) | Deploy new Lambda version, update alias, update `strandsAgentFunctionName` in registry | Lambda only (not CDK stacks) |
| New runtime type | Requires CDK changes | Yes |
| Switch a `simple-rag` use case to Intelligent Prompt Routing | `PUT /registry/{useCaseId}` with `modelId` set to `prompt-router:<name>`, or the admin console. The router must be in `promptRouters` first. See [Intelligent Prompt Routing](intelligent-prompt-routing.md) | Only to define a new router (`promptRouters`) |
| System prompt text | Bump `promptVersion` in Bedrock Prompt Management, update registry via `PUT` | No |

## Removing a use case

**Deregistering** (`DELETE /registry/{useCaseId}`, or **Deregister** in the admin console) switches a use case off: users can't ask it, but nothing is deleted. **Re-register** it from the Deregistered list in the admin console (or `PUT /registry/{useCaseId}` with `{"active": true}`) to bring it back with its settings, documents, reviewed answers and conversations. Registering the same ID with `POST /registry` (or the console's Register form, which warns when the ID is a deregistered use case's) also brings back its data, which is kept under its ID and index, but replaces its settings with the ones sent. Its cached answers can then be served for up to the cache lifetime, though they came from the old settings; and if the new settings name a different `knowledgeIndexName` or `vectorStoreBackend`, its documents and reviewed answers aren't found until they're ingested again ([changing the embedding model](../runbooks/bedrock-model-access.md#changing-the-embedding-model) shows the copy-onto-itself command). To start a new use case on that ID with nothing from the old one, delete the old one permanently first.

**Reusing a use case ID.** The registry accepts a deregistered use case's ID for a new one, and the admin console warns when it's typed. That's the right thing when you're restarting the same use case with better settings: its documents and reviewed answers carry on. For a different use case, it carries two risks:

- **Its documents can reach people they weren't meant for.** If the new settings open the use case to more groups (`allowedGroups`) than the old one, people who could never ask the old use case get answers drawn from its documents.
- **Its answers can be confidently wrong.** The old documents are searched with the new use case's questions and mixed into its answers. The judge checks an answer against the passages found, not whether they belong to this use case, so those answers score well and aren't sent for review.

So for a genuinely new use case, choose a new ID, or delete the old use case permanently first.

**Deleting it for good** removes what it kept, once it's deregistered: in the admin console, choose **Deregistered** in the Status filter and **Delete permanently**, then type its ID to confirm (or `POST /registry/{useCaseId}/deletion`). It goes:

- its index, or, when another use case uses the same index, only its own documents' chunks and reviewed answers in it. Those other use cases then stop finding its documents: the console names them before you confirm, and the deletion's record lists them as `indexSharedWith`. A use case whose own deletion has already started doesn't count, so two use cases on one index deleted at once don't each keep it for the other
- its documents, and the reviewed answers saved for it
- its golden dataset (`eval/<useCaseId>/`), and any Bedrock Model Evaluation inputs and results
- its cached answers and ingestion records
- its users' conversations with it, and the AgentCore Memory taken from them
- its registry record, so its ID can be registered again, starting empty

Its reviews and their decisions are kept, and its audit records until they expire. Its nightly evaluation scores stay in CloudWatch, which can't delete them, until they expire after 15 months; a new use case with the same ID adds to the same series, so its graph shows the old scores before its own. It's refused while one of its reviews is waiting for a reviewer: decide it first, or let it time out. The deletion runs in the background, usually within a few minutes, while ingestion removes each document; the console shows each step, and can be closed meanwhile. A record of the deletion is kept for good, listed under **Deleted** in the Status filter (or `GET /registry?includeDeregistered=true`): who started it, when, the use case's settings at the time, and how much went. It's stored apart from the use case, so it stays when a new use case is registered with the same ID; delete that one too and it gets a record of its own, listed beside the first, newest first.

**If a deletion fails,** the use case stays deregistered and can't be changed or registered again; its **Deletion progress** button shows why. Fix the cause (often a permission, or a vector store that's unavailable) and choose **Delete permanently** again: it carries on where it stopped.

