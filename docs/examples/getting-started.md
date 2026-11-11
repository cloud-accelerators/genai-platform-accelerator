# Getting Started — Example Use Cases

Three minimal examples, one per runtime. Each is self-contained and designed to work immediately after a standard Accelerator deploy. They are intentionally simple — the goal is to show each runtime working, not to cover every feature.

Prerequisites for all examples:
- The five core stacks deployed (README, Getting Started step 5)
- `API_ENDPOINT` and `TOKEN` set in your shell (see README Getting Started)

> **Optional shortcut:** the optional UseCases stack (`GenaiAcceleratorUseCases-<env>` by default) registers similar `simple-rag`, `strands` and `pipeline` examples from CDK code. See [4. Try the examples with the UseCases stack](#4-try-the-examples-with-the-usecases-stack). Use it for a quick demo only — do not deploy it in production. The manual registration steps below show how to do the same thing via the API.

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
  s3://genai-accelerator-knowledge-{account}-{region}/documents/hr-assistant/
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

## 2. `strands` — Research Assistant

**What it shows:** building a custom agent with your own tool definitions, multi-step reasoning, and long-term memory that persists across sessions.

The `strands` runtime runs a Strands agent inside an AgentCore container. The agent logic lives in Python code you write and deploy — tool definitions, retrieval strategy, and reasoning structure are all under your control. The Research Assistant demonstrates three things that `simple-rag` cannot do: it can call multiple tools in sequence before producing an answer, it can synthesise information across several retrieval steps rather than one, and it uses AgentCore Memory to retain facts about the user across sessions (preferences, past queries, user-specific context). Like `bedrock-agent`, it executes asynchronously and clients poll for the result. This is the runtime to choose when you need agent behaviour that goes beyond single-pass RAG but want to write the agent logic yourself rather than configure it in the Bedrock console.

Registered without `strandsAgentFunctionName`, the use case runs in the Strands container on AgentCore Runtime, which the standard deploy creates — no extra steps required. The agent searches the knowledge base through `inbound-rag` and returns the standard response shape so LLM-as-Judge can verify grounding. To run a use case in your own agent Lambda instead, set `strandsAgentFunctionName` to it (see [building a `strands` use case](../guides/building-use-cases.md#building-a-strands-use-case)).

### Upload the sample document

Each use case searches its own [knowledge index](../guides/building-use-cases.md#knowledge-indexes), so upload the document again for this one:

```bash
aws s3 cp docs/examples/sample-documents/hr-policy.txt \
  s3://genai-accelerator-knowledge-{account}-{region}/documents/research-assistant/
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

It returns `202` with a `requestId`. Poll `GET /query/{requestId}` until `status` is `COMPLETED`.

---

## 3. `pipeline` — HR Policy Q&A with Summary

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
async-postprocessor → llm-judge (on final output) → genai-accelerator-async-results
```

---

## 4. Try the examples with the UseCases stack

**What it shows:** the CDK constructs at work. The optional UseCases stack registers five use cases from code instead of API calls, and deploys the Strands agent Lambda one of them needs:

| Use case | Runtime | What it does |
|---|---|---|
| `hr-assistant` | `simple-rag` | Answers HR questions from its index, with a system prompt kept in Bedrock Prompt Management |
| `research-assistant` | `strands` | Runs in its own agent Lambda ([handler](../../src/services/use-cases/research-assistant/src/handler.py)), which searches its index as a tool |
| `hr-summarizer` | `simple-rag` | Rewrites a draft answer for an employee; used as the second pipeline step |
| `hr-policy-with-summary` | `pipeline` | `hr-assistant`, then `hr-summarizer` |
| `general-assistant` | `strands` | Runs in the shared AgentCore container with only a system prompt, answering general questions from the model's own knowledge; the judge is off, since no documents back its answers |

The stack registers `hr-assistant` and `research-assistant` itself, so don't also register them by hand from the examples above.

Set these from the repository root, in the virtual environment. `APP` is your `appName`, and `STACK` the start of every stack name (`genai-accelerator` and `GenaiAccelerator` by default):

```bash
export AWS_PAGER=""
ENV=dev
REGION=$(node -p "require('./src/infra/config/env.${ENV}.json').region")
APP=$(node -p "require('./src/infra/config/env.${ENV}.json').appName || 'genai-accelerator'")
STACK=$(node -p "'${APP}'.split('-').map(p => p[0].toUpperCase() + p.slice(1)).join('')")
out() { aws cloudformation describe-stacks --region ${REGION} --stack-name $1 \
          --query "Stacks[0].Outputs[?OutputKey=='$2'].OutputValue" --output text; }
API=$(out ${STACK}Orchestration-${ENV} ApiEndpoint); API=${API%/}
BUCKET=$(out ${STACK}Foundation-${ENV} KnowledgeBucketName)
```

Then set `TOKEN` for a test user, as in [A test user for scripts](../runbooks/managing-users.md#a-test-user-for-scripts).

### Deploy

Docker must be running: the agent Lambda is bundled with its Python packages.

```bash
cd src/infra && npx cdk deploy GenaiAcceleratorUseCases-dev --context env=dev && cd ../..
```

### Upload the sample document

The stack registers the use cases but adds no documents. `hr-assistant` and `research-assistant` each search their own index, filled from their own folder; `hr-summarizer` needs none.

```bash
aws s3 cp docs/examples/sample-documents/hr-policy.txt s3://${BUCKET}/documents/hr-assistant/hr-policy.txt --region ${REGION}
aws s3 cp docs/examples/sample-documents/hr-policy.txt s3://${BUCKET}/documents/research-assistant/hr-policy.txt --region ${REGION}
sleep 60
aws dynamodb scan --region ${REGION} --table-name ${APP}-ingestion \
  --query "Items[?starts_with(s3Key.S,'documents/hr-assistant/') || starts_with(s3Key.S,'documents/research-assistant/')].[s3Key.S,status.S]" --output text
```

**Expect:** both `COMPLETE`.

To try the nightly evaluation as well, upload the sample golden dataset, which has questions about the same HR policy ([the golden dataset](../guides/deployment.md#after-the-deploy-the-golden-dataset)):

```bash
aws s3 cp src/eval/golden-dataset.jsonl s3://${BUCKET}/eval/golden-dataset.jsonl --region ${REGION}
```

### Ask each one

`hr-assistant` answers straight away:

```bash
curl -sS -X POST "${API}/query?useCaseId=hr-assistant" \
  -H "Authorization: Bearer ${TOKEN}" -H "Content-Type: application/json" \
  -d '{"query":"How many days of annual leave do full-time employees get, and how many can I carry over?"}' | python3 -m json.tool --no-ensure-ascii
```

**Expect:** `200` with 25 days of leave and up to 5 carried over, `sources` listing `documents/hr-assistant/hr-policy.txt`, and a `judgeScore` of 4 or more (the use case escalates below 4).

If anyone asked the same thing, or something close, in the last 24 hours, the answer comes from the semantic cache instead: `"cached": true` and no `judgeScore`. Ask something else about the policy to see it judged, for example "Do part-time employees get annual leave?".

The other two answer asynchronously, so poll for the result:

```bash
ask_async() {
  POSTED=$(curl -sS -X POST "${API}/query?useCaseId=$1" \
    -H "Authorization: Bearer ${TOKEN}" -H "Content-Type: application/json" \
    -d "{\"query\":\"$2\"}")
  if printf '%s\n' "${POSTED}" | grep -q '"cached": true'; then
    printf '%s\n' "${POSTED}" | python3 -m json.tool --no-ensure-ascii
    return
  fi
  RID=$(printf '%s\n' "${POSTED}" | python3 -c 'import json, sys; print(json.load(sys.stdin)["requestId"])')
  echo "requestId ${RID}"
  for i in $(seq 1 36); do
    RESULT=$(curl -sS "${API}/query/${RID}" -H "Authorization: Bearer ${TOKEN}")
    printf '%s\n' "${RESULT}" | grep -q '"RUNNING"' || break
    sleep 5
  done
  printf '%s\n' "${RESULT}" | python3 -m json.tool --no-ensure-ascii
}
ask_async research-assistant "What is the sick leave policy, and what happens if I am off for more than a few days?"
ask_async hr-policy-with-summary "Can I carry over unused annual leave, and how much?"
ask_async general-assistant "In one sentence, what is the difference between gross and net pay?"
```

**Expect:** `"status": "COMPLETED"` for all three. The first two have `"judged": true` and a `judgeScore` of 3 or more; `general-assistant` has `"judged": false` and no score. `hr-policy-with-summary` uses the semantic cache, so a repeat within 24 hours prints the cached answer straight away instead, with `"cached": true`.

- `research-assistant`: 10 days of paid sick leave, self-certification for 1–3 days and a doctor's certificate from 4, with `documents/research-assistant/hr-policy.txt` as the source. The first request after deploying can take half a minute while the agent Lambda starts.
- `hr-policy-with-summary`: a short reply written for an employee, saying up to 5 days carry over and the rest is forfeited on 31 December, with `documents/hr-assistant/hr-policy.txt` as the source.
- `general-assistant`: a one-sentence explanation from the model's own knowledge, with no sources.

`ESCALATED` means the judge scored the answer below the use case's threshold; `FAILED` means a step failed. The testing guide's [When one fails](../guides/testing.md#when-one-fails) table covers both.

### Remove it

Deleting the stack removes the agent Lambda, the prompt and the five registry records. The documents, indexes and the history the requests created stay; the system tests' clean-up script removes them. Without `--delete` it only lists what it found:

```bash
cd src/infra && npx cdk destroy GenaiAcceleratorUseCases-dev --context env=dev && cd ../..
python src/scripts/clean_up_system_test.py dev --use-case hr-assistant --use-case research-assistant --use-case hr-summarizer --use-case hr-policy-with-summary --use-case general-assistant
python src/scripts/clean_up_system_test.py dev --use-case hr-assistant --use-case research-assistant --use-case hr-summarizer --use-case hr-policy-with-summary --use-case general-assistant --delete
```

---

## Next steps

- Add your own documents: upload to `s3://genai-accelerator-knowledge-{account}-{region}/documents/{useCaseId}/`
- Register additional use cases via `POST /registry` — no redeploy needed
- See [docs/guides/building-use-cases.md](../guides/building-use-cases.md) for the full configuration reference
- See [docs/architecture/runtimes.md](../architecture/runtimes.md) for a side-by-side comparison of all three runtimes
