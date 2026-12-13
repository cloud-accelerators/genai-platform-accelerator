# Building use cases

This guide picks up once the platform is deployed ([Getting started](../../README.md#-getting-started)). It covers registering a use case, naming it and choosing who can ask it, building a `simple-rag` use case, and updating or removing one. For the settings it refers to, see the [configuration reference](../configuration.md). The rest of building a use case has pages of its own:

| Page | Covers |
|---|---|
| [Building agents](building-agents.md) | `strands` and `managed-agent` use cases, their tools, and designing agents whose tools change things |
| [Building pipelines](building-pipelines.md) | Chaining use cases one after another, and how a pipeline is judged |
| [CDK constructs](cdk-constructs.md) | Defining use cases in CDK, beside the platform's stacks |
| [Cost budgets](cost-budgets.md) | Daily token budgets for the deployment, each user and each use case, and sizing them |
| [Documents and knowledge indexes](documents-and-knowledge-indexes.md) | The document types each vector store reads, knowledge indexes and sharing them, keyword search and reranking |
| [Prompt management](prompt-management.md) | Versioned prompts in Bedrock Prompt Management, and testing a version before promoting it |
| [Real-time results](real-time-results.md) | WebSocket push of agent answers, and streaming `simple-rag` answers |
| [The judge and human review](judge-and-human-review.md) | Which judge settings to use, grounding modes, scores, thresholds, human review and judge prompts |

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

See [Choosing a runtime](choosing-a-runtime.md) for the full comparison table, decision flowchart, and per-runtime detail. This page builds a `simple-rag` use case; [Building agents](building-agents.md) and [Building pipelines](building-pipelines.md) build the others.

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

Anyone else doesn't see the use case listed and is refused if they ask it, before any work is done on the question, so not even a cached answer reaches them. Administrators aren't let in by their role: to try a use case limited to `hr-staff`, add yourself to `hr-staff`. A pipeline also checks every step, so to ask it, a caller needs access to the pipeline and to each use case it runs. The groups are Cognito groups, or your identity provider's groups or app roles with `oidc` ([creating them](../runbooks/managing-users.md#groups-for-use-case-access)). In the admin console, it's the **Access** section of the form. An agent in the shared Strands container also says which tools it may use, in `allowedTools` ([MCP tools](building-agents.md#building-a-strands-use-case)); in the console, **Tools** in the **Agent** section.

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

The file types it can read depend on the use case's vector store ([document types](documents-and-knowledge-indexes.md#document-types)). Check ingestion status in the `<appName>-ingestion` DynamoDB table or use `/troubleshoot-ingestion`.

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

Versions, variables and testing a version before promoting it are in [Prompt management](prompt-management.md).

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

---

**Next:** upload the use case's documents, and decide how its searches find them: [Documents and knowledge indexes](documents-and-knowledge-indexes.md).
