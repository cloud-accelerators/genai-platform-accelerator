# ADR-024: Managed-Agent Runtime on AgentCore Harness

**Date:** 19 Nov 2026  
**Status:** Accepted  
**Deciders:** Platform Engineering  
**Requirement:** FR-41 in the [requirements](../../requirements.md)

---

## Context

[ADR-020](ADR-020-bedrock-agent-runtime-legacy.md) removed the `bedrock-agent` runtime and planned a configuration-driven agent runtime in its place. Today an agent needs `strands`: either a use case's own agent Lambda, or the shared Strands container on AgentCore Runtime, whose image the deployer builds and pushes. Many agents need no custom code: a model, instructions, the use case's documents and a few tools. Teams moving from Bedrock Agents, now in maintenance mode, expect to describe an agent as settings, not code.

Amazon Bedrock AgentCore Harness runs an agent loop that AWS manages. A harness holds a model, a system prompt, tools and limits, and runs each session in its own microVM on a hidden AgentCore runtime. `InvokeHarness` streams the answer back. Tools can be AgentCore Gateway targets, remote MCP servers, AWS-hosted browser and code interpreter, or *inline functions*, which the caller runs itself. CloudFormation has `AWS::BedrockAgentCore::Harness`, and CDK 2.275 has `CfnHarness`.

### What a spike on dev showed (19 Nov 2026)

A throwaway harness on dev (eu-west-2), public and then in the VPC's private subnets:

| Question | Finding |
|---|---|
| Built-in tools | Unless `allowedTools` says otherwise, every call gets `shell`, `read`, `write`, `edit`, `web_fetch`, `subagent`, `retrieve_context` and `todo_write`, at about 2,400 input tokens a call. An inline tool is named `@<name>` in `allowedTools` (its bare name drops it); with `["@search_documents"]` a call took about 600 input tokens |
| Creating a harness | Ready in about 4 minutes in public mode and 9 minutes in a VPC. It creates a hidden AgentCore runtime with a 15-minute idle timeout and an 8-hour lifetime by default |
| Failure | An unknown model raises an event-stream error with code `runtimeClientError`, carrying Bedrock's `ValidationException` text |
| Guardrail | A guardrail in `bedrockModelConfig.additionalParams.guardrailConfig` blocks a denied topic. The stop reason is `guardrail_intervened`, a value boto3's model doesn't list, and the call uses no tokens. `ApplyGuardrail` also works on the text |
| History | The harness keeps a session's messages itself, so a follow-up sends only the new message. Sessions don't see each other's history. A full message list is accepted too |
| Memory | With AgentCore Memory attached, the harness writes the session's turns to it as events, and its role needs `DeleteEvent` as well as `CreateEvent` |
| One harness for many use cases | Each call can override the model, system prompt, tools, allowed tools, iteration limit and timeout. A system prompt and an `eu.` Sonnet profile given on the call replaced the harness's own |
| Our own tool | An inline function ends the turn with stop reason `tool_use` and its input. The caller runs it and sends back only the `toolResult` on the same session, and the agent answers from it |
| Response time | The first call in a new session took about 6 seconds, and later calls in the same session about 1.6 seconds, in either network mode |
| VPC | Works in private subnets with egress through a NAT. Its security group could be deleted three minutes after the harness, unlike the Strands runtime's, which network interfaces held for up to 8 hours |

Not measured: what a session costs. The harness itself is free, and its microVM is billed like AgentCore Runtime: active CPU, and memory for as long as the session is open, idle time included.

## Decision

**Add a fourth runtime, `managed-agent`, that runs a use case's agent on one AgentCore Harness shared by the whole deployment.** A use case is still only a registry record: registering one creates no AWS resources and needs no deploy.

### 1. One harness per deployment

Orchestration creates one harness (`names.underscored("managed_agent")`) with:

- the deployment's default model and a neutral system prompt, both replaced on every call
- `allowedTools: []`, so a call that forgets to name its tools gets none
- memory **disabled** (see 5)
- an idle session timeout of 60 seconds, the minimum
- the network of the Strands runtime: in the VPC with the AgentCore security group when `serviceNetwork` is `vpc` and `agentcoreInVpc` is true, otherwise public.

