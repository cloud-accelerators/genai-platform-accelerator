# Example use cases

Ten small example use cases, covering all four runtimes, that answer from a sample HR policy, a sample IT service desk guide, a sample travel and expenses policy or a sample airline policy. They work straight after a standard Accelerator deploy, and they're intentionally simple: the goal is to show each runtime working, not to cover every feature.

**They're examples, not production systems.** Their documents, tools and data are made up: the sample policies aren't real policies, the tools return fixed or made-up data from tables of their own, and nothing is paid, booked or sent anywhere real. They show how to use the platform; the platform itself is the five core stacks. Don't deploy the example stacks (UseCases, ExampleTools, ExampleFrontends) to production, and build your own use cases and tools on your own documents and systems.

There are two ways to set them up. Use one or the other, since both register use cases with the same IDs:

- **By hand, through the API** (sections 1–3, one section per runtime): registers four of the ten: all except `general-assistant`, `hr-policy-agent`, `it-service-desk`, `expenses-assistant` and the two airline assistants.
- **With the optional UseCases stack** (section 4): registers seven from CDK code, with two of them set up differently; `expenses-assistant` when the deployment has the ExampleTools stack's mock MCP server in `mcpServers`; `airline-assistant` and `airline-assistant-managed` when it has `agentcoreGatewayId`, the ExampleTools stack's Gateway, to which the stack adds the airline's tools; and `hr-quick-answers` when it defines prompt routers. It's for demos only; don't deploy it in production.

| Use case | Runtime | By hand (sections 1–3) | UseCases stack (section 4) |
|---|---|---|---|
| `airline-assistant` | `strands` | Not included | A customer assistant for a made-up airline, Example Air, in the shared AgentCore container: answers from the sample airline policy, gets flight status, and shows and changes the signed-in user's own bookings with tools that act for that user alone ([ADR-025](../architecture/adr/ADR-025-caller-identity-for-tools.md)); only with `agentcoreGatewayId` |
| `airline-assistant-managed` | `managed-agent` | Not included | The same assistant, with the same tools and documents, on the AgentCore Harness; also left out when `managedAgentRuntime` is `false` |
| `expenses-assistant` | `strands` | Not included | An agent in the shared AgentCore container that follows the sample travel and expenses policy and takes the daily allowance, currency conversion and mileage rates from an MCP server; only with the ExampleTools stack's mock MCP server in `mcpServers` ([the example MCP server](#the-example-mcp-server)) |
| `general-assistant` | `strands` | Not included | An agent in the shared AgentCore container answering from the model's own knowledge, with the judge off, since no documents back its answers |
| `hr-assistant` | `simple-rag` | Answers from the HR policy, with its system prompt written inline | The same, with its system prompt kept in Bedrock Prompt Management |
| `hr-policy-agent` | `managed-agent` | Not included | An agent defined only by settings, run on the deployment's AgentCore Harness, searching `hr-assistant`'s documents; left out when `managedAgentRuntime` is `false` |
| `hr-policy-with-summary` | `pipeline` | `hr-assistant`, then `hr-summarizer` | The same |
| `hr-quick-answers` | `simple-rag` | Not included | Answers from `hr-assistant`'s documents through the deployment's first prompt router, which picks the cheaper of its two models when it can; only when `promptRouters` is set ([Intelligent Prompt Routing](../guides/intelligent-prompt-routing.md)). When the first router is removed, deploying the UseCases stack moves it to the next, or deletes it when none is left |
| `hr-summarizer` | `simple-rag` | Rewrites a draft answer for an employee; registered in section 3 as the pipeline's second step | The same |
| `it-service-desk` | `managed-agent` | Not included | The kind of agent once built on Bedrock Agents, defined only by settings: answers from the sample IT service desk guide and, with the ExampleTools stack's Gateway as `agentcoreGatewayId`, gets the desk's opening hours from its `get_office_hours` tool; left out when `managedAgentRuntime` is `false` |
| `research-assistant` | `strands` | An agent in the shared AgentCore container, searching its documents | An agent in its own Lambda ([handler](../../src/services/use-cases/research-assistant/src/handler.py)), with its own code and tools |

## Before you start

You need the five core stacks deployed (README, Getting Started step 5).

Set these from the repository root, in the virtual environment (`dev` is the environment; use yours). The `eval` line sets `ENV`, `REGION`, `APP` (your `appName`, which starts every resource name) and `STACK` (the start of every stack name) from your config:

```bash
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py dev --shell)"
out() { aws cloudformation describe-stacks --region ${REGION} --stack-name $1 \
          --query "Stacks[0].Outputs[?OutputKey=='$2'].OutputValue" --output text; }
API=$(out ${STACK}Orchestration-${ENV} ApiEndpoint); API=${API%/}
BUCKET=$(out ${STACK}Foundation-${ENV} KnowledgeBucketName)
```

