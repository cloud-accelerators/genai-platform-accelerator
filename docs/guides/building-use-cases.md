# Building use cases and agents

This guide covers everything from choosing the right runtime to deploying production-ready agents. For config values referenced here, see [docs/configuration.md](../configuration.md).

---

## Two ways to register a use case

| Approach | When to use |
|---|---|
| **CDK construct** | Infrastructure-as-code, version-controlled config, deploy-time registration, production use cases |
| **REST API** (`POST /registry`) | Quick iteration, runtime updates, registering agents built outside CDK |

Both approaches write to the same DynamoDB registry table and are interchangeable. The CDK constructs also create the Bedrock Agent and Strands Lambda for you — the REST API assumes the underlying AWS resources already exist.

---

## CDK constructs

Three constructs in [infra/lib/constructs/](../../infra/lib/constructs/) wrap the three runtimes. They create the underlying AWS resources and register the use case in DynamoDB in a single `cdk deploy`.

**Import them:**
```typescript
import { SimpleRagUseCase, BedrockAgentUseCase, StrandsUseCase } from "../constructs";
```

See [infra/lib/stacks/use-cases.ts](../../infra/lib/stacks/use-cases.ts) for a working example of all three.

### `SimpleRagUseCase`

Creates a registry entry for a document Q&A use case backed by Accelerator's own vector store. Upload documents to S3 — ingestion is automatic.

```typescript
new SimpleRagUseCase(this, "HrAssistant", {
  useCaseId:   "hr-assistant",
  displayName: "HR Policy Assistant",
  description: "Answers questions about HR policies and benefits",
  category:    "HR",

  systemPrompt: `You are an HR assistant. Answer ONLY from the provided documents.
If the answer is not in the documents, say so clearly. Cite sources for every claim.`,

  judgeGroundingMode:       "rag",
  judgeConfidenceThreshold: 4,
  enableSemanticCache:      true,

  // seedDocumentsPath: "../seed-docs/hr-assistant",  // uploads docs to S3 on deploy

  registryTable:   fo.useCaseRegistryTable,
  knowledgeBucket: fo.knowledgeBucket,
});
```

Key props:

