# Getting Started — Example Use Cases

Four minimal examples, one per runtime. The `bedrock-agent` one is legacy and only works in accounts that already use Bedrock Agents. Each is self-contained and designed to work immediately after a standard Accelerator deploy. They are intentionally simple — the goal is to show each runtime working, not to cover every feature.

Prerequisites for all examples:
- Accelerator deployed (`cdk deploy --all --context env=dev`)
- `API_ENDPOINT` and `TOKEN` set in your shell (see README Getting Started)

> **Optional shortcut:** `cdk deploy AcceleratorUseCases-dev --context env=dev` registers the `simple-rag`, `strands` and `pipeline` examples automatically (the `bedrock-agent` one too with `"deployBedrockAgentExample": true`). Use it for a quick demo only — do not deploy it in production. The manual registration steps below show how to do the same thing via the API.

---

## 1. `simple-rag` — HR Assistant

**What it shows:** the end-to-end document Q&A path — the most common Accelerator pattern.

Upload a PDF or text file to S3 and the ingestion Lambda chunks it, embeds it, and indexes it into the vector store automatically. On each query, the platform retrieves the most relevant chunks via kNN search, passes them to the LLM as grounding context, scores the response with LLM-as-Judge, and caches high-confidence answers in the semantic cache so repeated questions are served instantly without a Bedrock call. Conversation memory is maintained per session so follow-up questions resolve against earlier turns. This example exercises the full synchronous request path: pre-validation → cache lookup → retrieval → inference → judge → cache store → audit log.

### Register the use case

```bash
curl -X POST https://{API_ENDPOINT}/registry \
  -H "Authorization: Bearer {TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{
    "useCaseId": "hr-assistant",
    "displayName": "HR Policy Assistant",
    "runtime": "simple-rag",
    "knowledgeIndexName": "hr-knowledge",
    "systemPrompt": "You are an HR assistant. Answer questions about company policies accurately and concisely. Only use information from the provided documents.",
    "judgeConfidenceThreshold": 4,
    "enableSemanticCache": true
  }'
```

### Upload the sample document

```bash
aws s3 cp docs/examples/sample-documents/hr-policy.txt \
  s3://accelerator-knowledge-{account}-{region}/documents/hr-knowledge/
```

Ingestion runs automatically within ~30 seconds. The document is chunked, embedded, and indexed into the `hr-knowledge` OpenSearch Serverless or S3 Vectors index.

### Query it

```bash
curl -X POST https://{API_ENDPOINT}/query \
  -H "Authorization: Bearer {TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{"query": "How many days of annual leave do I get?", "useCaseId": "hr-assistant"}'
```

Expected response:

```json
{
  "requestId": "...",
  "answer": "Full-time employees receive 25 days of annual leave per calendar year...",
  "sources": ["s3://.../hr-policy.txt"],
  "judgeScore": 4,
  "sessionId": "..."
}
```

Try follow-up questions in the same session to see conversation memory:

```bash
curl -X POST https://{API_ENDPOINT}/query \
  -H "Authorization: Bearer {TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{"query": "What about carry-over?", "useCaseId": "hr-assistant", "sessionId": "{sessionId from above}"}'
```

---

## 2. `bedrock-agent` — Contract Review Agent (legacy)