Then set `TOKEN` for a test user in an administrator group, since only administrators can register use cases, as in [A test user for scripts](../runbooks/managing-users.md#a-test-user-for-scripts).

`strands` and `pipeline` use cases answer asynchronously: a question returns `202` with a `requestId`, and you poll `GET /query/{requestId}` for the answer. This function asks a question and polls until the answer is ready, or prints a cached answer straight away:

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
```

---

## 1. `simple-rag` — HR Assistant

**What it shows:** the end-to-end document Q&A path — the most common Accelerator pattern.

Upload a PDF or text file to S3 and the ingestion Lambda chunks it, embeds it, and indexes it into the vector store automatically. On each query, the platform retrieves the most relevant chunks via kNN search, passes them to the LLM as grounding context, scores the response with LLM-as-Judge, and caches high-confidence answers in the semantic cache so repeated questions are served instantly without a Bedrock call. Conversation memory is maintained per session so follow-up questions resolve against earlier turns. This example exercises the full synchronous request path: pre-validation → cache lookup → retrieval → inference → judge → cache store → audit log.

### Register the use case

If you registered `hr-assistant` in the README's Getting started (step 6), this returns `409`: skip to uploading the document.

```bash
curl -sS -X POST "${API}/registry" \
  -H "Authorization: Bearer ${TOKEN}" -H "Content-Type: application/json" \
  -d '{
    "useCaseId": "hr-assistant",
    "displayName": "HR Policy Assistant",
    "runtime": "simple-rag",
    "allowedGroups": ["*"],
    "systemPrompt": "You are an HR assistant. Answer questions about company policies accurately and concisely. Only use information from the provided documents.",
    "judgeConfidenceThreshold": 4,
    "enableSemanticCache": true
  }'
```

Without a `knowledgeIndexName`, the use case's [knowledge index](../guides/building-use-cases.md#knowledge-indexes) is named after it: `hr-assistant`.

### Upload the sample document

```bash
aws s3 cp docs/examples/sample-documents/hr-policy.txt s3://${BUCKET}/documents/hr-assistant/hr-policy.txt --region ${REGION}
```

Ingestion runs automatically within about 30 seconds: the document is chunked, embedded and indexed into the `hr-assistant` index in OpenSearch Serverless or S3 Vectors.

### Query it

```bash
curl -sS -X POST "${API}/query?useCaseId=hr-assistant" \
  -H "Authorization: Bearer ${TOKEN}" -H "Content-Type: application/json" \
  -d '{"query":"How many days of annual leave do I get?"}' | python3 -m json.tool --no-ensure-ascii
```

Expected response:

```json
{
  "requestId": "...",
  "answer": "Full-time employees receive 25 days of annual leave per calendar year...",
  "sources": ["documents/hr-assistant/hr-policy.txt"],
  "judged": true,
  "judgeScore": 4,
  "sessionId": "..."
}
```

A score below 4, the use case's confidence threshold, sends the answer to human review instead. Ask a follow-up in the same session to see conversation memory, putting in the `sessionId` from the first answer:

```bash
SESSION=paste-the-sessionId-here
curl -sS -X POST "${API}/query?useCaseId=hr-assistant" \
  -H "Authorization: Bearer ${TOKEN}" -H "Content-Type: application/json" \
  -d "{\"query\":\"What about carry-over?\",\"sessionId\":\"${SESSION}\"}" | python3 -m json.tool --no-ensure-ascii
```

---

## 2. `strands` — Research Assistant

**What it shows:** an agent that decides for itself when and what to search, and remembers things about the user across sessions.

The `strands` runtime runs a Strands agent. Registered without `strandsAgentFunctionName`, as here, the use case runs in the shared Strands container on AgentCore Runtime, which the standard deploy creates — no code and no extra steps. Its tools are a search of the use case's knowledge index through `inbound-rag`, which it can use several times, with its own queries, before it answers, and the tools of the MCP servers and AgentCore Gateway targets its `allowedTools` names, here none. It uses AgentCore Memory to keep what it learns about the user, such as their preferences, across sessions. Like every `strands` use case it answers asynchronously.

To give an agent tools of your own, there are two ways:

- **Without code:** connect MCP servers (`mcpServers`) or an AgentCore Gateway (`agentcoreGatewayId`) to the deployment, and name them in the agent's `allowedTools`, such as `["gateway:office-hours"]`. [AgentCore Gateway](../architecture/agentcore.md#agentcore-gateway) explains how, and how to try it with the example Gateway on a dev deployment.
- **In code:** write the agent as its own Lambda, with its tools as Python functions, and set `strandsAgentFunctionName` ([building a `strands` use case](../guides/building-use-cases.md#building-a-strands-use-case)). The UseCases stack's `research-assistant` does that ([section 4](#4-try-the-examples-with-the-usecases-stack)). An agent in its own Lambda gets only the tools in its code, not the deployment's MCP servers or Gateway.

### Upload the sample document

Each use case searches its own [knowledge index](../guides/building-use-cases.md#knowledge-indexes), so upload the document again for this one:

```bash
aws s3 cp docs/examples/sample-documents/hr-policy.txt s3://${BUCKET}/documents/research-assistant/hr-policy.txt --region ${REGION}
```

### Register the use case

```bash
curl -sS -X POST "${API}/registry" \
  -H "Authorization: Bearer ${TOKEN}" -H "Content-Type: application/json" \
  -d '{
    "useCaseId": "research-assistant",
    "displayName": "Research Assistant",
    "runtime": "strands",
    "allowedGroups": ["*"],
    "allowedTools": [],
    "judgeGroundingMode": "grounded",
    "judgeConfidenceThreshold": 3,
    "enableSemanticCache": false
  }'
