# Example use cases

Small example use cases, at least one for each of the four runtimes, that answer from sample documents: an HR policy, an IT service desk guide, a travel and expenses policy and an airline policy. They show the platform working end to end and give you something to copy. They're kept simple on purpose: each one shows a runtime or a feature, not everything the platform can do.

**They're examples, not production systems.** The documents, tools and data are made up, and nothing is paid, booked or sent anywhere real. Deploy the example stacks (UseCases, ExampleTools and ExampleFrontends) to dev or test only, and build your own use cases on your own documents and systems.

| Use case | Runtime | What it shows | Needs |
|---|---|---|---|
| `airline-assistant` | `strands` | A customer assistant whose tools act only for the signed-in user: flight status, their own bookings, seat changes, booking and cancelling ([the airline example](airline-assistant.md)) | The [example Gateway](example-tools.md#the-example-gateway) |
| `airline-assistant-managed` | `managed-agent` | The same assistant on the AgentCore Harness | The example Gateway and the managed-agent runtime |
| `expenses-assistant` | `strands` | Combines the travel and expenses policy with rates from an MCP server | The [example MCP server](example-tools.md#the-example-mcp-server) |
| `general-assistant` | `strands` | An agent in the shared AgentCore container answering from the model's own knowledge, with the judge off | |
| `hr-assistant` | `simple-rag` | Answers from the HR policy, with sources, the judge's score and the semantic cache. Its prompt is kept in Bedrock Prompt Management | |
| `hr-policy-agent` | `managed-agent` | An agent defined only by settings, on the AgentCore Harness, searching the HR policy | The managed-agent runtime (on unless `managedAgentRuntime` is `false`) |
| `hr-policy-with-summary` | `pipeline` | `hr-assistant`, then `hr-summarizer`, in one request | |
| `hr-quick-answers` | `simple-rag` | Answers from the HR policy through a prompt router, which picks the cheaper of two models when it can. It turns [reranking](../guides/documents-and-knowledge-indexes.md#reranking-search-results) off, as its short policy answers don't need it; the other examples rerank when the deployment has `rerankModelId` | `promptRouters` ([Intelligent Prompt Routing](../guides/intelligent-prompt-routing.md)) |
| `hr-summarizer` | `simple-rag` | Rewrites a draft answer for an employee. It's the pipeline's second step, so the chat app doesn't offer it | |
| `it-service-desk` | `managed-agent` | Answers from the IT service desk guide, and gets the desk's opening hours from a Gateway tool | The managed-agent runtime; the [example Gateway](example-tools.md#the-example-gateway) for the hours |
| `research-assistant` | `strands` | An agent in its own Lambda, with its own code ([handler](../../src/services/use-cases/research-assistant/src/handler.py)), that decides what to search | |

The UseCases stack registers each one whose needs the deployment meets, and leaves out the rest.

---

## Set them up

**If you took route A in [Getting started](../../README.md#-getting-started)**, everything here is done, and the system tests uploaded `hr-assistant`'s sample golden dataset: skip to [try them](#try-them), or upload `hr-quick-answers`' too with step 4.

**If you took route B**, the five platform stacks are deployed. Add the examples in this order, from the repository root in the virtual environment (`dev` is the environment; use yours):

```bash
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py dev --shell)"
```

1. **Optional: the example tools.** The IT desk's opening hours, `expenses-assistant` and the airline assistants need the ExampleTools stack's Gateway and mock MCP server; skip this and the other examples still work. Deploy the stack, put its two outputs in `env.dev.json`, and deploy Orchestration again, so the agents get the tools: [deploying the example tools](example-tools.md#deploying-them).

2. **The UseCases stack.** It registers the use cases and uploads their sample documents, so there's nothing to upload by hand. Docker must be running, since `research-assistant`'s Lambda is bundled with its Python packages:

   ```bash
   (cd src/infra && npx cdk deploy ${STACK}UseCases-${ENV} --context env=${ENV})
   ```

   If you add the example tools later, deploy this stack again afterwards, so it registers the examples that need them.

3. **Optional: the example frontends**, to try the examples in the chat app and manage them in the admin console. With `authMode: "cognito"`, deploy the ExampleFrontends stack and run the apps on your machine: [example frontends](../guides/example-frontends.md).

4. **Optional: the sample golden datasets**, to try the nightly evaluation of `hr-assistant`, and of `hr-quick-answers` if you defined a prompt router ([the golden dataset](../guides/deployment.md#the-golden-dataset)). You can also upload each on its use case's **Golden dataset** page in the admin console:

   ```bash
   BUCKET=$(aws cloudformation describe-stacks --region ${REGION} --stack-name ${STACK}Foundation-${ENV} \
     --query "Stacks[0].Outputs[?OutputKey=='KnowledgeBucketName'].OutputValue" --output text)
   aws s3 cp src/eval/hr-assistant/golden-dataset.jsonl s3://${BUCKET}/eval/hr-assistant/golden-dataset.jsonl --region ${REGION}
   aws s3 cp src/eval/hr-quick-answers/golden-dataset.jsonl s3://${BUCKET}/eval/hr-quick-answers/golden-dataset.jsonl --region ${REGION}
   ```

   The other examples have none: `hr-summarizer` only rewrites another step's answer, so it has no documents to evaluate, and agent and pipeline use cases aren't evaluated yet.

Then [try them](#try-them).

### The sample documents

The documents are in [`sample-documents/`](sample-documents/). The stack uploads each one to its use case's folder in the knowledge bucket as it deploys, and ingestion indexes it within about a minute. Some examples share another one's documents instead of having their own:

| Document | Uploaded to | Searched by |
|---|---|---|
| `airline-policy.txt` | `documents/airline-assistant/` | `airline-assistant` and `airline-assistant-managed` |
| `expenses-policy.txt` | `documents/expenses-assistant/` | `expenses-assistant` |
| `hr-policy.txt` | `documents/hr-assistant/` | `hr-assistant`, `hr-policy-agent`, `hr-quick-answers`, and the pipeline's first step |
| `hr-policy.txt` | `documents/research-assistant/` | `research-assistant` |
| `it-service-desk.txt` | `documents/it-service-desk/` | `it-service-desk` |

`general-assistant` and `hr-summarizer` use no documents. A folder gets its document only when its use case is registered.

Each use case's **Documents** page in the admin console shows its documents and whether they're indexed, and you can add your own there, as PDF, Word, HTML, CSV, text or Markdown files ([document types](../guides/documents-and-knowledge-indexes.md#document-types)). Deploying the stack again never deletes them, and uploads a sample again only when it has changed. Deleting the stack leaves the documents where they are.

---

## Try them

### In the chat app

The example chat app lists every use case you can ask, with suggested questions for each. Click one and see the answer, its sources and its judge score, then ask follow-ups in the same conversation. [Example frontends](../guides/example-frontends.md) explains how to run it against your deployment: create your user, write the app's settings and start it. On route A, its first step, deploying the ExampleFrontends stack, is already done.

### From the command line

Do these steps in one terminal, from the repository root with the virtual environment active (`source .venv/bin/activate`). What they set lasts only for that terminal, so a new terminal needs them again.

**1. Set up the shell.** This finds your deployment's API and Cognito user pool (`dev` is the environment; use yours):

```bash
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py dev --shell)"
out() { aws cloudformation describe-stacks --region ${REGION} --stack-name $1 \
          --query "Stacks[0].Outputs[?OutputKey=='$2'].OutputValue" --output text; }
API=$(out ${STACK}Orchestration-${ENV} ApiEndpoint); API=${API%/}
BUCKET=$(out ${STACK}Foundation-${ENV} KnowledgeBucketName)
POOL=$(out ${STACK}Security-${ENV} UserPoolId)
CLIENT=$(out ${STACK}Security-${ENV} UserPoolClientId)
```

**2. Sign in as the test user.** This signs in `system-test@example.com` and sets `TOKEN`, which the requests send. The system tests create that user the first time they run; if you haven't run them, create it first as in [a test user for scripts](../runbooks/managing-users.md#a-test-user-for-scripts). It's in an administrator group, so it can also register use cases, as [registering them by hand](#register-them-by-hand-instead) needs:

```bash
python src/scripts/get_test_token.py --region ${REGION} --user-pool-id ${POOL} --client-id ${CLIENT} \
  --username system-test@example.com --password-file ~/.accelerator/system-test-password \
  --totp-secret-file ~/.accelerator/system-test-totp > ~/.accelerator/id-token
TOKEN=$(cat ~/.accelerator/id-token)
```

The token lasts an hour. When requests start returning `401`, run these two commands again.

**3. Paste in the `ask` function.** `simple-rag` use cases answer straight away. The agents and pipelines answer asynchronously: a question returns `202` with a `requestId`, and the answer comes from polling `GET /query/{requestId}`. This function sends a question, polls when it needs to, and prints the result:

```bash
ask() {
  POSTED=$(curl -sS -X POST "${API}/query?useCaseId=$1" \
    -H "Authorization: Bearer ${TOKEN}" -H "Content-Type: application/json" \
    -d "{\"query\":\"$2\"}")
  RID=$(printf '%s\n' "${POSTED}" | python3 -c 'import json, sys; b = json.load(sys.stdin); print(b["requestId"] if b.get("status") == "running" else "")')
  if [ -z "${RID}" ]; then
    printf '%s\n' "${POSTED}" | python3 -m json.tool --no-ensure-ascii
    return
  fi
  for i in $(seq 1 36); do
    RESULT=$(curl -sS "${API}/query/${RID}" -H "Authorization: Bearer ${TOKEN}")
    printf '%s\n' "${RESULT}" | grep -q '"RUNNING"' || break
    sleep 5
  done
  printf '%s\n' "${RESULT}" | python3 -m json.tool --no-ensure-ascii
}
```

**4. Ask a question.** Call `ask` with a use case's ID and a question in quotes:

```bash
ask hr-assistant "How many days of annual leave do I get?"
```

An asynchronous one prints nothing while it polls, for up to 3 minutes, then the finished result with `"status": "COMPLETED"`. A refusal, such as a `400` or `429`, is printed as it came.

To try each example, ask it the question in this table:

| Use case | Ask | A good answer says |
|---|---|---|
| `airline-assistant` | What are my bookings, and is my next flight on time? | Your two bookings, EX101 to Lisbon and EX202 back, and that EX101 is delayed to 09:15 from gate B32 |
| `airline-assistant-managed` | How heavy can my checked bag be on a Standard fare, and what does an extra bag cost? | 21 kg, and £47 for an extra bag before check-in closes (£66 at the airport) |
| `expenses-assistant` | I'm going to Lisbon for 3 days. What daily allowance can I claim in total, in pounds? | £208.80: 3 days at €87, converted at €1.25 to the pound. Only the MCP server has the allowance and the rate |
| `general-assistant` | In one sentence, what is the difference between gross and net pay? | One sentence from the model's own knowledge, with no sources and not judged |
| `hr-assistant` | How many days of annual leave do I get? | 25 days a year, with the HR policy as its source and a judge score of 4 or more |
| `hr-policy-agent` | What is my annual learning budget, and when do I need approval? | £1,500 a year, with line manager approval over £500. It takes a few seconds longer, since each question starts a new harness session |
| `hr-policy-with-summary` | Can I carry over unused annual leave, and how much? | A short reply for an employee: up to 5 days, and the rest is lost on 31 December |
| `hr-quick-answers` | How many days of annual leave do I get? | The same as `hr-assistant`, with `modelUsed` naming which of the router's two models answered |
| `it-service-desk` | I've lost my laptop. What should I do, and when can I call the service desk? | Report it within 1 hour as a priority 1 ticket. With the example Gateway, the desk is open every day 06:10–22:50: hours that are in no document, so they came from the Gateway tool |
| `research-assistant` | What is the sick leave policy, and what happens if I am off for more than a few days? | 10 days' paid sick leave, self-certified for 1–3 days, then a doctor's certificate. The first question after deploying can take half a minute while its Lambda starts |

Things you might see:

- **`"cached": true` and no judge score:** someone asked the same thing, or something close, in the last 24 hours, so the answer came from the semantic cache. Ask something else to see a fresh answer judged.
- **`ESCALATED`:** the judge scored the answer below the use case's threshold, so it went to human review. **`FAILED`:** a step failed. The testing guide's [When one fails](../guides/testing.md#when-one-fails) covers both.
- **The IT desk gives no hours, or `expenses-assistant` can't get its rates:** the example tools aren't connected. [The example tools](example-tools.md) says how to check.

### The airline example

The airline assistants are the fullest example: a customer assistant for a made-up airline, Example Air, whose tools show and change only the signed-in user's own bookings. You can also book and cancel flights and add travellers. It shows how to keep passport details out of the conversation, and which parts of handling personal data it leaves out. [The airline example](airline-assistant.md) explains what to try and what's worth copying.

---

## Remove them

Deleting the stack deregisters every example: it deletes their registry records, so they're gone from the chat app, the admin console and the API. It also deletes what it created for particular examples:

- `research-assistant`'s agent Lambda, since it's the only example with code of its own
- `hr-assistant`'s prompt in Bedrock Prompt Management
- the airline assistants' tools on the Gateway, their bookings and travellers tables, and their guardrail
- the stack's log groups, unless `retainLogsOnDelete` is `true`

What the examples left behind in the platform stays: their documents and indexes, conversations, audit records, reviews and cached answers. The clean-up script deletes those for the use cases you name. It was written for the system tests, but works for any use case. Without `--delete` it only lists what it found:

```bash
(cd src/infra && npx cdk destroy ${STACK}UseCases-${ENV} --context env=${ENV})
python src/scripts/clean_up_system_test.py ${ENV} --use-case airline-assistant --use-case airline-assistant-managed --use-case expenses-assistant --use-case general-assistant --use-case hr-assistant --use-case hr-policy-agent --use-case hr-policy-with-summary --use-case hr-quick-answers --use-case hr-summarizer --use-case it-service-desk --use-case research-assistant
python src/scripts/clean_up_system_test.py ${ENV} --use-case airline-assistant --use-case airline-assistant-managed --use-case expenses-assistant --use-case general-assistant --use-case hr-assistant --use-case hr-policy-agent --use-case hr-policy-with-summary --use-case hr-quick-answers --use-case hr-summarizer --use-case it-service-desk --use-case research-assistant --delete
```

Deploying the stack again later registers them and uploads their documents again.

---

## Register them by hand instead

If you'd rather not deploy the UseCases stack, you can register four of the examples through the API. That's useful for seeing exactly what a registration holds. Don't do both: the stack and the API register the same IDs.

**Who you sign in as.** Registering a use case needs a user in an administrator group, `admins` by default. Asking one needs any signed-in user its `allowedGroups` lets in, and these examples let in every signed-in user (`["*"]`). The test user from [from the command line](#from-the-command-line) is in `admins`, so it can do both: do steps 1 to 3 there and you're ready. To ask as yourself in the chat app instead, or to make someone an administrator, see [your users](../guides/deployment.md#your-users).

Register `hr-assistant`, with its prompt inline rather than in Prompt Management, and upload its document:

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
aws s3 cp docs/examples/sample-documents/hr-policy.txt s3://${BUCKET}/documents/hr-assistant/hr-policy.txt --region ${REGION}
```

Register `research-assistant`. Without `strandsAgentFunctionName` it runs in the shared AgentCore container, not its own Lambda, and its search is its only tool:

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
    "enableSemanticCache": false
  }'
aws s3 cp docs/examples/sample-documents/hr-policy.txt s3://${BUCKET}/documents/research-assistant/hr-policy.txt --region ${REGION}
```

Register the pipeline and its second step. `hr-summarizer` has no documents, so it works only from the draft `hr-assistant` hands it, and `userFacing: false` keeps it out of the chat app:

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
    "judgeGroundingMode": "coherence"
  }'
```

Ask them with the `ask` function, as in [from the command line](#from-the-command-line). To remove them, run the clean-up script as in [remove them](#remove-them), naming these four.

---

## Next steps

- [Choosing a runtime](../guides/choosing-a-runtime.md): the four runtimes compared, and when to use each
- [Building use cases](../guides/building-use-cases.md): registering, updating and removing a use case, with links to the guides for agents, pipelines, documents, the judge and the CDK constructs
- Register your own use cases through the API or the admin console, with no redeploy, and upload their documents on their **Documents** page
