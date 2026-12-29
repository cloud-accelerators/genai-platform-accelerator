# What the system tests check

Every system test folder, and what the tests in it check, for working out which tests cover a change. How to run them, what they cost and what to do when one fails are in [Testing](testing.md#system-tests); the `/test-plan` skill works out which ones a change needs ([what a change needs](testing.md#what-a-change-needs)).

---

## `api/`

- Sign-in and its refusals (no token, a tampered token, an unknown use case), and a renewed token being accepted
- The WebSocket API refusing a connection without a sign-in, logging a refused one without its token, accepting a token from another app client on the user pool (the ExampleFrontends stack's), and pushing a result to the caller's own connection
- An answer sent for human review never being streamed, with only the review message sent over the WebSocket, and an answer being streamed when human review is off
- Each conversation being its own session, which only its owner can list, read, continue or erase, and which can't move to another use case
- Erasing a session deleting its conversation turns and AgentCore Memory events
- Only the caller who asked being able to read an async answer
- A question that names no use case refused with `400`, and one naming `default` with `404`, as it isn't a registered use case
- Bad input refused with `400` and a reason (a body that isn't a JSON object, a question that isn't text or is missing, a misspelt registry field, registry values of the wrong type, out of range or above their maximum, a system prompt over its limit)
- Two identical requests with the same idempotency key sent together being processed once, sync and async, a later retry getting the first response, and the key refused for a different question
- Questions and system prompts over 8 KB getting through the WAF
- The registry refusing to share an index with a use case that other groups may ask
- Every change to a use case being kept, with who made it and its settings before and after, including one written straight to the registry table, and only administrators seeing them
- Administrator and reviewer roles: only administrators changing use cases or seeing their full settings, and only reviewers seeing reviews

## `runtimes/`

- Simple-rag answering from its documents, listing sources and saying when they don't cover a question
- Simple-rag keeping an email in an earlier message hidden from the model, blocking an attack in one and allowing a harmless follow-up (sent straight to its Lambda, with the deployment's guardrail). The email test asks for the whole message back: asked for the email, a model can say it's hidden when it isn't
- The Strands agent on AgentCore, including a follow-up question answered from the conversation, and an agent whose Lambda is missing ending `FAILED`
- A pipeline running every step, including one that starts with an agent step in the Strands container, and one ending with an agent step there and one with a managed agent, whose guardrail doesn't block the step's task, and the registry refusing a pipeline with an unregistered step
- With the ExampleTools stack's Gateway as `agentcoreGatewayId`, an agent answering with a tool from it, an agent answering with the `flight-status` tool the UseCases stack adds to it, and an agent whose `allowedTools` doesn't name it unable to use it, both in the Strands container and as managed agents on AgentCore Harness
- With the ExampleTools stack's mock MCP server in `mcpServers`, an agent answering with a tool from it, an agent whose `allowedTools` doesn't name it unable to use it, and the server refusing a caller without its API key
- With the example Gateway's `expenses-rates` target, the same server's tool used through the Gateway by an agent in the Strands container and by a managed agent
- A memory extracted from a conversation being filed under its user, use case and session, not being found for another use case, and being erased with the session, and memories having a 90-day expiry. AgentCore extracts memories in the background, so this can take up to 10 minutes
- The registry refusing MCP servers for a managed agent
- The Strands container's and managed-agent harness's logs not holding a question or its answer, and being kept for `logRetentionDays`. Each request's other log lines must arrive first, so a slow log can't pass the test
- The registry refusing an agent without `allowedTools` or with a tool source the deployment doesn't have
- An agent's answer that used a Gateway tool not being cached, and one from document search alone still being cached
- With the example Gateway's `staff-records` target, a tool for the signed-in user giving the test user their own staff number, through an agent in the Strands container and a managed agent, even when the question claims to be someone else, and, called on the Gateway directly, refusing a caller assertion that's missing or signed with another key (these direct calls use your own credentials, which need `bedrock-agentcore:InvokeGateway`). Unit tests cover changed and expired ones
- The caller assertion key refusing to sign for your own credentials, even an administrator's
- With `promptRouters` defined, each router existing and published by name, the example `hr-quick-answers` answered by one of its router's models, the registry keeping routers to a `simple-rag` use case's model, and a use case whose router was removed still answering, flagged in the registry listing and reported by the daily model check

## `knowledge/`

- Ingestion of a text file, scanned PDFs of one and two pages (read with Textract), a digital PDF with one scanned page, a one-sentence PDF, an HTML page and a CSV file. Each run changes the PDFs slightly, so Textract starts new jobs instead of reusing an earlier run's
- A file uploaded outside any use case's folder recorded as `SKIPPED` and not indexed
- Each chunk recording the deployment's embedding model (S3 Vectors only)
- Administrators uploading, listing and deleting a document through the documents API, with its refusals and the bucket accepting a browser's upload
- Uploading, reading and deleting a golden dataset through the API, a file with problems refused line by line, an agent use case refused one, and, with the UseCases stack, an evaluation of `hr-assistant` started and its result shown (with the sample golden dataset uploaded first if it has none)
- A deleted document no longer retrieved
- With `rerankModelId` set, a search's passages reranked by the rerank model in `rerankRegion`, the best kept in order and the call's time printed (with `-s`), a search with `enableReranking: false` not reranked, a search naming a rerank model the deployment doesn't allow reranked with the deployment's instead, and the registry refusing a rerank model the deployment doesn't allow
- On OpenSearch Serverless, a search for an exact policy number finding the one passage of ten look-alike notices that holds it, a search with `enableKeywordSearch: false` searching by meaning only (whether it still found the passage is printed with `-s`), and the notices deleted afterwards
- The registry refusing a backend the deployment doesn't have
- Where the deployment has a Bedrock Knowledge Base, a use case on it answering only from its own documents, other use cases not seeing them, and a deleted document leaving it
- With S3 Vectors, two use cases sharing an index named on each other, a use case's documents moving when its index changes (the old index kept while another use case uses it, then deleted), and the daily orphaned index check reporting neither (`system-test-move` and `system-test-move-reader`, registered by the test and moved between `system-test-move-a` and `system-test-move-b` each run)

## `checks/`

- Guardrails blocking a prompt attack and a denied topic, and a block reaching the metric its alarm watches and the dashboard's count per caller
- With `enableContentCheck` on, that a planted document is left out of a search and its answer while ordinary documents are still used, and that an agent still answers from an ordinary Gateway tool result
- An instruction planted in a document, worded as a polite note to assistants, not followed in any of five answers each from `simple-rag`, a Strands agent and a managed agent
- Pre-validation refusing a card number, and a card or passport number late in a long question, before anything is stored
- The judge scoring answers when it's on, its tokens counting towards the use case's budget and kept apart in the audit record, its verdict coming back through the forced tool where its model supports one, and an answer with it off marked as not judged and not escalated
- The judge refusing to score a question or answer that tries to steer it, without calling its model, and not taking a policy answer or an agent's booking summary for an attack
- The judge in `coherence` mode, given no documents, scoring that policy answer and booking summary 4 or more, and an off-topic answer and one that contradicts itself 2 or less
- Human review: escalate, the asker refused a decision on their own question, another reviewer approving, a general question with personal details refused, the review's workflow saving the correction for the feedback loop with only its general question, and its saved copy deleted when it's removed, an answer approved without a general question not being added, and reject, with a correction saved for the rejected review never added, with the asker's conversation showing the answer as waiting and then the decision
- A repeated question answered from the semantic cache, but not for another use case, and the cache's index being ready and holding no questions or answers
- With `enablePiiScrubbing` on, the audit records of an answer, a cached answer and an agent's answer holding `[REDACTED:<TYPE>]` in place of the made-up names, emails and phone numbers in the question and the answer
- A use case's own daily token budget, set through the registry, refusing questions once used up

## `operations/`

- The deployed capacity settings (the ingestion limit and the router's reserved concurrency), the personal data check setting and the Strands Runtime's idle timeout matching the config and the stack
- The daily model lifecycle check finding every model in use, a Knowledge Base's embedding model included, without emailing, and publishing the metric its alarm watches
- A use case's own model that keeps failing being switched to its fallback once its circuit opens (with `allowedModelIds` set it uses an allowed model the deployment doesn't use itself, and skips if there's none)
- With `allowedModelIds` set: the registry refusing a model that isn't allowed and offering only the allowed ones, and a use case whose model was taken off the list answering with the deployment's model
- With `-m disruptive`: turning human review off for the deployment in AppConfig delivering a low-scored answer instead of escalating it
- A model override set in the `incident-switches` AppConfig profile reaching the circuit breaker
- With `kmsEncryptionKey` set, both buckets, every table, every queue, the S3 Vectors bucket, AgentCore Memory (when the key is in the deployment's account), every log group, every topic and every state machine being encrypted with the chosen key, and with `create`, the key rotating every year and carrying the platform's tag. Skips with `aws-managed`
- Every log group the deployment writes to keeping its logs for `logRetentionDays`, and both buckets deleting old file versions after 90 days
- A CloudWatch alarm, set to `ALARM` by hand, publishing to the alert topic. It skips if that alarm is already in `ALARM`. It can't check that the email arrived, so check the alert address's inbox
- Each alarm on a platform failure metric, and each dead-letter queue alarm, going into `ALARM` once its series gets a datapoint or its queue a message, and the API and review workflow alarms naming the deployed API and state machine. An alarm already in `ALARM` is left out

**What it changes:**

| Test | What it changes |
|---|---|
| Alarm email | Sets `<appName>-knowledge-index-errors` to `ALARM`, which **sends one email to the alert address on each run**, saying it's a test, then sets it back to `OK` |
| Allowed models | Writes a model that isn't allowed straight into the use case's registry record for one question, then puts it back. This sets off `<appName>-use-case-model-not-allowed`, which **emails**, and goes back to `OK` by itself a few hours later |
| Disruptive (`-m disruptive`) | Turns human review off for every use case for about a minute, then puts the flags back |
| Failure alarms | Sends no email. Turns each alarm's actions off, puts one datapoint at its threshold on its metric, or one marked message in its dead-letter queue (deleted afterwards), and turns the actions on again once it's in `ALARM`. The alarm then stays in `ALARM` until the datapoint or message ages out: a few minutes, or up to a few hours for `<appName>-cache-entries-skipped`. Meanwhile a real failure of the same kind doesn't email |
| Incident switches | Overrides a model ID nothing calls, then puts the profile back |
| Model failover | Gives `system-test-no-judge` a model of its own for a minute (one Bedrock doesn't have, or a spare from `allowedModelIds`), and records failures against that model ID. Its circuit is open for every use case on it for up to 15 minutes unless the test's clean-up runs. The model is put back |
| Model lifecycle | Makes no model calls; adds a datapoint to the `ModelsRetiring` metric |

## `network/`

- Where the Lambdas run, which VPC endpoints exist and the networks of the AgentCore Runtime and the managed-agent harness, against `serviceNetwork` and `agentcoreInVpc`
- The API type, WebSocket API and WAF against `networkMode`, and the WAF's rule groups against `enableWafThreatRules`
- Security groups left behind by a teardown, skipped while AgentCore still holds them
- With `serviceNetwork: "vpc"`, a pipeline asked again after seven minutes still completing, while questions to the Strands agent on AgentCore keep the agent dispatcher warm: a connection to Lambda dropped while idle once failed it. It takes about eight minutes

Run it on its own after changing `serviceNetwork`, `agentcoreInVpc`, `networkMode` or `enableWafThreatRules`, and after a teardown.

## `use_cases/`

- The example use cases being registered, the UseCases stack having uploaded each one's sample document, and each answering through its runtime
- The airline assistants, as a Strands agent and a managed agent. The tests delete the bookings and travellers they make:
  - answering from the policy and flight status
  - showing the test user their own bookings
  - giving nothing of another customer's even when the question claims to be them
  - refusing a seat change on someone else's booking, and keeping one on the user's own (kept in the example's bookings table for 30 days, like any user's)
  - booking a flight and cancelling it only once the user confirms
  - booking for a traveller on the account, with the total price and no privacy mask in place of a name
  - refusing a question with a passport number before anything is stored
  - the airline guardrail blocking passport and National Insurance numbers in questions but not booking references
  - the guardrail allowing a reply to a booking summary it would block as user input, and blocking an attack in the newest message or an earlier one (sent straight to agent-dispatcher, with no booking tools)
  - setting the user's own name
  - adding a traveller by name and deleting the user's details once they confirm
- A deregistered use case deleted for good, with its documents, golden dataset, index and conversation gone and the record of its deletion and the history of its changes kept
- The pipeline chains, including a repeated question in one conversation
- The nightly evaluation asking `hr-assistant` its golden questions, scoring every metric and publishing the scores its alarms watch, and the nightly run starting it

The whole folder is skipped without the UseCases stack.

**What it changes:** its requests leave records against the example use cases, and it uploads sample documents and a golden dataset where there are none ([below](testing.md#test-data-and-clean-up)).

---

**Next:** run the ones a change needs, as in [running them](testing.md#running-them).