```

This agent answers only from its knowledge base, so the judge stays on and checks its answer against what its searches returned. For an agent that uses other tools, turn the judge off ([Configuring the LLM-as-Judge](../guides/building-use-cases.md#configuring-the-llm-as-judge)). The semantic cache is off because an agent's answer can depend on what it remembers about the user.

### Query it

```bash
ask_async research-assistant "What is the remote working policy, and who has to approve working fully remotely?"
```

**Expect:** `"status": "COMPLETED"`, up to 3 days a week remotely with fully remote arrangements needing VP-level sign-off, `documents/research-assistant/hr-policy.txt` as the source, and `"judged": true` with a `judgeScore` of 3 or more.

---

## 3. `pipeline` — HR Policy Q&A with Summary

**What it shows:** chaining use cases in sequence, where each step's answer feeds the next.

The `pipeline` runtime runs a list of registered use cases one after another, in the same Step Functions execution that runs agents. Each step gets the user's question and the earlier steps' answers, so later steps can reframe, reformat or extend earlier ones. In this example, `hr-assistant` (from Example 1) finds the policy and drafts a factual answer; `hr-summarizer` rewrites that draft as a short reply for an employee. The pipeline is declared in its registry entry, so adding or reordering steps needs no code. Use it for multi-stage document workflows such as retrieve → check → summarise, or draft → review → format, where each stage is a use case you can tune on its own.

### Register the summariser step

```bash
curl -sS -X POST "${API}/registry" \
  -H "Authorization: Bearer ${TOKEN}" -H "Content-Type: application/json" \
  -d '{
    "useCaseId": "hr-summarizer",
    "displayName": "HR Summary Formatter",
    "runtime": "simple-rag",
    "allowedGroups": ["*"],
    "systemPrompt": "You are a professional HR communications specialist. Take the draft answer provided in the context and rewrite it as a clear, concise response suitable for an employee. Be direct and avoid jargon.",
    "judgeGroundingMode": "coherence",
    "enableSemanticCache": false,
    "userFacing": false
  }'
```

No documents are uploaded for `hr-summarizer`, so its index is empty: it works only from the draft that step 1 hands it, rather than searching again. `userFacing: false` keeps it out of the chat app's list, since asked on its own it has no draft to rewrite; the pipeline still calls it.

### Register the pipeline

```bash
curl -sS -X POST "${API}/registry" \
  -H "Authorization: Bearer ${TOKEN}" -H "Content-Type: application/json" \
  -d '{
    "useCaseId": "hr-policy-with-summary",
    "displayName": "HR Policy Q&A with Summary",
    "runtime": "pipeline",
    "allowedGroups": ["*"],
    "pipeline": [
      {"stepId": "retrieve", "useCaseId": "hr-assistant",  "description": "Retrieve the relevant HR policy and generate a draft answer"},
      {"stepId": "format",   "useCaseId": "hr-summarizer", "description": "Reformat the draft answer as a professional employee communication"}
    ],
    "judgeGroundingMode": "coherence",
    "judgeConfidenceThreshold": 3
  }'
```

**How it's judged.** The judge runs once, on the last step's answer, with the pipeline's own settings above; `hr-assistant`'s confidence threshold of 4 doesn't apply inside the pipeline. It checks the answer against the chunks every step retrieved, here only `hr-assistant`'s. The pipeline uses the `coherence` grounding mode because the final answer is a rewrite for an employee, so the judge checks it is relevant and consistent rather than matching each claim to a chunk. Both steps answer from documents, so the judge is useful here; for a pipeline with an agent step that uses other tools, turn it off ([how a pipeline is judged](../guides/building-use-cases.md#building-a-pipeline-use-case)).

### Query it

```bash
ask_async hr-policy-with-summary "What is the process if I need more than 5 days sick leave?"
```

**Expect:** `"status": "COMPLETED"`, with a short reply for an employee saying a doctor's certificate is needed from the fourth consecutive day, `documents/hr-assistant/hr-policy.txt` as the source, and `"judged": true` with a `judgeScore` of 3 or more. The pipeline uses the semantic cache, so asking the same thing again within 24 hours prints the cached answer straight away, with `"cached": true`.

The `answer` is the last step's (`hr-summarizer`). `sources` combines every step's sources, here only `hr-assistant`'s.

### What's happening internally

```
agent-dispatcher → pipeline-executor
  → step 1: hr-assistant (simple-rag) — retrieves chunks, drafts an answer
  → step 2: hr-summarizer (simple-rag) — gets the draft as context, rewrites it
