# Building use cases — RAG

This guide picks up once you've chosen `simple-rag` for a use case ([Choosing a Runtime](choosing-a-runtime.md)): an assistant that answers from documents you upload. It covers writing the use case's instructions, registering it, uploading its documents and asking it a question. Naming a use case and choosing who can ask it work as for any use case ([Building use cases](building-use-cases.md)), and every field it can have is in [Use case fields](../use-case-fields.md).

Run the commands from the repository root in the virtual environment, with your environment's name in place of `dev`:

```bash
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py dev --shell)"
```

Registering a use case needs an administrator's token: sign in as in [step 6 of Getting started](../../README.md#6-register-your-first-use-case), which sets `API` and `TOKEN`. The token lasts an hour.

In the commands, replace `my-use-case` with your use case's ID and `./your-docs/` with the folder that holds your documents. Each step then shows the same command filled in **for example**, for an assistant that answers from a company's HR policies. The example isn't part of the platform.

---

## 1. Write its instructions

Tell the model to answer only from the documents, to say so when they don't have the answer, and to cite them:

```
You answer questions about <your subject> using only the documents provided.
If the answer is not in the documents, say so clearly.
Cite the source document for every claim.
Do not guess or use general knowledge.
```

**For example:**

```
You are an HR policy assistant.
Answer questions only using the provided HR policy documents.
If the answer is not in the documents, say clearly that you do not have that information in the current policy documents.
Always cite the source document for every claim you make.
Do not speculate, infer, or use general knowledge.
```

Write them as if users can read them: a user can talk the model into repeating its instructions. Keep secrets, internal names and rules users mustn't see out of them, and enforce a rule that matters in code, not in the instructions.

The instructions go in the registry as `systemPrompt`, as in step 2. To version them and test a change before it goes live, keep them in Bedrock Prompt Management instead ([Prompt management](prompt-management.md)).

## 2. Register it

```bash
curl -X POST "${API}/registry" \
  -H "Authorization: Bearer ${TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{
    "useCaseId": "my-use-case",
    "runtime": "simple-rag",
    "allowedGroups": ["*"],
    "systemPrompt": "Your instructions from step 1"
  }'
```

The registry replies `201` with the stored use case. Or register it in a UI: the example admin console's **Use cases** tab does it with a form, and shows how a UI of your own can call the same endpoint ([three ways to register a use case](building-use-cases.md#three-ways-to-register-a-use-case)). Only `useCaseId`, `runtime` and `allowedGroups` are required; every setting you leave out uses the deployment's value. The ones a `simple-rag` use case most often sets:

| Field | Set it to |
|---|---|
| `dailyTokenBudget` | Limit the tokens the use case uses in a day ([Cost budgets](cost-budgets.md)) |
| `displayName`, `description` | What chat apps show for the use case |
| `judgeConfidenceThreshold`, `judgeGroundingMode` | How strictly answers are checked before users see them ([The judge and human review](judge-and-human-review.md)) |
| `knowledgeIndexName` | Search an index other than the one named after its ID, such as another use case's ([knowledge indexes](documents-and-knowledge-indexes.md#knowledge-indexes)) |
| `modelId`, `fallbackModelId` | Models of its own, or a prompt router ([choosing a model](building-use-cases.md#choosing-a-model)) |
| `promptId`, `promptVersion` | Instructions kept in Bedrock Prompt Management, in place of `systemPrompt` ([Prompt management](prompt-management.md)) |

**For example:**

```bash
curl -X POST "${API}/registry" \
  -H "Authorization: Bearer ${TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{
    "useCaseId": "policy-assistant",
    "displayName": "HR Policy Assistant",
    "description": "Answers questions about HR policies and annual leave",
    "runtime": "simple-rag",
    "allowedGroups": ["hr-staff"],
    "systemPrompt": "You are an HR policy assistant. Answer questions only using the provided HR policy documents, and cite the source document for every claim. If the answer is not in the documents, say so clearly.",
    "judgeConfidenceThreshold": 4,
    "dailyTokenBudget": 500000
  }'
```

Only members of `hr-staff` can ask this one, and administrators aren't let in by their role, so add yourself to `hr-staff` before step 4 ([who can ask it](building-use-cases.md#who-can-ask-it)).

## 3. Upload its documents

```bash
aws s3 cp ./your-docs/ \
  s3://${APP}-knowledge-${ACCOUNT}-${REGION}/documents/my-use-case/ \
  --recursive
```

Or upload them on the use case's **Documents** page in the example admin console, or a UI of your own (`POST /registry/{useCaseId}/documents` gives an upload address). Ingestion starts on upload: it splits each document into passages, embeds them with the deployment's embedding model (`embeddingModelId`) and indexes them in the use case's vector store. With a Bedrock Knowledge Base, the Knowledge Base does the splitting and embedding. The file types it can read depend on the vector store ([document types](documents-and-knowledge-indexes.md#document-types)).

Register the use case before uploading: ingestion looks the use case up to find its index and vector store, so a document uploaded before it's registered goes to the index named after its ID, in the deployment's vector store.

Give ingestion a minute or so. A document's `status` is `COMPLETE` once it's indexed, with `chunksIndexed` the number of passages; the admin console's **Documents** page shows the same:

```bash
curl -s "${API}/registry/my-use-case/documents" -H "Authorization: Bearer ${TOKEN}"
```

If a document stays `FAILED` or never appears, see [Document Ingestion Failures](../runbooks/document-ingestion-failures.md), or run `/troubleshoot-ingestion` in Claude Code.

**For example:**

```bash
aws s3 cp ./hr-docs/ \
  s3://${APP}-knowledge-${ACCOUNT}-${REGION}/documents/policy-assistant/ \
  --recursive
```

## 4. Ask it a question

```bash
curl -X POST "${API}/query?useCaseId=my-use-case" \
  -H "Authorization: Bearer ${TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{"query": "A question your documents answer"}'
```

The reply comes straight away, with `200`: the `answer`, the `sources` it came from, the judge's `judgeScore` and a `sessionId`. Send the `sessionId` with the next question to continue the conversation. An answer the judge scores below the use case's threshold goes to a reviewer instead, and the reply says so ([asking a question](../api-reference.md#asking-a-question)).

**For example:**

```bash
curl -X POST "${API}/query?useCaseId=policy-assistant" \
  -H "Authorization: Bearer ${TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{"query": "How many days of annual leave do I get?"}'
```

---

**Next:** decide how the use case's searches find its documents, and whether it shares an index: [Documents and knowledge indexes](documents-and-knowledge-indexes.md).