> **Legacy.** Bedrock Agents Classic is in maintenance mode: accounts that haven't used Bedrock Agents in the past 12 months can't create an agent. Skip this example unless your account already has Bedrock Agents ([ADR-020](../architecture/adr/ADR-020-bedrock-agent-runtime-legacy.md)); [example 3](#3-strands--research-assistant) shows the recommended agent runtime.

**What it shows:** how the platform delegates to a fully managed Bedrock Agent and handles the async execution pattern.

Unlike `simple-rag`, where the platform drives retrieval and inference itself, the `bedrock-agent` runtime hands the request to a Bedrock Agent and gets out of the way. The agent manages its own reasoning loop — deciding when to query knowledge bases, call action groups, or return a final answer. Because agents can take seconds to minutes to complete, the platform returns `202 Accepted` immediately and writes the result to DynamoDB when the agent finishes; clients poll `GET /query/{requestId}` until `status` is `COMPLETED`. This is the pattern to use when the agent already exists in Bedrock (with its own KB and action groups) and you want to put the Accelerator's auth, cost tracking, and quality layer in front of it without reimplementing the agent logic.

This example requires a pre-existing Bedrock Agent. If you do not have one, create a minimal agent in the Bedrock console — no action groups or knowledge bases are needed to verify the integration.

### Create a minimal Bedrock Agent (console)

1. Bedrock console → Agents → Create agent
2. Name: `accelerator-contract-agent`, model: any Claude model
3. Instructions: `You are a helpful assistant. Answer the user's question clearly.`
4. Create an alias — note the Agent ID and Alias ID

### Register the use case

```bash
curl -X POST https://{API_ENDPOINT}/registry \
  -H "Authorization: Bearer {TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{
    "useCaseId": "contract-review",
    "displayName": "Contract Review Agent",
    "runtime": "bedrock-agent",
    "bedrockAgentId": "{your-agent-id}",
    "bedrockAgentAliasId": "{your-alias-id}"
  }'
```

### Query it

```bash
curl -X POST https://{API_ENDPOINT}/query \
  -H "Authorization: Bearer {TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{"query": "What are the key risks in a fixed-price contract?", "useCaseId": "contract-review"}'
```

The response is `202 Accepted` with a `requestId`. Poll for the result:

```bash
curl https://{API_ENDPOINT}/query/{requestId} \
  -H "Authorization: Bearer {TOKEN}"
```

Poll until `status` is `COMPLETED`, `ESCALATED` or `FAILED`; until then it answers `202` with `RUNNING`. With `COMPLETED`, the `answer` field contains the agent's response; `ESCALATED` means it went to human review, and `FAILED` comes with an `error`.

---

## 3. `strands` — Research Assistant

**What it shows:** building a custom agent with your own tool definitions, multi-step reasoning, and long-term memory that persists across sessions.

The `strands` runtime runs a Strands agent inside an AgentCore container. Unlike `bedrock-agent`, where the agent is a managed Bedrock resource, here the agent logic lives in Python code you write and deploy — tool definitions, retrieval strategy, and reasoning structure are all under your control. The Research Assistant demonstrates three things that `simple-rag` cannot do: it can call multiple tools in sequence before producing an answer, it can synthesise information across several retrieval steps rather than one, and it uses AgentCore Memory to retain facts about the user across sessions (preferences, past queries, user-specific context). Like `bedrock-agent`, it executes asynchronously and clients poll for the result. This is the runtime to choose when you need agent behaviour that goes beyond single-pass RAG but want to write the agent logic yourself rather than configure it in the Bedrock console.

Registered without `strandsAgentFunctionName`, the use case runs in the Strands container on AgentCore Runtime, which the standard deploy creates — no extra steps required. The agent searches the knowledge base through `inbound-rag` and returns the standard response shape so LLM-as-Judge can verify grounding. To run a use case in your own agent Lambda instead, set `strandsAgentFunctionName` to it (see [building a `strands` use case](../guides/building-use-cases.md#building-a-strands-use-case)).

### Upload the sample document (if not done already)

```bash
aws s3 cp docs/examples/sample-documents/hr-policy.txt \
  s3://accelerator-knowledge-{account}-{region}/documents/hr-knowledge/
```

### Register the use case

```bash
curl -X POST https://{API_ENDPOINT}/registry \
  -H "Authorization: Bearer {TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{
    "useCaseId": "research-assistant",
    "displayName": "Research Assistant",
    "runtime": "strands",
    "judgeGroundingMode": "coherence",
    "enableSemanticCache": false
  }'
```

### Query it

```bash
curl -X POST https://{API_ENDPOINT}/query \
  -H "Authorization: Bearer {TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{"query": "Summarise the main arguments for and against remote working", "useCaseId": "research-assistant"}'
```

Poll `GET /query/{requestId}` for the result as with `bedrock-agent`.

---

## 4. `pipeline` — HR Policy Q&A with Summary

**What it shows:** chaining multiple use cases in sequence, where each step's output feeds the next as grounding context.

The `pipeline` runtime runs a list of use cases one after another using the same Step Functions execution that powers async agent responses. Each step receives the previous step's answer as additional context, so later steps can reframe, reformat, or extend earlier ones without repeating the retrieval. In this example, `hr-assistant` retrieves the relevant policy and drafts a factual answer; `hr-summarizer` takes that draft and rewrites it as a polished, concise employee communication. LLM-as-Judge runs once on the final step's output rather than on every intermediate step. The pipeline is declared in the registry entry — no code changes are needed to add or reorder steps. This is the pattern to use for multi-stage document workflows: retrieve → validate → summarise, or draft → review → format, where each stage is a separately tunable use case.

This example chains `hr-assistant` → `hr-summarizer`. `hr-assistant` was registered in Example 1. Register the summariser step first, then create the pipeline use case.

### Register the sub-use-cases

```bash
# hr-assistant was registered in Example 1; register the summariser step:
curl -X POST https://{API_ENDPOINT}/registry \
  -H "Authorization: Bearer {TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{
    "useCaseId": "hr-summarizer",
    "displayName": "HR Policy Summariser",
    "runtime": "simple-rag",
    "knowledgeIndexName": "hr-knowledge",
    "systemPrompt": "Reformat the following information into a concise, professional executive summary. Use the provided context only.",
    "enableSemanticCache": false
  }'
```

### Register the pipeline

```bash
curl -X POST https://{API_ENDPOINT}/registry \
  -H "Authorization: Bearer {TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{
    "useCaseId": "hr-policy-with-summary",
    "displayName": "HR Policy Q&A with Summary",
    "runtime": "pipeline",
    "pipeline": [
      {"stepId": "retrieve",  "useCaseId": "hr-assistant",  "description": "Retrieve relevant policy information"},
      {"stepId": "summarise", "useCaseId": "hr-summarizer", "description": "Format the answer as a professional summary"}
    ]
  }'
```

It assumes the HR document has already been uploaded (see Example 1).

### Query it

```bash
curl -X POST https://{API_ENDPOINT}/query \
  -H "Authorization: Bearer {TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{"query": "What is the process if I need more than 5 days sick leave?", "useCaseId": "hr-policy-with-summary"}'
```

The response is `202 Accepted`. Poll for the result:

```bash
curl https://{API_ENDPOINT}/query/{requestId} \
  -H "Authorization: Bearer {TOKEN}"
```

The `answer` is the output of the final step (`hr-summarizer`) — a professionally formatted version of the `hr-assistant` response. The `sources` field reflects the documents retrieved in step 1.

### What's happening internally

```
agent-dispatcher → pipeline-executor
  → step 1: hr-assistant (simple-rag) — retrieves chunks, generates draft answer
  → step 2: hr-summarizer (simple-rag) — receives draft answer as context, reformats it
async-postprocessor → llm-judge (on final output) → accelerator-async-results
```

---

## Next steps

- Add your own documents: upload to `s3://accelerator-knowledge-{account}-{region}/documents/{indexName}/`
- Register additional use cases via `POST /registry` — no redeploy needed
- See [docs/guides/building-use-cases.md](../guides/building-use-cases.md) for the full configuration reference
- See [docs/architecture/runtimes.md](../architecture/runtimes.md) for a side-by-side comparison of all four runtimes