async-postprocessor → llm-judge (final answer, every step's chunks, the pipeline's settings) → <appName>-async-results
```

---

## 4. Try the examples with the UseCases stack

**What it shows:** the CDK constructs at work. The optional UseCases stack registers the use cases in the [table above](#example-use-cases) from code instead of API calls, and deploys the agent Lambda `research-assistant` runs in. It registers them all itself, so don't also register any of them by hand from sections 1–3. With `agentcoreGatewayId` set, it also adds the examples' own tools to that Gateway, as targets such as `flight-status`: set it only to the ExampleTools stack's Gateway, never to one other deployments share. Set the shell variables and `ask_async` in [Before you start](#before-you-start) first.

### Deploy

Docker must be running: the agent Lambda is bundled with its Python packages.

```bash
cd src/infra && npx cdk deploy ${STACK}UseCases-${ENV} --context env=${ENV} && cd ../..
```

### Upload the sample documents

The stack registers the use cases but adds no documents. `hr-assistant`, `research-assistant`, `it-service-desk`, `expenses-assistant` and `airline-assistant` each search their own index, filled from their own folder; `airline-assistant-managed` shares `airline-assistant`'s, and `hr-policy-agent` and `hr-quick-answers` share `hr-assistant`'s index, so they answer from the documents uploaded for `hr-assistant` (each one's Documents page in the admin console says so), and `hr-summarizer` needs none.

```bash
aws s3 cp docs/examples/sample-documents/hr-policy.txt s3://${BUCKET}/documents/hr-assistant/hr-policy.txt --region ${REGION}
aws s3 cp docs/examples/sample-documents/hr-policy.txt s3://${BUCKET}/documents/research-assistant/hr-policy.txt --region ${REGION}
aws s3 cp docs/examples/sample-documents/it-service-desk.txt s3://${BUCKET}/documents/it-service-desk/it-service-desk.txt --region ${REGION}
aws s3 cp docs/examples/sample-documents/expenses-policy.txt s3://${BUCKET}/documents/expenses-assistant/expenses-policy.txt --region ${REGION}
aws s3 cp docs/examples/sample-documents/airline-policy.txt s3://${BUCKET}/documents/airline-assistant/airline-policy.txt --region ${REGION}
sleep 60
aws dynamodb scan --region ${REGION} --table-name ${APP}-ingestion \
  --query "Items[?starts_with(s3Key.S,'documents/hr-assistant/') || starts_with(s3Key.S,'documents/research-assistant/') || starts_with(s3Key.S,'documents/it-service-desk/') || starts_with(s3Key.S,'documents/expenses-assistant/') || starts_with(s3Key.S,'documents/airline-assistant/')].[s3Key.S,status.S]" --output text
```

**Expect:** all five `COMPLETE`. Skip the IT guide when `managedAgentRuntime` is `false`, since `it-service-desk` isn't registered then, the expenses policy without the example MCP server, since `expenses-assistant` isn't either, and the airline policy without `agentcoreGatewayId`.

To try the nightly evaluation as well, upload the sample golden dataset, which has questions about the same HR policy ([the golden dataset](../guides/deployment.md#the-golden-dataset)):

```bash
aws s3 cp src/eval/hr-assistant/golden-dataset.jsonl s3://${BUCKET}/eval/hr-assistant/golden-dataset.jsonl --region ${REGION}
```

### Ask each one

`hr-assistant` answers straight away:

```bash
curl -sS -X POST "${API}/query?useCaseId=hr-assistant" \
  -H "Authorization: Bearer ${TOKEN}" -H "Content-Type: application/json" \
  -d '{"query":"How many days of annual leave do full-time employees get, and how many can I carry over?"}' | python3 -m json.tool --no-ensure-ascii