A new setting, `managedAgentRuntime` (default `true`), lets a deployment in a Region without AgentCore Harness leave it out. With it off, the registry refuses `runtime: "managed-agent"`.

### 2. The async path, through agent-dispatcher

`managed-agent` is an agent runtime, so the router returns 202 and the agent-execution state machine runs it, as for `strands` and `pipeline` ([ADR-011](ADR-011-step-functions.md)). agent-dispatcher gains an adapter that:

1. builds the call from the use case: model and fallback from `choose_models()`, system prompt from Prompt Management or `systemPrompt` with the user's long-term memories added (as the Strands container does), `maxTokens`, the guardrail, and the tools
2. calls `InvokeHarness` and folds the stream into text, tool calls, stop reason and token usage
3. when the turn stops with `tool_use`, runs each inline tool and sends the results back on the same session, up to an iteration limit
4. stops the session when the request ends (`StopRuntimeSession` on the harness; its runtime refuses a stop sent to it directly), so a session's microVM isn't billed while idle
5. returns the runtime contract every agent runtime returns: `answer`, `sources`, `chunks`, `steps`, `inputTokens`, `outputTokens`, `guardrailIntervened`, `error`.

Unknown stop reasons are treated as a failed request, not an answer.

### 3. Documents through an inline tool, with the passages returned

Each agent gets one inline tool, `search_documents`, which the adapter runs against the use case's own index and backend through inbound-rag, `ragTopK` passages at a time. The adapter keeps every passage it returns, and the result carries them as `sources` and `chunks`. So `managed-agent` returns the passages behind its answer from the start, which the evaluation of agent use cases needs (FR-25), and the runtime calls no vector store itself.

### 4. Tools: never the built-in ones

Every call sets `allowedTools` explicitly: `@search_documents` plus the use case's own tools. The built-in tools (shell, files, web fetch, sub-agents) are never allowed. They would let a question run commands in the microVM and fetch any URL, and they add about 1,900 input tokens to every call.

A use case names its other tools in `allowedTools`, as for the shared Strands container:

