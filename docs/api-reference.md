# API reference

The GenAI Platform Accelerator is a REST API: applications ask use cases questions, and administrators and reviewers manage use cases and human review, all through the endpoints below. This page lists every endpoint, what each request can contain and what it returns.

**Where it is.** The API's address is the Orchestration stack's `ApiEndpoint` output, such as `https://abc123.execute-api.eu-west-2.amazonaws.com/v1/`, written `{API_ENDPOINT}` in these docs. Async answers can also be pushed over a WebSocket API, whose address is the `WsApiUrl` output ([WebSocket push](guides/building-use-cases.md#real-time-results-websocket-push)).

**Signing in.** Every request must be signed in the way the deployment's `authMode` sets ([Auth mode](configuration.md#auth-mode)):

| `authMode` | What each request carries |
|---|---|
| `api-key` | An API key in `x-api-key` |
| `cognito` (default), `oidc` | A JWT from Cognito or your identity provider, in `Authorization: Bearer {TOKEN}` |
| `iam` | A SigV4 signature from the caller's IAM role |

**Roles.** Some routes are for administrators or reviewers only, set by the caller's groups ([Roles and access](guides/sign-in-and-access.md#roles-and-access)); the Endpoints table says which. Anyone else gets `403`. Every use case also says who may ask it, in its `allowedGroups`: a caller sees and asks only the use cases open to them, and administrators aren't let into the others by their role.

Requests and responses are JSON. To see the API used from a browser, the two [example frontends](guides/example-frontends.md) call it: `use-case-chat` asks questions, and `hitl-review`, the admin console, decides reviews and manages use cases.

## Endpoints

| Method | Path | What it does | Who |
|---|---|---|---|
| `GET` | `/hitl` | [List the answers waiting for human review](#human-review) | Reviewers and administrators |
| `GET` | `/hitl/{reviewId}` | Get one review | Reviewers and administrators |
| `PUT` | `/hitl/{reviewId}` | Approve or reject a review | Reviewers and administrators, except the person who asked |
| `GET` | `/query/{requestId}` | [Get the answer to an async question](#getting-an-async-answer) (`strands`, `managed-agent`, `pipeline`) | The caller who asked |
| `POST` | `/query?useCaseId={id}` | [Ask a use case a question](#asking-a-question) | Any caller the use case is open to; for a pipeline, open to on every step too |
| `GET` | `/registry` | [List the active use cases](#use-case-registry) | Any caller, for the use cases open to them; administrators get every one, with its full settings |
| `POST` | `/registry` | Register a use case, or replace a deregistered one's settings | Administrators |
| `GET` | `/registry/{useCaseId}` | Get a use case's settings | Any caller the use case is open to; administrators for any, with its full settings |
| `PUT` | `/registry/{useCaseId}` | Change a use case's settings | Administrators |
| `DELETE` | `/registry/{useCaseId}` | Deregister a use case (soft delete) | Administrators |
| `GET` | `/registry/{useCaseId}/corrections` | List a use case's reviewed answers | Administrators |
| `DELETE` | `/registry/{useCaseId}/corrections/{reviewId}` | Stop a reviewed answer being used | Administrators |
| `GET` | `/registry/{useCaseId}/deletion` | A use case's deletions and their progress | Administrators |
| `POST` | `/registry/{useCaseId}/deletion` | [Delete a deregistered use case and its data for good](#use-case-registry), in the background | Administrators |
| `GET` | `/registry/{useCaseId}/documents` | [List a use case's documents](#documents-and-reviewed-answers), with whether each is indexed | Administrators |
| `POST` | `/registry/{useCaseId}/documents` | Get a URL to upload a document to | Administrators |
| `DELETE` | `/registry/{useCaseId}/documents?name={name}` | Delete a document | Administrators |
| `GET` | `/registry/{useCaseId}/golden-dataset` | [A use case's golden dataset](#golden-dataset-and-evaluation) and its last evaluation | Administrators |
| `POST` | `/registry/{useCaseId}/golden-dataset` | Get a URL to upload a new golden dataset to | Administrators |
| `PUT` | `/registry/{useCaseId}/golden-dataset` | Check the uploaded dataset and put it in place | Administrators |
| `DELETE` | `/registry/{useCaseId}/golden-dataset` | Delete the golden dataset, so the use case isn't evaluated | Administrators |
| `POST` | `/registry/{useCaseId}/golden-dataset/run` | Evaluate the use case now, in the background | Administrators |
| `GET` | `/sessions` | [List the caller's conversations](#conversations) | Any caller, for their own |
| `GET` | `/sessions/{sessionId}` | Get one conversation with its turns | The session's caller |
| `DELETE` | `/sessions/{sessionId}` | [Erase a session](#erasing-a-session) (GDPR Article 17) | The session's caller |

With `userGroups` set, every route but `DELETE /sessions/{sessionId}` also refuses callers outside those groups who aren't administrators or reviewers.

**Errors** return the status code and a body such as `{"error": "query is required"}`:

| Status | Means |
|---|---|
| `400` | The request is missing something, has a value of the wrong kind or out of range, has a field the route doesn't know, or its body isn't a JSON object; the error says which |
| `403` | The caller isn't allowed: not in the role the route needs (`{"error": "Forbidden"}`), outside `userGroups`, asking a use case that isn't open to them or a pipeline with a step that isn't, or deciding a review of their own question, with a message saying so. API Gateway also answers `403` to a token it can't verify |
| `404` | The use case, request, review, conversation, document or reviewed answer doesn't exist, the conversation is someone else's, or the registry is asked for a use case that isn't open to the caller |
| `409` | A conflict, such as registering a use case that's already active, or a request with the same `X-Idempotency-Key` still being processed |
| `429` | A daily token budget is used up |
| `500` | Anything else. The body has a general message and a `requestId` to give whoever runs the platform, who can find the details in the logs. It never holds the error itself. To be able to retry a question safely, send an `X-Idempotency-Key` with it the first time ([retrying a request](#retrying-a-request)) |
| `503` | The platform's AI is switched off, or a token budget can't be checked |

---

## Asking a question

`POST /query?useCaseId={id}`

The use case can also be given in an `X-Use-Case-Id` header or a `useCaseId` field in the body. A question without one is refused with `400` (`useCaseId is required`), and one naming a use case that isn't registered or is deregistered with `404`.

| Body field | Type | Required | Description |
|---|---|---|---|
| `connectionId` | string | No | Push the answer to this WebSocket connection when it's ready (async runtimes). It must be a connection the caller opened ([WebSocket push](guides/building-use-cases.md#real-time-results-websocket-push)) |
| `query` | string | Yes | The question, up to 10,000 characters |
| `sessionId` | string | No | Continue a conversation: the `sessionId` from an earlier answer. Without one, the question starts a new conversation and the answer carries its new `sessionId`. A client may also choose its own ID for a new conversation: 1 to 64 letters, digits, hyphens and underscores, starting with a letter or digit. Someone else's session returns `404`, and a session with another use case `400` ([Conversations](#conversations)) |

| Header | Description |
|---|---|
| `X-Idempotency-Key` | A UUID, new for each request, to retry it safely, such as after a network timeout ([below](#retrying-a-request)). It works for every runtime |

Header names can be in upper or lower case.

<a id="retrying-a-request"></a>**Retrying a request.** Send the same `X-Idempotency-Key` with the same question, use case and `sessionId`. If the first request had no `sessionId`, leave it out of the retry too. `connectionId` can change. What the same caller gets depends on the first request:

| The first request | What a retry gets |
|---|---|
| Failed after it might have started one of those | The same error, for 5 minutes, so nothing is repeated. For an agent or pipeline, poll its `requestId` to see whether it ran. Use a new key only once you're sure it didn't |
| Failed before it started anything that mustn't happen twice (an agent or pipeline run, or a human review) | A new try |
| Is still being processed | `409`. Try again shortly with the same key |
| Succeeded, including an async `202` or an answer sent for human review | The same response, for 5 minutes. For an async request, that has the same `requestId`, so the agent runs only once |
| Was for a different question, use case or `sessionId` | `400`. Use a new key for each request |

If the router crashes, a retry gets `409` until the key expires: just over a minute after the first request at most, or 5 minutes after the router was about to start one of those. Once a key has expired, sending it again counts as a new request.

**`simple-rag` answers straight away**, with `200`:

```json
{
  "requestId": "uuid",
  "useCaseId": "policy-assistant",
  "sessionId": "uuid",
  "runtime": "simple-rag",
  "answer": "Full-time employees receive 25 days...",
  "sources": ["documents/policy-assistant/leave-policy.pdf"],
  "judged": true,
  "judgeScore": 4,
  "cached": false,
  "guardrailIntervened": false
}
```

- **`sources`** names each document the answer drew on by its key in the knowledge bucket (`documents/<useCaseId>/<file>`), whichever backend the use case is on, or `Reviewed answer: <question>` (or `Reviewed answer` on the Knowledge Base) for an answer a reviewer approved.
- **`judged`** says whether the judge scored the answer. When it's `false`, `judgeScore` is `null`: the judge is off for the use case ([turning the judge on and off](guides/building-use-cases.md#turning-the-judge-on-and-off)), or the guardrail blocked the answer.
- **`guardrailIntervened: true`** means the Bedrock guardrail blocked the question or the answer, and `answer` is its blocked message. A blocked answer isn't judged, sent for human review, cached or added to the conversation; it is recorded in the audit log.
- **A cached answer** has `"cached": true` and no `judgeScore`.
- **An answer sent to human review** ([when that happens](guides/building-use-cases.md#when-an-answer-goes-to-human-review)) isn't returned. The response says so instead, and the reviewer's decision later shows in the conversation ([Answers sent for review](#answers-sent-for-review)):

```json
{
  "requestId": "uuid", "useCaseId": "policy-assistant", "sessionId": "uuid",
  "answer": "Your question has been escalated for expert review. You will receive a verified answer shortly.",
  "escalated": true,
  "estimatedResponseTime": "15 minutes"
}
```

**`strands`, `managed-agent` and `pipeline` answer asynchronously**, because an agent or a chain of steps can take longer than API Gateway's 29-second limit. The question returns `202` once the router has checked it, without waiting for the agent; get the answer by polling ([below](#getting-an-async-answer)) or have it pushed to a WebSocket connection:

```json
{
  "requestId": "uuid", "useCaseId": "research-agent", "sessionId": "uuid",
  "status": "running",
  "message": "Your request is being processed. Poll GET /query/{requestId} for the result."
}
```

If the use case's semantic cache has an answer, an async use case returns it straight away instead, with `200` and `"cached": true`.

**Refusals:** `400` when `query` is missing, a field has the wrong type, the body isn't a JSON object, the `sessionId` doesn't follow the rule above or belongs to a conversation with another use case, or pre-validation rejects the question; `404` for an unknown or inactive use case, or someone else's `sessionId`; `429` when the caller's, the use case's or the deployment's daily token budget is used up ([Cost Budget Exhaustion](runbooks/cost-budget-exhaustion.md)), and `503` while the platform's AI is switched off, or when a budget can't be checked.

---

## Getting an async answer

`GET /query/{requestId}`

Poll every few seconds until `status` is no longer `RUNNING`. Results are kept for 24 hours.

| `status` | HTTP | What else is in the body |
|---|---|---|
| `RUNNING` | `202` | Nothing yet |
| `COMPLETED` | `200` | `answer`, `sources`, `judged`, `judgeScore` and `guardrailIntervened`, as for `simple-rag` |
| `ESCALATED` | `200` | `answer` saying the question has gone to an expert, `escalated: true`. The reviewer's decision isn't added here; it's shown in the asker's conversation ([Answers sent for review](#answers-sent-for-review)) |
| `FAILED` | `200` | `error`, a message for the user, such as that the request couldn't be completed, with the request ID to quote, or that an action may already have been made. Never the error itself, which is in the logs |

Every body also has `requestId`, `useCaseId`, `sessionId` and `completedAt`.

Only the caller who asked can get the answer. An unknown or expired `requestId`, or one someone else asked, returns the same `404`, so request IDs can't be used to read other people's answers.

---

## Use case registry

Registering, changing and removing use cases. Changes take effect on the next question, with no deploy. [Building use cases](guides/building-use-cases.md) explains the settings in context.

| Request | Body | Returns |
|---|---|---|
| `GET /registry` | `?includeDeregistered=true` (administrators) | `200` with `useCases` (the active use cases open to the caller, or every one for an administrator, sorted by display name) and `count`. With `includeDeregistered=true`, an administrator also gets the deregistered use cases (`active: false`, and `deletionId` while one is being deleted or its deletion failed) and `deletions`: every use case deleted for good, newest first, with `deletionId`, `deletedUseCaseId`, `startedAt`, `completedAt`, `requestedBy`, `requestedByName`, `status` and `counts`. Administrators also get `defaults`: the value each setting has when a use case leaves it out, from the deployment's configuration and the current AppConfig flags, such as `{"modelId": "eu.anthropic.claude-sonnet-4-6", "maxTokens": 2048, "judgeConfidenceThreshold": 3, …}`. `enableLlmJudge`, `enableSemanticCache` and `enableHitlEscalation` there are the deployment's switches: when one is `false`, it's off for every use case. They also get `choices`, the AWS resources the settings that name one can be set to, each as `{"id", "name"}`: `guardrails`, `models` (inference profiles and on-demand foundation models that produce text, with `kind`; with `allowedModelIds` set, only those, including any Bedrock doesn't list, such as a custom model, with `kind` `listed`, and `closed: ["models"]`, saying the list is every model that can be saved; never a prompt router), `promptRouters` (when the deployment defines any: each router a `simple-rag` use case can choose as its `modelId` now, as `prompt-router:<name>` with `kind` `router` and its two models in `description`; a router that's switched off isn't listed), `prompts` (Prompt Management), `agentFunctions` (the deployment's Lambdas tagged `AcceleratorRole: agent`) and `toolSources` (the `allowedTools` entries the deployment has: each target of its AgentCore Gateway as `gateway:<target name>`, and each of its `mcpServers` as `mcp:<server name>`, each with its `kind`; a Gateway target also has its `status` and, when the Gateway's tool list can be read, its `tools`, each a `name` and `description`). A list the registry can't read is left out; they're read at most every 5 minutes. For administrators, a use case that shares its knowledge index with others also has `indexSharedWith`: their IDs, which answer from its documents too (a use case being deleted for good isn't listed). For administrators, a use case with settings above their [maximum](configuration.md#maximums) also has `overMaximum`, with each one's maximum, such as `{"maxTokens": 8192}`; it isn't stored, and the settings still apply. For administrators, a use case whose `modelId` is a prompt router it can't use (not in `promptRouters`, switched off in AppConfig, or on a runtime that doesn't route) also has `promptRouterProblem`, saying why; it isn't stored, and the use case still answers, with its fallback model or the deployment's |
| `POST /registry` | The use case's fields (below) | `201` with the stored use case. `409` if an active use case has the same ID, or one being deleted. A deregistered one's settings are replaced, and its documents, reviewed answers, conversations and cached answers come back with the new ones; for a different use case, choose a new ID or delete the old one first ([reusing a use case ID](guides/building-use-cases.md#removing-a-use-case)) |
| `GET /registry/{useCaseId}` | — | `200` with the use case, or `404`, also when it isn't open to the caller, so its existence isn't confirmed. For administrators, with `indexSharedWith` when other use cases search the same knowledge index, and `overMaximum` when a setting is above its maximum |
| `PUT /registry/{useCaseId}` | Only the fields to change; a field set to `null` is removed, so the deployment's value applies again (not `runtime`, `active`, `pipeline`, `allowedGroups` or `allowedTools`) | `200` with `useCaseId`, `updatedAt` and `updatedBy`, and `indexMove` (`fromIndex`, `fromBackend`, `toIndex`, `toBackend`) when the change gave the use case another index or backend: its documents and reviewed answers are being moved there in the background ([changing a use case's index](guides/building-use-cases.md#knowledge-indexes)). `409` if the use case doesn't exist. `useCaseId` can't be changed. `400` for a change of `runtime` while `modelId` is a prompt router that runtime can't use, unless the same change sets a plain `modelId` or removes it |
| `DELETE /registry/{useCaseId}` | — | `200` with `active: false`. Nothing is deleted. `PUT /registry/{useCaseId}` with `{"active": true}` re-registers it with its settings; `POST` with the same ID registers it again with new settings, keeping its documents and conversations |
| `GET /registry/{useCaseId}/deletion` | — | `200` with `deletions`, the use case's deletions, newest first, each with `deletionId`, `deletedUseCaseId`, `startedAt`, `requestedBy` and `requestedByName`, `status` (`RUNNING`, `COMPLETE` or `FAILED`, with `error`), `steps` (every step in order), `done` (those finished), `counts` (how much each removed), `index`, `backend`, `indexShared`, and `indexSharedWith` (the use cases on the same index when it started, which lose its documents). Kept after the ID is registered again |
| `POST /registry/{useCaseId}/deletion` | — | Deletes a deregistered use case and its data for good, in the background: `202` with the deletion's record (below). `404` if there's no such use case. `409` if it's still registered, if one of its reviews is still waiting for a reviewer (decide it, or let it time out, first), or if it's already being deleted. While it runs, and after it fails, the use case can't be changed or registered again (`409`); starting it again after a failure carries on where it stopped |

**Deleting a use case for good.** Deregistering only switches a use case off. Deleting it removes, in order: its index in S3 Vectors or OpenSearch Serverless (or, when another use case uses the same index, only its own reviewed answers from it), its documents under `documents/<useCaseId>/` (the ingestion Lambda removes their chunks, or syncs the Knowledge Base, as for any deleted document), its reviewed answers' files, its golden dataset and Bedrock Model Evaluation files (`eval/<useCaseId>/`, `bedrock-eval-input/<useCaseId>/`, `bedrock-eval-results/<useCaseId>/`), its cached answers, its conversations with the AgentCore Memory taken from them, its ingestion records once every document is removed, and its registry record, so its ID can be registered again, starting empty. Its reviews and their decisions are kept, its audit records until they expire, and its evaluation scores in CloudWatch for 15 months. A record of each deletion is kept for good: who started it and when, the use case's settings at the time, and how much of each kind of data went. Administrators only.

Every field is checked: one with the wrong type, a value out of range or an unknown value is refused with `400`, naming the field, and so is a field the registry doesn't know, such as a misspelt name, rather than being ignored. `createdAt`, `createdBy`, `createdByName`, `updatedAt`, `updatedBy`, `updatedByName` and `overMaximum` are accepted, so a client can send back what it read, but never stored. A `ragTopK`, `maxTokens` or `maxConversationTurns` above its [maximum](configuration.md#maximums) is refused, unless the use case already has that value. The registry doesn't check that a model, guardrail, prompt or agent Lambda it's given exists; a wrong one fails when the use case is asked. It does check `allowedTools`: a Gateway target or MCP server the deployment doesn't have is refused with `400`.

Only administrators may register, change or deregister a use case. Administrators get every field back; anyone else, for a use case open to them, gets only `useCaseId`, `displayName`, `description`, `category`, `tags`, `runtime`, `active`, `suggestedQuestions` and `userFacing`, enough to offer the use case in an app. The registry adds `createdBy` and `updatedBy`, the caller IDs of the administrators who registered and last changed the use case, and `createdByName` and `updatedByName`, their email or name from the token for showing in a UI (the caller ID where the token has neither, as with `iam`); none can be set in a request.

**Fields.** Only `useCaseId`, `runtime` and `allowedGroups` are required, `pipeline` for a pipeline, and `allowedTools` for an agent in the shared Strands container. A setting you leave out uses the deployment's value from [`env.<env>.json`](configuration.md), where there is one. It isn't stored: the use case's record in the registry table has no attribute for it, never `null` or an empty string, and a text setting sent as `""` is refused with `400`. Setting a field to `null` in a `PUT` removes the attribute, so the deployment's value applies again. A use case without `modelId` and `fallbackModelId` follows the deployment's default models in AppConfig (`activeModel` and `fallbackModel`), so changing them there reaches it within about 15 seconds, with no deploy; one with its own keeps them ([changing settings without a deploy](configuration.md#changing-settings-without-a-deploy-appconfig)). If its own model is later taken off `allowedModelIds`, its questions are answered with the deployment's model instead, so it keeps working.

| Field | Type | Default | Description |
|---|---|---|---|
| `active` | boolean | `true` | `PUT` only: `false` deregisters it, like `DELETE` |
| `allowedGroups` | list of group names, or `["*"]` | — | Who may ask it: members of at least one of these groups, or every signed-in caller with `["*"]`, which can't be mixed with groups. Required, so a use case is open only on purpose, and can't be removed. Administrators need one of the groups too. A caller outside them doesn't see it listed, gets `404` fetching it and `403` asking it, and for a pipeline must be allowed on every step as well. Shown only to administrators. |
| `allowedTools` | list of `gateway:<target name>` and `mcp:<server name>` entries, `["*"]` or `[]` | — | `strands` in the shared container and `managed-agent` only: the tools its agent may use. A `managed-agent` use case takes `gateway:` entries only (`["*"]` is every Gateway tool), and without `allowedTools` has none; it uses an MCP server as a Gateway target, so an `mcp:` entry is refused with `400` saying so. `gateway:<target name>` gives every tool of that target of the deployment's AgentCore Gateway, including tools added to it later; `mcp:<server name>` every tool of that server in `mcpServers`. `["*"]` gives every tool the deployment has, now and later, and can't be mixed with names; `[]` none. The knowledge base search is always available. Required for an agent in the shared container, including when a change moves one there, and can't be removed; each name must exist in the deployment. Shown only to administrators. Pipeline steps use their own ([tools per use case](security.md#tools-per-use-case)) |
| `chunkStrategy` | `fixed` \| `semantic` \| `hierarchical` | `defaultChunkStrategy` | How its documents are split when ingested |
| `dailyTokenBudget` | number | no cap | Tokens a day across all the use case's users; `0` means no cap ([cost budgets](guides/building-use-cases.md#cost-budgets)) |
| `displayName`, `description`, `category`, `tags` | string, string, string, list | the ID, empty | Shown in UIs and returned by the registry. Chat UIs show the description when a conversation starts |
| `enableConversationMemory` | boolean | `enableConversationMemory` | Keep the conversation, so follow-up questions make sense |
| `enableHitlEscalation` | boolean | `true` | Send answers scored below the threshold to human review |
| `enableKeywordSearch` | boolean | on when the use case's store is OpenSearch Serverless | Search by keyword as well as by meaning; has no effect on the other stores ([keyword search](guides/building-use-cases.md#keyword-search)) |
| `enableLlmJudge` | boolean | `true` | Have the judge score each answer ([which settings to use](guides/building-use-cases.md#which-settings-to-use)) |
| `enableReranking` | boolean | on when the deployment has `rerankModelId` | Rerank each search's passages before the model reads them ([reranking search results](guides/building-use-cases.md#reranking-search-results)) |
| `enableSemanticCache` | boolean | `true` | Answer repeat questions from the semantic cache |
| `enableStreaming` | boolean | `false` | `simple-rag` only: stream the answer over the WebSocket as it's written. Has no effect while the judge and human review are both on ([streaming](configuration.md#streaming)) |
| `fallbackModelId` | string | `fallbackModelId` (`fallbackModel` in AppConfig) | The model tried when that one fails, and called first while that one keeps failing. Checked against `allowedModelIds` in the same way |
| `guardrailId` | string | the deployment's guardrail | A different Bedrock guardrail |
| `judgeConfidenceThreshold` | whole number, 1–6 | `judgeConfidenceThreshold` | The lowest score the use case accepts; 6 sends every answer to human review ([confidence thresholds](guides/building-use-cases.md#confidence-thresholds)) |
| `judgeGroundingMode` | `grounded` \| `coherence` | `grounded` | How strictly the judge checks answers ([grounding modes](guides/building-use-cases.md#grounding-modes)) |
| `judgePromptId`, `judgePromptVersion` | string | —, `"1"` | A [custom judge prompt](guides/building-use-cases.md#per-use-case-judge-prompts) |
| `knowledgeIndexName` | string | the `useCaseId` | Where its documents are kept and searched. It can't be one that an active use case with other `allowedGroups` uses ([knowledge indexes](guides/building-use-cases.md#knowledge-indexes)) |
| `maxConversationTurns` | whole number, 1–50 | `maxConversationTurns` | How many turns of the conversation are kept |
| `maxTokens` | whole number, 1–8192 | `maxTokens` | The most tokens each model call can write |
| `modelId` | string | `bedrockModelId` (`activeModel` in AppConfig) | The model that answers. With `allowedModelIds` set, it must be one of them or the request gets `400`, naming the allowed models |
| `pipeline` | list of `{stepId, useCaseId, description}` | — | `pipeline` only: the steps, in order ([building a pipeline](guides/building-use-cases.md#building-a-pipeline-use-case)). Each `useCaseId` must be a registered use case that isn't a pipeline, and each `stepId` unique, or the request gets `400` |
| `promptId`, `promptVersion` | string | —, `"1"` | Instructions from Bedrock Prompt Management instead ([prompt management](guides/building-use-cases.md#prompt-management)) |
| `ragTopK` | whole number, 1–50 | `ragTopK` | How many passages each search returns |
| `rerankModelId` | string | `rerankModelId` | The rerank model for its searches, such as `cohere.rerank-v3-5:0`, called in the deployment's `rerankRegion`. It must be one the deployment allows (`allowedRerankModelIds`, or either rerank model the platform knows when that's unset), or the request gets `400`, naming the allowed models; also `400` when the deployment has no `rerankModelId`. A model later taken off the list is replaced by the deployment's ([reranking search results](guides/building-use-cases.md#reranking-search-results)) |
| `runtime` | `simple-rag` \| `strands` \| `pipeline` \| `managed-agent` | — | How it answers ([choosing a runtime](guides/choosing-a-runtime.md)). `managed-agent` is refused when the deployment has `managedAgentRuntime: false` |
| `similarityThreshold` | number, 0–1 | `similarityThreshold` | How close a question must be to a cached one to use its answer |
| `strandsAgentFunctionName` | string | — | `strands` only: the agent Lambda to run. Its name must start with `<appName>-strands-`, as the platform can't invoke any other, and can end with an alias or version (`:live`). An ARN is refused. Without it, the agent runs in the shared AgentCore container |
| `suggestedQuestions` | list of up to 4 strings, each 1–200 characters | none | Example questions a chat UI offers when a conversation starts |
| `systemPrompt` | string | — | The model's instructions, written inline, up to 20,000 characters |
| `useCaseId` | string | — | The use case's ID, such as `policy-assistant`: 3–63 lowercase letters, numbers or hyphens, starting and ending with a letter or number. Used in requests, as its documents' folder and, by default, as its knowledge index. Can't be changed |
| `userFacing` | boolean | `true` | `false` for a use case people don't ask directly, such as a pipeline step that needs the previous step's answer, or one only another system calls. Apps that let people choose an assistant leave it out; it can still be called by its ID. It doesn't restrict access |
| `vectorStoreBackend` | `s3vectors` \| `opensearch` \| `bedrock-kb` | the deployment's | A different backend for this use case, one the deployment created ([letting use cases choose](guides/choosing-a-vector-store.md#letting-use-cases-choose)) |

`enableKeywordSearch`, `enableLlmJudge`, `enableHitlEscalation`, `enableReranking` and `enableSemanticCache` can only turn a feature off for the use case: when the deployment has it off, or for `enableReranking` has no `rerankModelId`, it's off for every use case, and `enableKeywordSearch` is off for any use case whose store isn't OpenSearch Serverless.

**Which runtimes use each setting.** `allowedGroups`, the judge, human review, cache, conversation and budget settings, `suggestedQuestions` and `userFacing` work the same for every runtime. The rest depend on the runtime:

| Setting | `simple-rag` | `strands` in the shared container | `strands` in its own Lambda | `managed-agent` | `pipeline` |
|---|---|---|---|---|---|
| `allowedTools` | No | Yes | No: its tools are in its code | Yes, `gateway:` entries and `["*"]` only | No: each step uses its own |
| `enableStreaming` | Yes | No: answers arrive whole | No | No | No |
| `knowledgeIndexName`, `vectorStoreBackend`, `chunkStrategy`, `enableKeywordSearch`, `enableReranking`, `rerankModelId` | Yes | Yes, in its search tool | Passed to it; used if its code does | Yes, in its search tool | No: each step uses its own |
| `modelId`, `fallbackModelId`, `maxTokens`, `guardrailId`, `ragTopK` | Yes | Yes | Passed to it; used if its code does | Yes | No: each step uses its own |
| `systemPrompt`, `promptId`, `promptVersion` | Yes | Yes | Passed to it; used if its code does | Yes | No: each step uses its own |

---

## Documents and reviewed answers

For administrators: the documents a use case answers from, in its folder of the knowledge bucket (`documents/{useCaseId}/`), and the answers reviewers approved for it. These routes work for any registered use case, including a deregistered one, whatever its runtime: `simple-rag` and pipeline steps retrieve from its documents, and agents search them. Copying files to the folder with the AWS CLI, as [Building use cases](guides/building-use-cases.md#building-a-simple-rag-use-case) shows, still works; these routes list, add and delete the same files.

| Request | Body | Returns |
|---|---|---|
| `GET /registry/{useCaseId}/corrections` | — | `200` with `corrections`, newest first, up to 100, each with `reviewId`, `question` (the general question that was added), `answer` (the approved answer), `reviewedAt` and `reviewedBy` (the reviewer's caller ID). With `nextToken` when there are more |
| `DELETE /registry/{useCaseId}/corrections/{reviewId}` | — | `200` with `reviewId` and `deleted: true`. `404` if it isn't one of the use case's reviewed answers, or was already removed |
| `GET /registry/{useCaseId}/documents` | — | `200` with `documents`, up to 100, each with `name` (its file name in the folder), `size` (bytes), `uploadedAt`, `status`, `chunksIndexed` (how many passages were indexed, or `null`: always for a use case on the Knowledge Base, which splits documents itself), `completedAt`, `uploadedBy` (who uploaded it through the console or API; `null` for a file copied into the bucket directly, or until ingestion starts on this version) and, when it failed, `errorMessage`. Also `fileTypes`, the extensions an upload can have for the use case's backend, and `maxUploadBytes`. With `nextToken` when there are more: pass it back as `?nextToken=` for the next page |
| `POST /registry/{useCaseId}/documents` | `fileName`, `size` (bytes) and `contentType` (optional, default `application/octet-stream`) | `201` with `uploadUrl`, `method` (`PUT`), `headers` to send with it (all of them), `expiresIn` (seconds, 900) and `replaces`, `true` when a document of that name is already there. `400` if `fileName` has an extension the use case's vector store doesn't read ([document types](guides/building-use-cases.md#document-types)), or `size` is over 50 MB |
| `DELETE /registry/{useCaseId}/documents?name={name}` | — | `202` with `name` and `status: "DELETING"`. Ingestion removes it from the index within a minute or two. `404` if there's no such document |

**Statuses.** `QUEUED` (uploaded, and ingestion hasn't started on this version yet), `PROCESSING`, `COMPLETE` and `FAILED`; for a Bedrock Knowledge Base use case also `SYNCING` and `WAITING_FOR_SYNC` (another sync is running). A failed document's `errorMessage` says why; [Document Ingestion Failures](runbooks/document-ingestion-failures.md) explains each. Reviewed answers saved for a Knowledge Base use case (in the folder's `corrections/`) and Bedrock's `.metadata.json` files aren't listed as documents.

**Uploading** takes two steps. `POST` checks the file and returns a URL signed for that file's name, size and type. The client then sends the file straight to S3, so it isn't limited by API Gateway's 10 MB payload limit:

```bash
curl -X PUT "$UPLOAD_URL" -H "Content-Type: application/pdf" \
  -H "x-amz-meta-uploaded-by: $UPLOADED_BY" --data-binary @leave-policy.pdf
```

Send every header in `headers` as it was returned. The `Content-Type`, the `x-amz-meta-uploaded-by` header (who asked for the URL, which the listing shows) and the file's size are signed, so S3 refuses the upload with `403` if any is missing or different, or if it's sent over plain HTTP. Ingestion starts a few seconds after it lands; a document of the same name is replaced and indexed again. `POST` refuses with `400` a name with folders, a leading dot or control characters, one ending `.metadata.json`, a type the use case's backend doesn't read, and a file that's empty or bigger than 50 MB. The types are `.pdf`, `.docx`, `.html`, `.htm`, `.csv`, `.txt` and `.md` with OpenSearch Serverless or S3 Vectors ([how each is read](guides/building-use-cases.md#building-a-simple-rag-use-case)), and `.pdf`, `.docx`, `.doc`, `.html`, `.csv`, `.xls`, `.xlsx`, `.txt` and `.md` with a Bedrock Knowledge Base.

**Removing a reviewed answer** takes it out of the use case's vector store, or, for a Knowledge Base use case, deletes its document so the next sync removes it. It also deletes the saved copy in the feedback bucket. S3 keeps the old version for 90 days ([removing every copy](runbooks/feedback-loop-failures.md#removing-every-copy-of-a-correction)). Questions stop finding it straight away, or after the sync. The review, its decision and the answer the asker was given are kept; the review records who removed it (`correctionDeletedAt`, `correctionDeletedBy`). An answer already cached in the semantic cache can still be served from it until the cache entry expires.


---

## Golden dataset and evaluation

For administrators: the golden dataset the nightly evaluation asks a use case each night, kept at `eval/{useCaseId}/golden-dataset.jsonl` in the knowledge bucket, and the result of its last evaluation ([RAGAS Evaluation Alerts](runbooks/ragas-evaluation.md)). Only use cases the evaluation can score take one: `simple-rag` for now. For another runtime, `GET` says why (`evaluable: false`) and the other routes refuse with `400`.

| Request | Body | Returns |
|---|---|---|
| `GET /registry/{useCaseId}/golden-dataset` | — | `200` with `evaluable` (and `notEvaluableReason` when it isn't), `dataset` (`null` when there's none, otherwise `questions`, each with `question` and any `ground_truth` and `contexts`, `count`, `uploadedAt` and `uploadedBy`, the name of whoever uploaded it through the API, or `null`), `lastEvaluation` (`null` until the use case has been evaluated; otherwise the run's result: `status` `completed` or `failed` with `error`, `evaluatedAt`, `model`, `judgeModel`, `ragasScores` by metric, `thresholds`, `questionsFailed` and `unscored`), `maxQuestions` (50) and `maxUploadBytes` (1 MB) |
| `POST /registry/{useCaseId}/golden-dataset` | `size` (bytes, up to 1 MB) | `201` with `uploadUrl`, `method` (`PUT`), `headers` to send with it, `expiresIn` (seconds, 900) and `next`, what to do once it's uploaded |
| `PUT /registry/{useCaseId}/golden-dataset` | — | Checks the uploaded file and makes it the golden dataset: `200` with `count` and `warnings`, such as questions with no `ground_truth`, which context recall can't be scored on. `400` with `details.problems`, each starting with its line number, when the file can't be used; the uploaded file is discarded and the dataset stays as it was. `409` if nothing was uploaded |
| `DELETE /registry/{useCaseId}/golden-dataset` | — | `200` with `deleted: true`. The use case isn't evaluated again until it has a dataset. `404` if it has none |
| `POST /registry/{useCaseId}/golden-dataset/run` | — | `202` with `status: "started"`: the evaluation of this use case runs in the background, as each night, usually within a few minutes, and its result then shows as `lastEvaluation`. `409` if the use case has no dataset or is deregistered |

**The file** is JSONL: one JSON object per line, with `question` (required, up to 2,000 characters), `ground_truth` (the correct answer, up to 5,000 characters) and, optionally, `contexts` (up to 20 passages you expect it to come from, a note for whoever checks a drop). Any other field is refused, so a misspelt `ground_truth` isn't silently ignored. At most 50 questions, the most a run asks.

**Uploading** takes three steps, as the admin console does: `POST` for a signed URL, the file sent straight to S3, then `PUT` to check it and put it in place:

```bash
curl -X PUT "$UPLOAD_URL" -H "Content-Type: application/jsonl" --data-binary @golden-dataset.jsonl
```

Copying the file to `eval/{useCaseId}/golden-dataset.jsonl` with the AWS CLI also works, without the checks.
---

## Human review

For reviewers: the answers the judge scored below a use case's confidence threshold. [HITL Queue Management](runbooks/hitl-queue-management.md) covers running the queue.

| Request | Returns |
|---|---|
| `GET /hitl` | `200` with `items` (the reviews waiting for a decision) and `count` |
| `GET /hitl/{reviewId}` | `200` with the review: the question, the draft answer, the judge's score and reasoning, and the sources. `404` if it doesn't exist |
| `PUT /hitl/{reviewId}` | `200` with `reviewId` and the new `status`, `APPROVED` or `REJECTED` |

`PUT /hitl/{reviewId}` takes:

| Body field | Type | Required | Description |
|---|---|---|---|
| `action` | `approve` \| `reject` | Yes | The decision |
| `correctedAnswer` | string | No | With `approve`: the answer the user gets, in place of the draft, up to 20,000 characters |
| `knowledgeQuestion` | string | No | With `approve`: a general version of the question, without personal details, up to 1,000 characters. **The approved answer is added to the use case's knowledge only with this.** Without it, the user still gets the answer, but nothing is indexed or saved to the feedback bucket. Other users can see the question as a source and be given the answer ([what's checked](#adding-an-answer-to-the-knowledge-base), [how it's used](#how-an-added-answer-is-used)) |
| `reviewerNotes` | string | No | Notes kept with the review, up to 5,000 characters. The asker sees them in their conversation ([Answers sent for review](#answers-sent-for-review)) |

The decision also shows in the asker's conversation: an approved answer replaces the message that it's in review. A review already decided returns `409`, as does a decision made in the first seconds after an escalation, before the review is ready: try again. A decision on a review of the caller's own question returns `403`, for administrators too: another reviewer must decide it.

### Adding an answer to the knowledge base

With `knowledgeQuestion`, the question and the approved answer are checked with Comprehend before anything is decided:

| Checked | Refused with `400` if Comprehend finds |
|---|---|
| `knowledgeQuestion` | Any personal details, such as names, emails, phone numbers, addresses, ages or ID numbers. Dates, times and web addresses are allowed |
| The approved answer (`correctedAnswer`, or the draft) | High-risk details, such as card, bank, passport, national ID, tax or health numbers, or passwords. Names and contact details are allowed, as answers often need them, so **the reviewer must check for them** |

The error names the types found, never the text. Matches that Comprehend scores below 0.5 are ignored. If the check fails, the response is `503`. After either error, nothing has been decided: try again, change the text, or approve without `knowledgeQuestion`. A blank `knowledgeQuestion` returns `400`. With `reject`, nothing is added. Comprehend checks the text as English and can miss things, so the checks support the reviewer and don't replace them.

Only the general question, the approved answer, its sources and the review and use case IDs are saved. The user's own question stays on the review.

The answer is saved, and then added, only once the approval has gone through. If a decision fails, the response is `500`, nothing is added, and the review goes back to waiting so it can be decided again. The answer is also added only while its review still approves it with the same question and answer.

### How an added answer is used

Here, the **knowledge base** is whatever the use case searches: S3 Vectors, OpenSearch Serverless or an Amazon Bedrock Knowledge Base. An added answer, called a **reviewed answer**, is saved with its general question. It can help answer later questions from anyone who may ask the use case, including questions its documents don't cover. It doesn't change the documents or train the model.

- **It's searched along with the documents.** It goes into the same index, and each question uses the closest matches in meaning, up to `ragTopK` (5 by default). They can be passages from documents, reviewed answers or both, so a lot of similar reviewed answers can push out useful passages.
- **It isn't a fixed reply.** The search might not find it. If it does, the model writes a new answer from everything that was found. With the judge and human review on, that answer can still go to review.
- **It doesn't take priority.** If a reviewed answer and a document disagree, the model can be given both and might use either. The judge can also accept a later answer because a reviewed answer supports it, so a mistake in one can spread.
- **It isn't updated or removed automatically,** even when the documents change. Remove it once it's out of date or the documents cover it ([removing a reviewed answer](#documents-and-reviewed-answers)). Until the cache entry expires or is cleared, an answer already cached can still be used, even after a reviewed answer is added or removed.
- **Its source name** is `Reviewed answer: <general question>`, with a long question shortened. With a Bedrock Knowledge Base it's just `Reviewed answer`, and the answer can be found after the next sync.
- **Other use cases can find it only if they share the index** ([sharing an index](guides/building-use-cases.md#knowledge-indexes)).
- **Adding a pipeline's answer doesn't improve its later answers.** It goes into the pipeline's own index, but each step searches its own use case's.

When to add an answer, and when to update the documents instead, is in [HITL Queue Management](runbooks/hitl-queue-management.md#when-to-add-an-answer-to-the-knowledge-base).

---

## Conversations

Each conversation is a session: one caller's questions to one use case, and the answers. A question sent without a `sessionId` starts a new one. The first caller to use a session owns it, and nobody else can list, read, continue or erase it: to them it returns `404`, as if it didn't exist. Turns are kept for 7 days after the conversation was last used, up to `maxConversationTurns` (20 by default); the oldest go first. With `enableConversationMemory` off for a use case, a question without a `sessionId` gets none.

| Request | Response |
|---|---|
| `GET /sessions` | `200` with `sessions`, the caller's conversations, most recently used first, and `count`. Each has `sessionId`, `useCaseId`, `title` (the start of its first question, up to 80 characters), `createdAt` and `updatedAt`. `limit` (1–100, default 50) sets how many. |
| `GET /sessions/{sessionId}` | `200` with the same fields and `turns`, oldest first, each with `role` (`user` or `assistant`), `content` and `createdAt`. An answer also has its `requestId`, and one sent for human review has `review` ([below](#answers-sent-for-review)). `404` if it isn't the caller's, or has expired |

```json
{
  "sessions": [
    { "sessionId": "3f2a…", "useCaseId": "policy-assistant", "title": "How many days of annual leave do I get?",
      "createdAt": "2026-11-16T09:12:03+00:00", "updatedAt": "2026-11-16T09:14:40+00:00" }
  ],
  "count": 1
}
```

### Answers sent for review

An answer sent for human review is kept in the conversation as what the caller was told, that an expert will review it, with `review: "PENDING"`. The draft isn't kept there, so a follow-up question doesn't build on an answer nobody has checked, and nothing is learned from it for AgentCore Memory. When a reviewer decides, the turn changes:

| `review` | `content` | Also |
|---|---|---|
| `PENDING` | "Your question has been escalated for expert review…" | |
| `APPROVED` | The approved answer: the reviewer's correction, or the draft if they approved it as it was | `reviewerNotes`, `reviewedAt` |
| `REJECTED` | "An expert reviewed this question and couldn't confirm an answer." | `reviewerNotes`, `reviewedAt` |

Later questions in the conversation see the new content. To show a decision, a client reads the conversation again, for example every 30 seconds while an answer in it is `PENDING`. A review can take up to `hitlTimeoutHours` (24 by default), longer than a WebSocket connection usually lasts, so decisions aren't pushed. A question asked without a conversation (`enableConversationMemory` off) has nowhere to show its decision; the asker hears only by email, if they're subscribed to the `UserTopicArn` topic ([deployment guide](guides/deployment.md#notification-emails)).

## Erasing a session

`DELETE /sessions/{sessionId}` deletes what the platform keeps about one conversation, for a user's right to erasure (GDPR Article 17): its conversation turns and title, and, when AgentCore Memory is in use, the caller's events in the session and the memories AgentCore extracted from them, whichever use case they're for. AgentCore Memory is filed under the caller's user ID, so a caller can only erase their own.

```json
{ "deleted": true, "sessionId": "3f2a…", "memoryEventsDeleted": 4, "memoriesDeleted": 2 }
```

Someone else's session returns `404`. A session with nothing left to delete returns the same response with zero counts. A failure returns `500` and is safe to retry. AgentCore extracts memories a few minutes after each turn, so a memory still being extracted when the request arrives is missed; send it again a few minutes after the last question to delete that too. Audit records and human reviews aren't deleted: [What an erasure request deletes](runbooks/managing-users.md#what-an-erasure-request-deletes) lists what stays and for how long.