```

With prompt routers defined, ask `hr-quick-answers` the same way (`useCaseId=hr-quick-answers`): the same facts, with `modelUsed` naming whichever of the router's two models answered.

**Expect:** `200` with 25 days of leave and up to 5 carried over, `sources` listing `documents/hr-assistant/hr-policy.txt`, and a `judgeScore` of 4 or more (below 4, the use case's confidence threshold, it goes to human review).

If anyone asked the same thing, or something close, in the last 24 hours, the answer comes from the semantic cache instead: `"cached": true` and no `judgeScore`. Ask something else about the policy to see it judged, for example "Do part-time employees get annual leave?".

The others answer asynchronously:

```bash
ask_async research-assistant "What is the sick leave policy, and what happens if I am off for more than a few days?"
ask_async hr-policy-with-summary "Can I carry over unused annual leave, and how much?"
ask_async general-assistant "In one sentence, what is the difference between gross and net pay?"
ask_async hr-policy-agent "What is my annual learning budget, and when do I need approval?"
ask_async it-service-desk "I've lost my laptop. What should I do, and when can I call the service desk?"
ask_async expenses-assistant "I'm going to Lisbon for 3 days. What daily allowance can I claim in total, in pounds?"
ask_async airline-assistant "What are my bookings, and is my next flight on time?"
ask_async airline-assistant-managed "How heavy can my checked bag be on a Standard fare, and what does an extra bag cost?"
```

**Expect:** `"status": "COMPLETED"` for all eight. The first two have `"judged": true` and a `judgeScore` of 3 or more; `general-assistant`, `hr-policy-agent`, `it-service-desk`, `expenses-assistant` and the airline assistants have `"judged": false` and no score. `hr-policy-with-summary` uses the semantic cache, so a repeat within 24 hours prints the cached answer straight away instead, with `"cached": true`.

- `research-assistant`: 10 days of paid sick leave, self-certification for 1–3 days and a doctor's certificate from 4, with `documents/research-assistant/hr-policy.txt` as the source. The first request after deploying can take half a minute while the agent Lambda starts.
- `hr-policy-with-summary`: a short reply written for an employee, saying up to 5 days carry over and the rest is forfeited on 31 December, with `documents/hr-assistant/hr-policy.txt` as the source.
- `general-assistant`: a one-sentence explanation from the model's own knowledge, with no sources.
- `hr-policy-agent`: a £1,500 learning budget a year, with line manager approval for requests over £500, with `documents/hr-assistant/hr-policy.txt` as the source. Every question starts a new harness session, so it takes a few seconds longer than the others.
- `it-service-desk`: report it to the IT Service Desk within 1 hour as a priority 1 ticket, so it can be locked and wiped, with `documents/it-service-desk/it-service-desk.txt` as the source. With the ExampleTools stack's Gateway as `agentcoreGatewayId` ([the example Gateway](#the-example-gateway)), the answer also says the desk is open every day, 06:10 to 22:50: hours that are in no document, so they came from the Gateway tool. Without it, the agent has no tool for the hours and says to raise a ticket.
- `expenses-assistant`: 3 days at Lisbon's allowance of €87 a day, €261, converted at the expenses rate of €1.25 to the pound: £208.80, with the working shown and `documents/expenses-assistant/expenses-policy.txt` as the source. The policy says to claim each day and in pounds, but only the mock MCP server has the allowance and the rate, so the answer needs both. If it says it can't get the rates, check the Strands container logged `mcp_server_connected server=expenses-rates` ([connecting an MCP server](../guides/connecting-an-mcp-server.md#connecting-it)).

- `airline-assistant`: your two bookings, references starting `EX`, on EX101 from London Heathrow to Lisbon and EX202 back, each with a seat, and that EX101 is delayed, now leaving at 09:15 from gate B32. The bookings are made from your own user ID, so each person sees different references, and the tools know who you are only from the platform's signed caller assertion ([tools that act for the signed-in user](../architecture/agentcore.md#tools-that-act-for-the-signed-in-user)). Ask it to change your seat on one of them, such as "Change my seat on booking EX… to 14C", then, in a new conversation, which seat you're in: the change is kept for 30 days in the example's `<appName>-example-airline-bookings` table. Ask for someone else's booking, or claim to be another customer, and it has nothing to show you.

  You can also book and cancel, for yourself and the other travellers on your account. Every account starts with two made-up travellers, you and a child, with names made from your user ID, since the platform doesn't give the tools your real name. Give it yours, such as "My name is Robin Fairweather, born 1979-08-23", and your bookings show it from then on. Ask "Book me and my child on a flight to Paris": it lists the flights and fares, then says exactly what it'll book (the flight, date, fare, each traveller with their price, and the total) and books only once you say yes, giving you a new `EX` reference. Add another traveller with "Add Anna Smith, born 1988-02-14, to my account". Children (2 to 15) pay 75% of the adult fare, and infants (under 2) £25, on an adult's lap. Cancelling works the same way, for any of your bookings. A seat change is made as soon as you ask, since it's free, unless the seat is in an extra-legroom row (1, 12 or 13), which costs extra, so it asks first. The tools enforce the airline's rules themselves, whatever the conversation says: EX303 is cancelled and can't be booked, you can hold one booking per flight and four at a time, every booking needs an adult and no more infants than adults, and only your own bookings and travellers can be used. No payment is taken or refunded: fares are only shown. Bookings and cancellations are kept for 30 days in the same table, and travellers you add in `<appName>-example-airline-travellers`. Asking first is in the prompt, so it's only as reliable as the model following it, which is why the limits are in the tools.

  **Personal data.** The example shows some patterns worth copying for personal data, not a complete approach to handling it. A booking needs each traveller's name, as on their passport, and their date of birth, which sets their age group. Passports are different: airlines need each passenger's passport details before they fly, but they're higher-risk identity data, and a chat is the wrong place to collect them. Anything typed into the conversation is kept as the question was typed, in the conversation and the audit record, so the example keeps passport details out of it altogether:

  - **Refused at the door.** Pre-validation checks every question with Amazon Comprehend and refuses one with a passport, card or social security number, before the cache, the conversation, the agent or the model see it. Try "My passport number is 548213907": you get a 400 and nothing is stored, not even the conversation. It catches a number given with the word "passport"; a bare nine-digit number isn't recognised as one. It runs unless the `enablePreValidation` flag is off.
  - **Blocked by the guardrail.** The airline assistants have a guardrail of their own (`<appName>-example-airline-guardrail`), which blocks passport, card and bank details too, as a second line. Unlike the deployment's guardrail, it doesn't hide names from the model, since adding a traveller needs their name; it still hides emails and phone numbers, and adds prompt-attack filtering, as a customer assistant needs.
  - **Nowhere to put one.** No tool takes passport details. The tools show only whether a traveller's passport is on file and its last three characters, and a booking for a traveller whose passport isn't on file says to add it at online check-in, outside the assistant. A date of birth is never shown again once it's saved.
  - **Deleting your details.** Ask "Delete all the details you hold about me": it confirms, then deletes your bookings, seat changes, the travellers you've added and the name you gave, bringing back the made-up one. The platform has no way yet to erase everything about a person across use cases ([what an erasure request deletes](../runbooks/managing-users.md#what-an-erasure-request-deletes)), so tools that hold personal data need their own way to delete it, as these do. Deleting a conversation doesn't touch what the tools hold.

  What it shows, and what's worth copying: tools that learn who the user is only from the signed caller assertion, so nobody reaches another person's records; keeping only what a booking needs, and never showing a date of birth or a full passport number back; refusing high-risk identity data before anything is stored; an expiry on everything the tools keep; a way for users to delete it; and no caching of answers that used a tool.

  What it doesn't cover, so don't copy it as a complete approach:

  - **Names and dates of birth are kept in the conversation.** "Add Anna Smith, born 1988-02-14" is stored as typed in the conversation (7 days), the audit record (90 days; `enablePiiScrubbing` removes detected personal details, but it's off by default) and the agent workflow's Step Functions execution history (90 days, kept by AWS). The airline guardrail lets names reach the model too.
  - **Deleting your details reaches only the tools' tables.** Audit records, reviews, logs and Step Functions history keep what was said. Deleting a conversation doesn't reach the audit record either. Erasing everything about a person is planned ([requirements](../requirements.md)).
  - **Backups outlive deletion.** The example's tables have point-in-time recovery, so deleted rows stay recoverable for up to 35 days.
  - **Detection isn't certain.** Pre-validation catches a passport number given with the word "passport", not a bare nine-digit number, works in English, and can be switched off.
  - **AWS-managed encryption keys.** The tables use AWS-managed keys, not keys of your own that you could disable to cut off access.
  - **Staff sign-in, not customer sign-in.** It runs on the platform's staff user pool, with no rate limits of its own (below).
  - **No passport details at all.** A real assistant that needs them would take them through a form that goes straight to the tool, never through the conversation. That's planned too ([requirements](../requirements.md)).

  A real airline would also hold payment and contact details. Each would need a stated purpose and retention period, and erasure that reaches it.

  **What a real airline would do differently.** The tools here stand in for an airline's own systems: two DynamoDB tables and made-up starting data, so the agent has something to act on. A real assistant's tools would be thin adapters in front of those systems, such as the passenger service system for bookings, seats and fares, a customer profile system for travellers, online check-in for passport details, and a payment service, put behind the Gateway as Lambda, OpenAPI or MCP server targets. What carries over is the part the platform provides: the tools learn who the caller is only from the signed caller assertion, and pass that to the real system, which applies its own rules, holds the data and decides how long to keep it.

  It's a demo, set up like the other examples: staff sign in to it, it's open to every signed-in user, and it has no rate limits. A real customer assistant like it would be what [ADR-022](../architecture/adr/ADR-022-use-case-audience.md) calls `external` (for customers) and `personal` (answering about the signed-in user). Once those labels are built, they'll make the platform require what such a use case needs: customer sign-in, a guardrail with prompt-attack filtering (which these already have), per-user and per-use-case rate limits, its own reviewers, an AI disclosure, and a cache kept per user or off. The example will then declare them. Two things already keep each customer's answers their own: the tools know who the user is only from the signed caller assertion, and no answer that used a tool is cached.
- `airline-assistant-managed`: 21 kg on a Standard fare, and £47 for an extra bag before check-in closes (£66 at the airport), with `documents/airline-assistant/airline-policy.txt` as the source. It answers about bookings, seats, travellers, booking and cancelling the same way as `airline-assistant`, with the same tools, called by the AgentCore Harness.

`ESCALATED` means the judge scored the answer below the use case's confidence threshold, so it went to human review; `FAILED` means a step failed. The testing guide's [When one fails](../guides/testing.md#when-one-fails) table covers both.

### Remove it

Deleting the stack removes the agent Lambda, the prompt and the use cases' registry records. The documents, indexes and the history the requests created stay; the system tests' clean-up script removes them. Without `--delete` it only lists what it found:

```bash
cd src/infra && npx cdk destroy ${STACK}UseCases-${ENV} --context env=${ENV} && cd ../..
python src/scripts/clean_up_system_test.py ${ENV} --use-case hr-assistant --use-case research-assistant --use-case hr-summarizer --use-case hr-policy-with-summary --use-case general-assistant --use-case hr-policy-agent --use-case it-service-desk --use-case expenses-assistant
python src/scripts/clean_up_system_test.py ${ENV} --use-case hr-assistant --use-case research-assistant --use-case hr-summarizer --use-case hr-policy-with-summary --use-case general-assistant --use-case hr-policy-agent --use-case it-service-desk --use-case expenses-assistant --delete
```

The same script removes the use cases registered by hand in sections 1–3: list `hr-assistant`, `research-assistant`, `hr-summarizer` and `hr-policy-with-summary`.

---

## 5. The example tools: a Gateway and an MCP server

The optional ExampleTools stack gives a dev or test deployment tools to try agents with, without building your own: an AgentCore Gateway and a mock MCP server. The platform uses them exactly as it would yours, through `agentcoreGatewayId` and `mcpServers`, so what works with them works with your own tools. They return made-up data. Don't deploy the stack to production.

### The example Gateway

The optional ExampleTools stack creates an AgentCore Gateway with IAM inbound authorization and three targets: a Lambda tool, `get_office_hours`, as the target `office-hours`; a tool for the signed-in user, `get_my_staff_number`, as the target `staff-records`, which checks the platform's caller assertion ([tools that act for the signed-in user](../architecture/agentcore.md#tools-that-act-for-the-signed-in-user)); and the stack's mock MCP server as the target `expenses-rates` ([below](#the-example-mcp-server)). Agents get it the same way as any Gateway, through `agentcoreGatewayId`, so a dev deployment runs exactly as production does with its own Gateway. The `it-service-desk` example use case and the system tests' Gateway checks use `office-hours`; the caller identity checks use `staff-records`; the managed-agent and MCP checks use `expenses-rates`. Don't deploy it to production.

Other stacks can add example targets to it too: the UseCases stack adds its examples' tools, such as `flight-status`, to the Gateway in `agentcoreGatewayId`, as Lambdas named `<appName>-example-tool-<target>`, which this Gateway's role may invoke ([below](#adding-example-tools-to-the-gateway)). Point `agentcoreGatewayId` only at this Gateway on a deployment with the UseCases stack.

It needs Foundation, and Orchestration needs its ID, so deploy it in between. From the repository root, in the virtual environment (`dev` is the environment; use yours):

```bash
eval "$(python src/scripts/accelerator_config.py dev --shell)"
(cd src/infra && npx cdk deploy ${STACK}Foundation-${ENV} ${STACK}ExampleTools-${ENV} --context env=${ENV})
aws cloudformation describe-stacks --stack-name ${STACK}ExampleTools-${ENV} \
  --query "Stacks[0].Outputs[?OutputKey=='ExampleGatewayId'].OutputValue" --output text