- `gateway:<target>`: a target of the deployment's AgentCore Gateway. The Gateway is passed as one `agentcore_gateway` tool named `gateway`, with IAM outbound auth, and each target becomes `@gateway/<target>___*` in `allowedTools`. `["*"]` becomes `@gateway`, every tool on the Gateway
- `mcp:<server>`: not supported at first. The Strands container's MCP servers are container settings with secrets in headers, and passing those on every call isn't designed yet. **Update (24&nbsp;Nov&nbsp;2026):** decided, see [MCP servers through the Gateway](#mcp-servers-through-the-gateway).

The AgentCore browser and code interpreter aren't offered. They can be added later as tools a use case opts into.

### 5. History and memory stay the platform's

The platform already keeps conversations (ConversationStore) and long-term memory (AgentCore Memory, written by `save_turn`), and erases both when a user deletes a session. The harness keeping its own copy would put a user's turns in a second place to erase, and the spike showed attached memory writes them as more events.

So each request gets its **own** harness session, its ID built from the request ID, and sends the conversation's earlier turns as messages with the new question, exactly as the Strands container receives `conversationHistory`. The session ends with the request (2, step 4), so nothing outlives it. The harness's memory stays disabled.

The cost is a cold start on every request, about 6 seconds, which the async path absorbs. Reusing the conversation's session would bring follow-ups down to about 1.6 seconds, at the cost of a second history to keep in step and erase (see the alternatives).

### 6. Guardrail, failover and budgets

- **Guardrail (changed 30&nbsp;Nov&nbsp;2026):** agent-dispatcher applies the use case's `guardrailId`, or the deployment's, with `ApplyGuardrail`, and the harness gets no guardrail. It checks every user message together before the agent runs and sends on the text with personal details hidden, then checks the answer before returning it. A block sets `guardrailIntervened`, and the answer is the guardrail's message. If a check can't be made, the request fails. See [Why agent-dispatcher applies the guardrail](#why-agent-dispatcher-applies-the-guardrail).
- **Failover ([ADR-010](ADR-010-model-failover.md)):** `choose_models()` picks the model, as everywhere else. A `runtimeClientError` that says the model is throttled, unavailable or not found counts a failure for that model and retries the request once on the fallback, in a new session, unless the agent has called a tool other than document search, which could repeat a change (ADR-010, amended 30&nbsp;Nov&nbsp;2026).
- **Budgets:** the stream's token usage is added up across all the calls of a request and reported in `inputTokens` and `outputTokens`, so `CostEnforcer` counts it like any other runtime's.
- **Limits:** an iteration limit and a timeout for each request, as deployment settings with defaults. A use case override can come later if one is needed.

### 7. Everything else as for agents

- The LLM judge is off, as for other agents: it checks answers against retrieved documents, which is a RAG check.
- A `pipeline` step can use a `managed-agent` use case.
- The optional UseCases stack gains an example `managed-agent` use case that answers from the sample HR policy, so every runtime still has one.
- The harness role gets `bedrockModelResources(this, config)`, Gateway invoke when the Gateway exists, and the log and trace permissions AgentCore needs. agent-dispatcher gets `InvokeHarness` and `StopRuntimeSession` on the harness, and `ApplyGuardrail` on the account's guardrails (a use case can name any of them).

### Built so far

The runtime is built and checked on dev in eu-west-2 with the public network (20&nbsp;Nov&nbsp;2026). Three things differ from the design or were found on the way:

- **Gateway tools came after the first build.** The registry refused `gateway:` entries until their naming was tested on dev (23&nbsp;Nov&nbsp;2026, eu-west-1): the model sees a target's tools as `<target>___<tool>`, `@gateway/<target>___*` allows one target's tools, and a target the Gateway doesn't have leaves the agent without them rather than failing. The harness runs Gateway tools itself within the stream. When the model calls one together with `search_documents`, the harness stops with `tool_use` and returns both calls; the adapter answers only `search_documents`, and the harness runs the Gateway tool on the next call. A target name can be at most 51 characters, so its pattern fits the 64 that `allowedTools` allows.
- **agent-dispatcher bundles its own boto3.** The Lambda runtime's is too old for `InvokeHarness`'s `runtimeUserId`.
- **Permissions:** `InvokeHarness` is authorised as `bedrock-agentcore:InvokeAgentRuntime` on the harness, and `StopRuntimeSession` is called with the harness ARN and authorised against the harness's endpoint (`runtime-endpoint/DEFAULT`). Called with the runtime's ARN, it fails: the runtime is managed by the harness and can't be called directly.

Measured on dev: about 750 tokens and about $0.0007 of runtime time (0.0022 vCPU-hours, 0.054 GB-hours) per request, all cold starts.

### MCP servers through the Gateway

**Decision (24&nbsp;Nov&nbsp;2026):** a managed agent uses an MCP server through the deployment's AgentCore Gateway, with the server added as one of its MCP server targets and named as `gateway:<target>`. It doesn't name servers in `mcpServers` directly (`mcp:<server>`): the registry, the admin console and the `ManagedAgentUseCase` construct refuse that, with a message saying to add the server to the Gateway instead.

**Checked on dev** (eu-west-1, in a VPC): the ExampleTools stack's mock MCP server, added to the example Gateway as the target `expenses-rates` with an API key the Gateway holds, answered a managed agent's tool call through the Gateway, as it did a Strands agent's. Creating the target makes the Gateway list the server's tools, which checks the server works with it. No platform code was needed: managed agents already used Gateway targets, and an MCP server target is one.

**Why not the direct route as well.** agent-dispatcher could pass each named server to the harness's own remote MCP tool on every request, with its headers read from Secrets Manager. That was weighed and not built for now:

- the server's key would leave Secrets Manager and travel in every harness request, where behind the Gateway the platform never handles it
- it would be a second way to do what the Gateway already does, with code in agent-dispatcher, the registry and the console to build and keep working as the harness changes
- it sends fixed headers only, while the Gateway also offers OAuth, including a user's own sign-in, and SigV4, which many remote MCP servers need
- the harness's remote MCP tool hasn't been tried with headers

It would save a deployment that wants managed agents with MCP servers from setting up a Gateway. That's recorded as FR-125, to build when a deployment needs it.

### Why agent-dispatcher applies the guardrail

**Decision (30&nbsp;Nov&nbsp;2026):** the guardrail first went to the harness in `additionalParams.guardrailConfig`. On dev, it blocked a user's "Yes, please book it." as a prompt attack. Bedrock checks every message in a call as user input unless some are marked with `guardContent`, so it was checking the agent's own earlier booking summary. `InvokeHarness` messages can't hold `guardContent`, and `additionalParams` go to Bedrock's Converse API as they are, so Strands' `guardrail_latest_message` setting can't be turned on there (and is ruled out below). The Strands runtime had the same fault, and marks its user messages instead.

**Checked on dev** (eu-west-1, the airline example's guardrail, with no booking tools):

| Test | Result |
|---|---|
| The blocked conversation as plain messages | Blocked 3 times out of 3 through Converse, the harness and Strands |
| The same user messages with a short assistant reply | Allowed 3 times out of 3 through Converse and the harness |
| Only the newest message marked (Converse) | The conversation was allowed, but an email in an earlier user message reached the model and an attack in one wasn't caught |
| Every user message marked | The conversation was allowed 3 times out of 3 through Converse and Strands. Through Converse, the email stayed hidden and the earlier attack was blocked |
| `ApplyGuardrail` on the user's messages | Allowed the real messages, blocked an attack and a passport number, and hid an email |
| `ApplyGuardrail` on answers | Allowed the booking summary. With the deployment's guardrail, whose grounding check is on, a test answer was allowed without a source |
| An attack in a tool result (Converse) | Not checked, with or without the question marked |
| Long input | Converse and `ApplyGuardrail` both took 60,000 characters and refused 120,000, with the same limit |

**The trade-off:** Bedrock no longer checks each model call. The model's text between tool calls isn't checked, so the guardrail can't stop the agent there before its next step. A tool may already have acted when the final answer is blocked. That isn't new or only true of this runtime: on dev, with Bedrock checking every model call, a managed agent and a Strands agent each saved a traveller and then had their answer blocked. A blocked turn isn't saved to the conversation, so if the user asks again, the agent can't tell from it what was done.

The impact is low for agents that only read, as the user sees only the checked answer. For agents that change things, the safeguards belong in the tools and the client application, whatever the runtime: permissions and limits, changes that are safe to repeat, and confirmation enforced outside the model where it matters ([tools that act for the signed-in user](../agentcore.md#tools-that-act-for-the-signed-in-user)). Checking the text between tool calls wouldn't replace them, so the platform doesn't add another check there.

**What the harness logs:** because the answer is checked after the harness returns it, the harness's own log held answers that were then blocked. Before this change it held only the refusal. The harness runs OpenTelemetry's Bedrock instrumentation, which logged the instructions, user messages, tool calls and results, and answers. On dev (30&nbsp;Nov&nbsp;2026), every copy found of a request's made-up details in that log came from it. So the harness sets `OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT=false`, and `OTEL_SEMCONV_STABILITY_OPT_IN=gen_ai_unredacted_attributes=`, which redacts the same text in Strands' own telemetry, should the harness record it. AWS doesn't document either for the harness, so a system test checks that a request's text isn't in its log. If a harness update brings it back, that test fails and this decision needs another look.

`AWS_GENAI_CONTENT_EXTRACTION_OPT_OUT` and `DISABLE_ADOT_OBSERVABILITY` weren't used: other projects report that the first moves the text to traces, and the second removes all of the telemetry.

**What the harness measures:** the harness's OpenTelemetry metrics went to CloudWatch with dimensions that are new for every request: the agent loop's cycle ID, each tool call's ID and the session's host name. On dev (16&nbsp;Dec&nbsp;2026), one system-test run created 526 custom metrics that no one could chart or alarm on, each billed for every hour it received data. So the harness also sets `OTEL_METRICS_EXPORTER=none`. Its traces and logs stay on, AgentCore's own metrics for it don't come from this exporter, and the platform's metrics come from agent-dispatcher. A system test checks that the harness's log holds no metric with those dimensions.

AgentCore creates its runtimes' log groups with no expiry, so the stack sets `logRetentionDays` (90 days by default) on the harness's and the Strands container's. Logs written before these settings keep their text until then.

**Alternatives:**

- **Mark only the newest message.** Ruled out by the results above.
- **Keep the harness's guardrail and accept the false alarms.** They stop users confirming an action, and weakening the prompt-attack filter would weaken it for real attacks too.
- **Use the harness's guardrail only when there's no history.** It would check every model call for a first message, but leave two ways of checking to build and test, with the protection changing after the first message.

If the harness supports marked messages later, its own guardrail can be looked at again.

### Marking tool results as information

**Decision (29&nbsp;Dec&nbsp;2026):** what a tool returns can hold an instruction written to steer the agent (FR-130). agent-dispatcher puts what document search returns in tags the text can't imitate, and the system prompt says that anything a tool returns is information, not instructions.

**Gateway tools' results have no tags.** The harness runs those tools within its own loop. Its `afterToolCall` hook can call a Lambda, but AWS documents only an allow or deny answer: it can't change the result, and a deny stops the run without removing it. So for these the instruction in the system prompt is the only protection. With Claude Haiku 4.5 called directly, it held as well without tags as with them (0 of 5 planted notes followed either way). If the hook can change results later, tag them there. For the same reason, `enableContentCheck` checks a managed agent's document passages but not its Gateway tools' results.

**Not chosen:** a response interceptor on the Gateway. The Gateway is the deployer's, and the Strands container uses it too and tags the results itself.

## Consequences

**Positive:**

- An agent is a registry record: model, instructions, documents and tools, with no code, no container image and no deploy.
- One harness serves every use case, and an unused one costs nothing.
- Agents answer from the use case's documents with the passages returned, so evaluating them needs no special case.
- Built-in tools are off by construction, and the Gateway is the one route to other systems, as it is for the Strands container.
- No user data stays in the harness after a request.

**Negative:**

- A cold start of about 6 seconds on every request.
- With a guardrail, the model's text between tool calls isn't checked, and each request makes one or two `ApplyGuardrail` calls.
- Each request also bills a microVM for its length, which no token budget counts. The cost per request isn't measured yet. Before the build merges, about 20 requests on dev are measured from AgentCore's CPU and memory usage metrics, and the result goes in the [running costs](../../running-costs.md). If it isn't well below the model's cost per request, the session's memory limits and alternative B are revisited before going further.
- Orchestration deploys take longer the first time: about 4 minutes for the harness, 9 in a VPC.
- AgentCore Harness is new. Its stop reasons already include one boto3 doesn't list, and the naming of inline and Gateway tools in `allowedTools` is found by testing, not documented. The adapter's tests and a system test pin the behaviour this ADR relies on.
- In a VPC, the harness needs egress (a NAT) like the Strands runtime. A deployment with no internet egress (FR-75) can't use it yet.

**Not decided here:**

- The AgentCore browser and code interpreter. (`mcp:<server>` tools were decided on 24&nbsp;Nov&nbsp;2026, below.)
- Streaming the answer over the WebSocket.
- A use case's own iteration limit.

## Alternatives considered

### A: One harness per use case

Rejected. Registering a use case would create AWS resources and take minutes, every use case would need its own role, and per-call overrides make it unnecessary.

### B: Reuse the conversation's harness session

Rejected for now. Follow-ups would be faster (about 1.6 seconds), but the harness would hold a second copy of each conversation: it would need erasing with the session, it would miss what the platform adds to a conversation (cached answers, answers corrected in human review), and an idle timeout would silently drop it. Worth revisiting if latency matters more than that.

### C: Let the harness keep memory in AgentCore Memory

Rejected. The platform writes long-term memory itself and erases it per session. A second writer to the same memory, under its own event layout, would make erasure harder to prove.

### D: Search documents through a Gateway target

Rejected. A Lambda behind the Gateway would also work, but the adapter would no longer see the passages to return them, and every use case's index would need to be reachable through one Gateway target.

### E: Keep agents on `strands` only

Rejected. It leaves teams moving from Bedrock Agents with code to write and a container to build for agents that are only configuration.

## Related

- [ADR-006](ADR-006-agentcore-integration.md): AgentCore integration
- [ADR-010](ADR-010-model-failover.md): model failover
- [ADR-011](ADR-011-step-functions.md): Step Functions for the async runtimes
- [ADR-020](ADR-020-bedrock-agent-runtime-legacy.md): removing `bedrock-agent`, which planned this runtime
- [ADR-021](ADR-021-service-network.md): the service network