| Prop | Type | Description |
|---|---|---|
| `useCaseId` | string | URL-safe slug — immutable after creation |
| `knowledgeIndexName` | string | The use case's [knowledge index](#knowledge-indexes). Defaults to `useCaseId` |
| `vectorStoreBackend` | `s3vectors` \| `bedrock-kb` | This use case's backend, if not the deployment's. Must be one the deployment created ([per-use-case backends](../configuration.md#vector-store-retrieval-backend)) |
| `systemPrompt` | string | Inline prompt — use for dev/test |
| `promptId` | string | Bedrock Prompt Management ID — use for production |
| `judgeGroundingMode` | `"rag"` \| `"coherence"` | See [LLM-as-Judge grounding modes](#configuring-the-llm-as-judge) |
| `judgeConfidenceThreshold` | number | Score 1–5; below this → HITL. Default: 3 |
| `seedDocumentsPath` | string | Local directory uploaded to S3 at deploy time |

---

### `BedrockAgentUseCase`

> **Legacy.** Bedrock Agents Classic is in maintenance mode: accounts that haven't used Bedrock Agents in the past 12 months can't create an agent, so this fails in a new account with "Bedrock Agents is in Maintenance Mode". Build new agents as [`strands` use cases](#building-a-strands-use-case); use this to bring an existing Bedrock Agent into the Accelerator ([ADR-020](../architecture/adr/ADR-020-bedrock-agent-runtime-legacy.md)).

Creates a Bedrock Agent, a knowledge base, a data source pointing to `documents/{useCaseId}/` in S3, and a `PROD` alias. Registers everything in the Accelerator registry.

The knowledge base stores its vectors in whichever store your `vectorStoreBackend` created: with the default `s3vectors` backend the construct creates its own S3 Vectors index (`{useCaseId}-bedrock-kb`) in the Accelerator's vector bucket; with `opensearch` it uses an index in the OpenSearch Serverless collection. Pass both `s3VectorBucketArn` and `openSearchCollectionArn` from the Foundation outputs — only the one that exists is set. With `bedrock-kb` the S3 Vectors bucket exists too, unless you set `bedrockKnowledgeBaseId` to an existing Knowledge Base; then neither exists, so pass `existingKnowledgeBaseId` instead. If you change `embeddingModelId`, set `embeddingDimensions` to match (1024 for Titan Text Embeddings V2).

**Using OpenSearch Serverless instead.** Set `"vectorStoreBackend": "opensearch"` in `env.<env>.json` **before the first deploy**. No code changes are needed: the legacy IT Service Desk example (deployed with `deployBedrockAgentExample: true`) and any `BedrockAgentUseCase` you pass both ARNs to move to the collection automatically. The collection bills a minimum of 2 OCUs (about $350/month) even when idle, so it's only worth it for high query volumes or sub-50 ms retrieval.

Switching an existing deployment is disruptive, so the simplest route is a fresh environment. On an existing one, expect:

- **Cross-stack references block a plain redeploy.** The Knowledge, Orchestration and UseCases stacks import the vector bucket or collection ARN from Foundation, and CloudFormation won't remove an export that's still in use. Destroy those stacks first (`cdk destroy`), then redeploy everything from Foundation.
- **The old store isn't cleaned up for you.** CloudFormation can only delete the S3 vector bucket once it's empty, and the Accelerator's own indexes are created at runtime, not by CloudFormation. Delete them (`aws s3vectors list-indexes` / `delete-index`) before switching away from `s3vectors`.
- **Everything has to be re-indexed.** Re-upload documents to trigger ingestion into the new store, and re-sync each Bedrock knowledge base data source — the knowledge bases are recreated because their storage changes.

```typescript
new BedrockAgentUseCase(this, "ItServiceDesk", {
  useCaseId:   "it-service-desk",
  displayName: "IT Service Desk",
  description: "Answers IT questions using the IT knowledge base",
  category:    "IT",

  agentInstruction: `You are an IT service desk assistant.
You MUST answer using only the IT knowledge base. Do not use general knowledge.
If the answer is not in the knowledge base, offer to raise a support ticket.`,

  judgeGroundingMode:       "rag",
  judgeConfidenceThreshold: 3,
  enableSemanticCache:      false,  // never cache — agent may raise tickets

  registryTable:           fo.useCaseRegistryTable,
  knowledgeBucket:         fo.knowledgeBucket,
  s3VectorBucketArn: fo.s3VectorBucketArn,
  openSearchCollectionArn: fo.openSearchCollectionArn,
});
```

To reuse an existing Bedrock Knowledge Base rather than creating a new one:

```typescript
new BedrockAgentUseCase(this, "MyAgent", {
  ...
  existingKnowledgeBaseId: "ABCDEF1234",
});
```

**Agent versioning:** the construct creates a `PROD` alias pointing to the `DRAFT` version. Once you are satisfied with the agent, publish a version in the Bedrock console and update the alias routing to point to it. Accelerator always uses the alias — application code never changes.

---

### `StrandsUseCase`

Creates a Lambda function from a local source directory, bundles it with Docker, and registers it in the Accelerator registry with `strandsAgentFunctionName` set, so the use case runs in that Lambda rather than the shared AgentCore container. Use it when the agent's tools and logic belong in their own code. The Lambda's role can call the model (including streaming), apply the guardrail and invoke `inbound-rag`; add anything else with `additionalPolicies`. Deleting the stack removes the use case from the registry.

```typescript
new StrandsUseCase(this, "ResearchAssistant", {
  useCaseId:   "research-assistant",
  displayName: "Research Assistant",
  description: "Synthesises answers from multiple knowledge base sources",
  category:    "Research",

  handlerPath:        "../services/use-cases/research-assistant",
  knowledgeIndexName: "research-assistant",   // optional; defaults to the useCaseId

  judgeGroundingMode:       "rag",
  judgeConfidenceThreshold: 3,
  enableSemanticCache:      false,

  registryTable:    fo.useCaseRegistryTable,
  powertoolsLayer,
  sharedUtilsLayer: sharedUtilsLayer(this),
  vpc:              fo.vpc,
  securityGroup:    fo.lambdaSg,
  sharedEnv:        oo.sharedEnv,
});
```

**Handler contract:** the Lambda receives the query, `userId`, `useCaseId`, `useCaseConfig` (the registry record, including `knowledgeIndexName`), `activeModel`, `resolvedSystemPrompt` and `context.guardrailId`, and must return:
```python
{
  "answer":              str,
  "sources":             list[str],
  "chunks":              list[{"text": str, "source": str}],  # required for RAG grounding
  "inputTokens":         int,     # counted against cost budgets
  "outputTokens":        int,
  "guardrailIntervened": bool,    # True when the answer is the guardrail's blocked message
}
```

See [src/services/use-cases/research-assistant/src/handler.py](../../src/services/use-cases/research-assistant/src/handler.py) for a complete working example: it applies the guardrail, searches its use case's index and reports token usage.

---

## Choosing a runtime

See [docs/architecture/runtimes.md](../architecture/runtimes.md) for the full comparison table, decision flowchart, and per-runtime detail. The sections below cover the practical steps for building each type of use case.

**Choosing a model:** by default all use cases share the platform `bedrockModelId`. You can override it per use case via the `modelId` registry field. If you want Bedrock to automatically route each prompt to the most cost-efficient model, you can set `bedrockModelId` (or per-use-case `modelId`) to a Bedrock Intelligent Prompt Routing profile ARN instead of a direct model ID. See [guides/intelligent-prompt-routing.md](intelligent-prompt-routing.md).

---

## Use case naming and identity

Every use case has a `useCaseId` — a stable URL-safe slug used as the DynamoDB key and API query parameter:

```json
{
  "useCaseId": "hr-assistant",
  "displayName": "HR Policy Assistant",
  "description": "Answers questions about HR policies, annual leave, and employee benefits",
  "category": "HR",
  "tags": ["hr", "policies", "benefits"]
}
```

- `useCaseId` — never changes; used in API calls, code references, and S3 document prefixes
- `displayName` — shown in UIs and dashboards; can be updated freely
- `category` — groups use cases in the review UI and CloudWatch dashboards
- `tags` — free-form; used for filtering in the registry list endpoint

### Knowledge indexes

A use case's documents are kept in a knowledge index, named by its `knowledgeIndexName`. If you don't set one, the index is named after the `useCaseId`, whether you register through `POST /registry` or a CDK construct. Each use case therefore has its own index and never sees another use case's documents.

The same index is used throughout:

- **Ingestion.** A document uploaded to `documents/<useCaseId>/` goes into that use case's index. If the use case isn't registered yet, it goes into an index named after the folder, which is the one the use case gets when it's registered without a `knowledgeIndexName`.
- **Retrieval.** `simple-rag` searches it, and so does the `strands` agent's search tool.
- **Judge grounding.** With `judgeGroundingSource: "bedrock-kb"`, the judge searches only this index ([how the judge chooses its grounding](../configuration.md#judge-grounding-source)).
- **Corrections.** Answers corrected in human review are written back to it.

What an index is depends on the use case's [vector store backend](../configuration.md#vector-store-retrieval-backend):

| Backend | What the index is | How it's created |
|---|---|---|
| `s3vectors` | An index in the deployment's S3 Vectors bucket | On the first document, sized to `embeddingModelId` |
| `opensearch` | An index in the deployment's OpenSearch Serverless collection | On the first document, with a kNN mapping sized to `embeddingModelId` |
| `bedrock-kb` | A label, not a separate index. Every use case shares one Knowledge Base, and each document's `.metadata.json` file records its `indexName` | Ingestion writes the metadata file; searches filter on it |

Index names must be 3–63 lowercase letters, numbers, hyphens or dots, and start and end with a letter or number. The registry rejects other names. If your `useCaseId` doesn't follow these rules, set `knowledgeIndexName`.

**Sharing an index.** Give two use cases the same `knowledgeIndexName` and they search the same documents, including each other's corrections. That's what you want for a staging copy of a use case ([testing a prompt version](#testing-a-prompt-version-before-promoting)); otherwise keep them separate.

**The shared default index**, `accelerator-knowledge`, is only used for requests without a `useCaseId` and for documents uploaded straight into `documents/` rather than a use case folder.

**Changing a use case's index** doesn't move its documents. Upload them again under `documents/<useCaseId>/` so they're ingested into the new one.

---

## Building a `simple-rag` use case

**1. Prepare your documents**

```bash
aws s3 cp ./hr-docs/ \
  s3://accelerator-knowledge-{ACCOUNT}-{REGION}/documents/hr-assistant/ \
  --recursive
```

The ingestion Lambda triggers automatically on upload — it chunks, embeds (Titan Embed Text v2), and indexes into the configured vector store. For `bedrock-kb` backend, it triggers a BKB `StartIngestionJob` instead. Check ingestion status in the `accelerator-ingestion` DynamoDB table or use `/troubleshoot-ingestion`.

**2. Write your system prompt**

For RAG-only use cases, explicitly constrain the model to the documents:

```
You are a trusted HR assistant for Acme Corp.
Answer questions only using the provided HR policy documents.
If the answer is not in the documents, say clearly "I don't have that information in the current policy documents."
Always cite the source document for every claim you make.
Do not speculate, infer, or use general knowledge — only what is in the provided sources.
```

**3. Choose a prompt storage approach**

| Approach | When to use |
|---|---|
| Inline `systemPrompt` in registry | Simple prompts, getting started, no versioning needed |
| Bedrock Prompt Management (`promptId`) | Production use cases — versioned, variable substitution, update without code deploy |

**4. Register the use case**

```bash
curl -X POST https://{API_ENDPOINT}/registry \
  -H "Authorization: Bearer {TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{
    "useCaseId": "hr-assistant",
    "displayName": "HR Policy Assistant",
    "description": "Answers questions about HR policies and annual leave",
    "category": "HR",
    "runtime": "simple-rag",
    "knowledgeIndexName": "hr-assistant",
    "promptId": "ABCD1234EFGH",
    "promptVersion": "1",
    "judgeConfidenceThreshold": 4,
    "judgeGroundingMode": "rag",
    "enableSemanticCache": true,
    "dailyTokenBudget": 500000
  }'
```

---

## Building a `bedrock-agent` use case

> **Legacy.** Bedrock Agents Classic is in maintenance mode: accounts that haven't used Bedrock Agents in the past 12 months can't create an agent, so this fails in a new account with "Bedrock Agents is in Maintenance Mode". Build new agents as [`strands` use cases](#building-a-strands-use-case); use this to bring an existing Bedrock Agent into the Accelerator ([ADR-020](../architecture/adr/ADR-020-bedrock-agent-runtime-legacy.md)).

Bedrock Agents handle multi-step workflows where the steps aren't known in advance. The agent decides at runtime which action groups to call, in what order.

**1. Create the Bedrock Agent**

Use the `BedrockAgentUseCase` CDK construct — it creates the agent, knowledge base, data source, and `PROD` alias, and registers everything in the Accelerator registry in a single deploy:

```typescript
new BedrockAgentUseCase(this, "ItServiceDesk", {
  useCaseId:   "it-service-desk",
  displayName: "IT Service Desk",
  description: "Answers IT questions using the IT knowledge base",
  category:    "IT",

  agentInstruction: `You are an IT service desk assistant.
You MUST answer using only the IT knowledge base. Do not use general knowledge.
If the answer is not in the knowledge base, offer to raise a support ticket.`,

  judgeGroundingMode:       "rag",
  judgeConfidenceThreshold: 3,
  enableSemanticCache:      false,

  registryTable:           fo.useCaseRegistryTable,
  knowledgeBucket:         fo.knowledgeBucket,
  s3VectorBucketArn: fo.s3VectorBucketArn,
  openSearchCollectionArn: fo.openSearchCollectionArn,
});
```

See the [CDK constructs](#cdk-constructs) section above for all available props.

**Wrapping a pre-existing agent:** if you have an agent already built in Bedrock (with its own action groups or knowledge base), skip the construct and register it directly via the API instead — go to step 4.

**2. Configure agent versioning**

```
Agent Version 1 (stable) ─── PROD alias (ALIAS01)  ← register this in Accelerator
Agent Version 2 (testing) ─── STAGING alias (ALIAS02)
```

Update the alias to promote without touching the Accelerator registry. For blue/green, create a separate staging registration:
```
useCaseId: "it-service-desk-staging" → STAGING alias
useCaseId: "it-service-desk"         → PROD alias
```

**3. Understand how chunks reach the judge**

When the Bedrock Agent queries its knowledge base, Accelerator extracts the retrieved text chunks from the agent trace events. These are passed to the LLM-as-Judge exactly as for `simple-rag`. If the agent returns no chunks and `judgeGroundingMode` is `"rag"`, the judge scores 1 and the response escalates to HITL.

**4. Register the use case**

```bash
curl -X POST https://{API_ENDPOINT}/registry \
  -H "Authorization: Bearer {TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{
    "useCaseId": "it-service-desk",
    "displayName": "IT Service Desk",
    "category": "IT",
    "runtime": "bedrock-agent",
    "bedrockAgentId": "ABCDEF1234",
    "bedrockAgentAliasId": "TSTALIASID",
    "judgeGroundingMode": "rag",
    "judgeConfidenceThreshold": 3,
    "enableSemanticCache": false
  }'
```

> **Note:** Disable semantic caching for agents that perform actions (ticket creation, data writes). Caching an action-triggering response and replaying it would re-execute the action.

**5. Handle the async response**

`bedrock-agent` always runs asynchronously:
```
POST /query?useCaseId=it-service-desk  →  202 { requestId, status: "running" }
GET  /query/{requestId}                →  202 while running, 200 when done
```

---

## Building a `strands` use case

Use `strands` when you need flexible tool use that isn't expressible as Bedrock Agent action groups — web research, multi-source aggregation, code execution, or custom business logic.

**1. Implement the agent Lambda**

The Strands Lambda lives in `services/runtimes/strands/src/handler.py`. Key conventions:
- Return the standard `RuntimeResult` shape: `{answer, sources, chunks, inputTokens, outputTokens}`
- Include retrieved chunks in `chunks` so the judge can verify grounding
- Call `inbound-rag` Lambda directly for Accelerator RAG tool

**2. Enforce RAG-only if required**

- Do not register web search tools with the agent
- Set `judgeGroundingMode: "rag"` — any response without returned chunks triggers HITL
- Add to the agent system prompt: `You MUST use only the knowledge base to answer questions.`

**3. MCP tools (AgentCore Runtime only)**

Two tool-source modes, controlled by config:

- **`mcpServers[]`** — direct MCP connections; a CDK redeploy is needed to add or change tools
- **AgentCore Gateway** (`agentcoreGatewayId`) — managed tool registry; tools change without any CDK redeploy. See [docs/architecture/agentcore.md](../architecture/agentcore.md) for the full switching guide.

**4. AgentCore Runtime vs Lambda**

Each `strands` use case runs in one of two places, chosen by its registry record:

| Mode | How to choose it | When to use |
|---|---|---|
| **Its own agent Lambda** | Set `strandsAgentFunctionName` to the Lambda (the `StrandsUseCase` construct does this) | Agents with their own tools and prompt in code, short-running (<15 min) |
| **Shared AgentCore Runtime container** | Leave `strandsAgentFunctionName` out | Long-running agents, AgentCore Memory, MCP tools |

To deploy as AgentCore Runtime, build the image and push it to ECR, then update the Runtime. The full steps, including the ECR login and why `cdk deploy` alone doesn't pick up a new image, are in [AgentCore Container Deployment](../runbooks/agentcore-container-deployment.md):
```bash
ECR_URI={ACCOUNT}.dkr.ecr.{REGION}.amazonaws.com/accelerator-strands-runtime
aws ecr get-login-password --region {REGION} | docker login --username AWS --password-stdin $ECR_URI
docker build -t ${ECR_URI}:latest ./src/services/runtimes/strands
docker push ${ECR_URI}:latest
```

**5. Register the use case**

```bash
curl -X POST https://{API_ENDPOINT}/registry \
  -H "Authorization: Bearer {TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{
    "useCaseId": "research-assistant",
    "displayName": "Research Assistant",
    "category": "Research",
    "runtime": "strands",
    "judgeGroundingMode": "rag",
    "judgeConfidenceThreshold": 3,
    "enableSemanticCache": false
  }'
```

---

## Building a `pipeline` use case

A pipeline chains multiple use cases sequentially. Each step receives the original query plus the accumulated output from previous steps as context.

**How context flows between steps:**

```
Step 1 (research-assistant)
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

Chunks from **all** steps are passed to the LLM-as-Judge — grounding is verified across the full pipeline.

**Constraints:**
- Nested pipelines are not allowed
- Each step must be an existing registered use case with runtime `simple-rag`, `bedrock-agent`, or `strands`
- Pipelines always run asynchronously via Step Functions

### CDK construct: `MultiAgentPipeline`

```typescript
import { MultiAgentPipeline } from "../constructs";

new MultiAgentPipeline(this, "ResearchPipeline", {
  useCaseId:   "research-pipeline",
  displayName: "Research Pipeline",
  description: "Researches, analyses, and summarises complex topics across three agents",
  category:    "Research",

  pipeline: [
    { stepId: "research",     useCaseId: "research-assistant", description: "Find relevant information in the knowledge base" },
    { stepId: "policy-check", useCaseId: "policy-checker",     description: "Identify any policy constraints relevant to the findings" },
    { stepId: "summarise",    useCaseId: "hr-assistant",        description: "Write a concise executive summary for the user" },
  ],

  judgeGroundingMode:       "rag",
  judgeConfidenceThreshold: 3,
  registryTable: fo.useCaseRegistryTable,
});
```

`PipelineStep` props:

| Prop | Type | Description |
|---|---|---|
| `stepId` | string | Unique step identifier (shown in context headers to later steps) |
| `useCaseId` | string | Must be an already-registered non-pipeline use case |
| `description` | string | Injected as `Your task for this step:` |

### REST API registration

```bash
curl -X POST https://{API_ENDPOINT}/registry \
  -H "Authorization: Bearer {TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{
    "useCaseId": "research-pipeline",
    "displayName": "Research Pipeline",
    "runtime": "pipeline",
    "pipeline": [
      { "stepId": "research",     "useCaseId": "research-assistant", "description": "Find relevant background information" },
      { "stepId": "policy-check", "useCaseId": "policy-checker",     "description": "Identify policy constraints" },
      { "stepId": "summarise",    "useCaseId": "hr-assistant",        "description": "Write an executive summary" }
    ],
    "judgeGroundingMode": "rag",
    "judgeConfidenceThreshold": 3
  }'
```

---

## Real-time results: WebSocket push

All three async runtimes return HTTP 202 immediately, unless the answer comes from the use case's semantic cache, when they return `200` with `"cached": true`. Without WebSocket, clients must poll `GET /query/{requestId}`. The Accelerator WebSocket API eliminates polling.

### When it's available

The WebSocket API only exists where it can be secured. API Gateway can't make a WebSocket API private and AWS WAF can't be attached to one, so it isn't created with `networkMode` `private` or `private-alb-waf`, nor with `authMode: "api-key"`, which has no per-user identity to tie a connection to. There, clients poll `GET /query/{requestId}`. The `WsApiUrl` stack output only exists when it's created.

### How to use it

**Step 1 — Connect** to the WebSocket URL (exported as `AcceleratorOrchestration-{env}.WsApiUrl`), signed in the same way as the REST API:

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
curl -X POST "https://{API_ENDPOINT}/query?useCaseId=research-assistant" \
  -H "Authorization: Bearer {TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{
    "query": "Summarise the key findings from the 2024 annual report",
    "connectionId": "abc123def456"
  }'
# Returns immediately: { "requestId": "uuid", "status": "running" }
```

**Step 3 — Receive the result:**

```json
{
  "type":       "result",
  "requestId":  "uuid",
  "useCaseId":  "research-assistant",
  "answer":     "The 2024 annual report highlights...",
  "sources":    ["s3://accelerator-knowledge-.../annual-report-2024.pdf"],
  "judgeScore": 4,
  "status":     "COMPLETED"
}
```

If escalated to HITL:
```json
{ "type": "result", "requestId": "uuid", "status": "ESCALATED",
  "message": "This response has been escalated for human review." }
```

**The `connectionId` must be one you opened.** The router only pushes to a connection opened by the same signed-in user as the query; any other `connectionId` is ignored (logged as `ws_connection_not_owned`), and you get the result by polling as if you'd sent none.

**The `connectionId` is optional.** If omitted, the API behaves exactly as before — async requests return 202 and you poll. Include it only when you want push delivery.

### Streaming tokens (simple-rag and bedrock-agent)

`simple-rag` and `bedrock-agent` support token-by-token streaming. Two ways to enable it:

**Per-request** — include `connectionId` in the POST body (streaming activates automatically when a connection is present):
```bash
curl -X POST "https://{API_ENDPOINT}/query?useCaseId=hr-assistant" \
  -d '{ "query": "...", "connectionId": "abc123def456" }'
```

**Per-use-case** — set `enableStreaming: true` in the registry record so all requests to that use case stream by default when a `connectionId` is provided:
```bash
curl -X POST https://{api}/registry \
  -d '{ "useCaseId": "hr-assistant", "runtime": "simple-rag", "enableStreaming": true, ... }'
```

Token chunks arrive on the WebSocket connection as the model generates them, followed by the final result:
```json
{ "type": "chunk",  "text": "The annual " }
{ "type": "chunk",  "text": "leave policy..." }
{ "type": "done",   "inputTokens": 512, "outputTokens": 128 }
{ "type": "result", "requestId": "uuid", "answer": "...", "judgeScore": 4, "status": "COMPLETED" }
```

`strands` and `pipeline` do not support token streaming — they push the final result only when execution completes.

---

## Configuring the LLM-as-Judge

Every response passes through the judge before delivery. The judge scores 1–5 and escalates to HITL if below `judgeConfidenceThreshold`.

### Grounding modes

| `judgeGroundingMode` | What the judge checks | Use when |
|---|---|---|
| `"rag"` (default) | Every claim must be present in the retrieved source chunks | Any use case where answers must come from documents only |
| `"coherence"` | Answer is relevant, consistent, and free of obvious errors. No document verification. | Use cases that intentionally draw on model knowledge (coding assistant, general Q&A) |

`judgeGroundingMode` decides *whether* answers must come from documents. *Which* documents the judge checks them against is the deployment-wide `judgeGroundingSource` ([Judge grounding source](../configuration.md#judge-grounding-source)): by default the chunks retrieval found, or an independent Knowledge Base search, which always uses `rag`.

### Confidence thresholds

| Use case type | Recommended threshold |
|---|---|
| Legal, compliance, regulated content | `5` — only pass if every claim is verified |
| HR, policy, internal knowledge | `4` — allow minor paraphrasing |
| General information, low-stakes Q&A | `3` — default |
| Experimental / development | `2` — HITL only on obvious failures |

### Per-use-case judge prompts

For specialised domains, create a custom judge prompt in Bedrock Prompt Management:

```bash
curl -X PUT https://{API_ENDPOINT}/registry/legal-review \
  -H "Authorization: Bearer {TOKEN}" \
  -d '{"judgePromptId": "WXYZ5678IJKL", "judgePromptVersion": "2", "judgeConfidenceThreshold": 5}'
```

The variable `{{useCaseId}}` is available in judge prompts for context.

A custom judge prompt must return the same JSON as the default ones: `score`, `reasoning`, `unsupportedClaims` and `informationMissing`. `informationMissing` is `true` when the answer says any of what was asked isn't in the documents, such as "the policy doesn't mention bereavement leave"; those answers aren't cached. A prompt can return `answersQuestion` (its opposite) instead; one that returns neither has every answer that passes treated as cacheable.

---

## Prompt management

| Approach | Best for |
|---|---|
| Inline `systemPrompt` | Getting started, simple prompts, no versioning needed |
| Bedrock Prompt Management (`promptId` + `promptVersion`) | Production — versioned, testable, updateable without any code or infrastructure change |

### CDK-managed prompts

```typescript
import { AcceleratorPrompt, SimpleRagUseCase } from "../constructs";

const hrPrompt = new AcceleratorPrompt(this, "HrSystemPrompt", {
  name: "accelerator-hr-assistant",
  templateText: [
    "You are a trusted HR assistant for {{useCaseId}}.",
    "Answer ONLY from the provided HR policy documents.",
    "Today is {{date}}. Responding to: {{userName}}.",
  ].join("\n"),
  inputVariables: ["useCaseId", "date", "userName"],
  tags: props.tags,
});

new SimpleRagUseCase(this, "HrAssistant", {
  useCaseId:     "hr-assistant",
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
});
// Then update the live registry (no infrastructure redeploy needed):
// PUT /registry/hr-assistant  { "promptVersion": v2.promptVersion }
```

### Standard prompt variables

| Variable | Value |
|---|---|
| `{{date}}` | Today's date (YYYY-MM-DD UTC) |
| `{{userName}}` | Authenticated user's sub / IAM principal ID |
| `{{useCaseId}}` | Use case slug (e.g. `hr-assistant`) |
| `{{sessionId}}` | Conversation session ID |
| `{{language}}` | BCP-47 language code detected by Comprehend |

### Testing a prompt version before promoting

1. Edit the prompt in the Bedrock console (or update `templateText` in CDK and redeploy)
2. Publish the new version
3. Register a staging clone: `useCaseId: "hr-assistant-staging"`, same `knowledgeIndexName`, new `promptVersion`
4. Run test queries against staging; compare judge scores and sources
5. When satisfied: `PUT /registry/hr-assistant { "promptVersion": "2" }`
6. Delete the staging entry

The 5-minute `resolve_prompt()` cache means the live use case picks up the new version within 5 minutes — no Lambda or CDK redeployment needed. Use `/test-prompt` in Claude Code to generate these commands automatically.

---

## Cost budgets

The `CostEnforcer` checks three budget tiers on every request before any Bedrock call is made. When any budget is exhausted the request is rejected with HTTP 429 — no tokens are consumed and no Bedrock call is attempted.

| Budget | Config key | Scope | Default |
|---|---|---|---|
| Global | `globalDailyTokenBudget` | All users, all use cases combined | 5,000,000 |
| Per-user | `perUserDailyTokenBudget` | One user across all use cases | 100,000 |
| Per-use-case | `dailyTokenBudget` (registry field) | All users for one use case | None |

All three budgets reset at UTC midnight.

### Setting global and per-user budgets

Configure in `infra/config/env.dev.json` before deploying:

```json
{
  "globalDailyTokenBudget": 5000000,
  "perUserDailyTokenBudget": 100000
}
```

Changes require a CDK redeployment (`cdk deploy AcceleratorOrchestration-dev`). For an emergency increase without a redeploy, update `globalDailyTokenBudget` in the AppConfig hosted configuration — the Lambda picks up the change within 60 seconds.

### Setting a per-use-case budget

A per-use-case budget caps total spend for one use case regardless of which user is making the request. Set or update via the registry API — no redeployment needed:

```bash
curl -X PUT https://{api}/registry/hr-assistant \
  -H "Authorization: Bearer {token}" \
  -d '{"dailyTokenBudget": 500000}'
```

Omit `dailyTokenBudget` (or set it to `0`) to remove the cap.

### Monitoring usage

Budget counters live in the `accelerator-cost-budgets` DynamoDB table, keyed by scope and UTC date:

| Budget key | Scope |
|---|---|
| `global:{date}` | Platform-wide daily total |
| `user:{userId}:{date}` | Per-user daily total |
| `usecase:{useCaseId}:{date}` | Per-use-case daily total |

See the [Cost Budget Exhaustion runbook](../runbooks/cost-budget-exhaustion.md) for investigation and remediation steps when users hit 429 errors.

---

## Updating and versioning agents

| What changed | How to update | Requires redeploy? |
|---|---|---|
| System prompt text | Bump `promptVersion` in Bedrock Prompt Management, update registry via `PUT` | No |
| Agent instructions (Bedrock Agent) | Create new agent version in Bedrock console, update alias to point to it | No |
| Judge prompt | Bump version in Bedrock Prompt Management, update `judgePromptVersion` in registry | No |
| Knowledge base documents | Upload new docs to S3 — ingestion is automatic | No |
| Confidence threshold | `PUT /registry/{useCaseId}` with new `judgeConfidenceThreshold` | No |
| New Lambda runtime code (Strands) | Deploy new Lambda version, update alias, update `strandsAgentFunctionName` in registry | Lambda only (not CDK stacks) |
| New action group on Bedrock Agent | Add in console or CDK, create new agent version, update alias | No |
| New runtime type | Requires CDK changes | Yes |
| Add / remove a pipeline step | `PUT /registry/{useCaseId}` with updated `pipeline` array | No |
| Switch to Intelligent Prompt Routing | Update `bedrockModelId` to a routing profile ARN in `env.dev.json`, redeploy orchestration stack — see [guides/intelligent-prompt-routing.md](intelligent-prompt-routing.md) | Yes (env var change) |