```

Set `agentcoreGatewayId` in `env.dev.json` to the ID it prints, then deploy the other stacks. The ID only changes if the stack is deleted and deployed again.

Two of its tools act for the signed-in user, checking the platform's caller assertion ([tools that act for the signed-in user](../architecture/agentcore.md#tools-that-act-for-the-signed-in-user)). The smallest is `get_my_staff_number` ([`example-gateway-tool`](../../src/services/example-gateway-tool/src/handler.py)), which gives each user their own made-up staff number; `runtimes/test_caller_identity.py` in the system tests checks it does, even when the question claims to be someone else, and that it refuses an assertion that's missing, changed or expired. The airline's `my-bookings` tools ([`airline-tools`](../../src/services/use-cases/airline-tools/src/handler.py)) are a fuller one: they list the user's bookings, act on a booking only if it's theirs, answering about anyone else's as if it didn't exist, save changes against the user, and delete it all on request.

### Adding example tools to the Gateway

The `ExampleGatewayTool` construct adds a tool Lambda as a target of the example Gateway (the ExampleTools stack's, set as `agentcoreGatewayId`) from any stack, so an example keeps its tools with its use case. It creates the Lambda, named `<appName>-example-tool-<targetName>`, which the example Gateway's role may invoke by that name, and the target, with each tool's name, description and arguments. Set `forSignedInUser: true` for tools that act for the user: the target then allows the `baggage` header, and the Lambda gets what `verified_caller()` needs to check the caller assertion ([tools that act for the signed-in user](../architecture/agentcore.md#tools-that-act-for-the-signed-in-user)). The UseCases stack adds the airline example's `flight-status` target this way:

```typescript
if (config.agentcoreGatewayId) {
  new ExampleGatewayTool(this, "FlightStatusTool", {
    gatewayId:   config.agentcoreGatewayId,
    targetName:  "flight-status",
    description: "The status of a flight of the example airline",
    tools: [{
      name:        "get_flight_status",
      description: "Get a flight's status, times and gate, by flight number, such as EX101",
      arguments:   { flightNumber: { type: "string", description: "The flight number, such as EX101" } },
      required:    ["flightNumber"],
    }],
    codePath: "../services/use-cases/airline-tools",
    names, powertoolsLayer, sharedUtilsLayer: sharedUtilsLayer(this), vpc: fo.vpc, securityGroup: fo.lambdaSg,
  });
}
```

In production, add tools to your own Gateway, in the console, with the API or in your own CDK, and give the Gateway's role permission to invoke them.

### The example MCP server

The same ExampleTools stack also runs a mock MCP server: a Lambda behind a public function URL that speaks streamable HTTP, with three travel and expenses tools from fixed tables, `get_daily_allowance`, `convert_currency` and `get_mileage_rate`. Callers send an API key, which the stack generates in the Secrets Manager secret `<appName>-example-mcp-server-api-key`. It stands in for an MCP server that another team or a supplier runs, so agents reach it exactly as they'd reach yours. The `expenses-assistant` example use case and the system tests' MCP checks use it. Don't deploy it to production.

Its `ExampleMcpServerConfig` output is a ready-made `mcpServers` entry, named `expenses-rates`, with the key as a secret header. Once ExampleTools is deployed:

```bash
aws cloudformation describe-stacks --stack-name ${STACK}ExampleTools-${ENV} \
  --query "Stacks[0].Outputs[?OutputKey=='ExampleMcpServerConfig'].OutputValue" --output text
```

Add the entry it prints to `mcpServers` in `env.dev.json`, then deploy Orchestration, and UseCases if you have it, which registers `expenses-assistant` only when that entry is there. The URL only changes if the stack is deleted and deployed again.

The example Gateway also has the mock as its MCP server target `expenses-rates`, with the key held by the Gateway (an AgentCore Identity credential provider filled from the same secret). That's how a `managed-agent` use case gets its tools, as `gateway:expenses-rates`, since managed agents can't name servers in `mcpServers` ([managed agents and the Gateway](../guides/connecting-an-mcp-server.md#managed-agents-and-the-gateway)). It needs only `agentcoreGatewayId`, not the `mcpServers` entry.

### Trying the example Gateway by hand

This uses `get_office_hours`, which returns deliberately unusual opening hours, so an answer that has them can only have come through the Gateway. The system tests use it (`runtimes/test_gateway.py`). To try it by hand, set the shell variables and `ask_async` from the [example use cases](#before-you-start), then register an agent told to use the tool:

```bash
curl -sS -X POST "${API}/registry" \
  -H "Authorization: Bearer ${TOKEN}" -H "Content-Type: application/json" \
  -d '{
    "useCaseId": "help-desk-hours",
    "runtime": "strands",
    "allowedGroups": ["*"],
    "allowedTools": ["gateway:office-hours"],
    "enableLlmJudge": false,
    "enableSemanticCache": false,
    "systemPrompt": "For questions about when a help desk is open, call the office hours tool and answer with the hours it returns."
  }'
ask_async help-desk-hours "When is the HR helpdesk open?"
```

**Expect:** `"status": "COMPLETED"` and Monday to Thursday, 07:45 to 16:15. The judge is off because the answer comes from a tool, not from documents. If the agent says it has no such tool, look for `gateway_connected` in the AgentCore Runtime's log group:

```bash
LOG_GROUP=$(aws logs describe-log-groups --region ${REGION} --log-group-name-prefix /aws/bedrock-agentcore/runtimes/ --query "logGroups[0].logGroupName" --output text)
aws logs filter-log-events --region ${REGION} --log-group-name ${LOG_GROUP} --filter-pattern gateway_connected --query "events[-1].message" --output text
```

Its `tools=` list should include a name ending `get_office_hours`. If it doesn't straight after a deploy, ask again in a new conversation a few minutes later. Remove the use case afterwards with `python src/scripts/clean_up_system_test.py ${ENV} --use-case help-desk-hours --delete`.

The UseCases stack's `it-service-desk` example is a `managed-agent` use case given the same tool ([example use cases](#4-try-the-examples-with-the-usecases-stack)); `runtimes/test_managed_agent.py` checks a managed agent using it.

### Trying the example MCP server

With that entry added and Orchestration and UseCases deployed, the UseCases stack registers `expenses-assistant`, which answers from a sample travel and expenses policy and takes the rates from the mock:

```bash
ask_async expenses-assistant "I'm going to Lisbon for 3 days. What daily allowance can I claim in total, in pounds?"
```

(`ask_async` and the shell variables it needs are set up in the [example use cases](#before-you-start).) The policy says to claim each day and to claim in pounds; only the mock knows Lisbon's allowance, €87 a day, and the expenses rate, €1.25 to the pound, so the answer, £208.80, can only have come from both. The system tests ask it too (`use_cases/test_examples.py`), check the server directly and through the example Gateway (`runtimes/test_mcp_server.py`), and check a managed agent using it through the Gateway (`runtimes/test_managed_agent.py`).

The mock's rates are made up: don't use them for real claims.

---

## Next steps

- Add your own documents: upload to `s3://${BUCKET}/documents/{useCaseId}/`
- Register additional use cases via `POST /registry` — no redeploy needed
- See [docs/guides/building-use-cases.md](../guides/building-use-cases.md) for the full configuration reference
- See [Choosing a runtime](../guides/choosing-a-runtime.md) for a side-by-side comparison of all four runtimes
