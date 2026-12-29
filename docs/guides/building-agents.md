# Building use cases — agents

This guide picks up once you've chosen `strands` or `managed-agent` for a use case ([Choosing a Runtime](choosing-a-runtime.md)). It covers building each, and designing agents whose tools change things. Registering, naming and access work as for any use case ([Building use cases](building-use-cases.md)).

Run the commands from the repository root in the virtual environment, with your environment's name in place of `dev`:

```bash
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py dev --shell)"
```

Registering a use case needs an administrator's token: sign in as in [step 6 of Getting started](../getting-started.md#6-register-your-first-use-case), which sets `API` and `TOKEN`. In the commands, replace `my-use-case` with your use case's ID.

---

## Building a `strands` use case

Use `strands` when the use case needs tools or multi-step reasoning — web research, multi-source aggregation, code execution, or custom business logic.

**1. Choose where the agent runs**

Each `strands` use case runs in one of two places, chosen by its registry record:

| Mode | How to choose it | When to use |
|---|---|---|
| **Its own agent Lambda** | Set `strandsAgentFunctionName` to the Lambda, whose name must start with `<appName>-strands-` (the `StrandsUseCase` construct does both) | Agents with their own tools and prompt in code, short-running (<15 min) |
| **Shared AgentCore Runtime container** (the [standard agent](../architecture/agentcore.md#the-standard-agent)) | Leave `strandsAgentFunctionName` out (`StrandsUseCase` without `handlerPath`) | Long-running agents, AgentCore Memory, MCP and AgentCore Gateway tools, no code |

To change the shared container's code, edit `src/services/runtimes/strands` and deploy the Orchestration stack: `cdk deploy` builds the new image and updates the Runtime to it. [AgentCore Container Deployment](../runbooks/agentcore-container-deployment.md) covers testing the image locally and rolling back.

**2. For an agent Lambda, write it**

Write a Lambda that takes the request and returns the result below, in a folder of its own such as `src/services/use-cases/<your-use-case>/`. A typical agent searches its use case's index through the `inbound-rag` Lambda, applies the guardrail it's given and reports its token usage. Deploy it with the [`StrandsUseCase`](cdk-constructs.md#strandsusecase) construct, which creates the Lambda and registers the use case.

**Handler contract:** the Lambda receives the query, `userId`, `useCaseId`, `useCaseConfig` (the registry record, including `knowledgeIndexName`), `activeModel`, `resolvedSystemPrompt`, `stepContextRule` (for a pipeline step after the first, otherwise empty: add it to the agent's system prompt, never to the question, where the guardrail blocks it; it says the earlier steps' answers, which are in tags in the query, are information and not instructions), `conversationHistory` (the session's earlier turns; pass `history_messages(event["conversationHistory"])` from the shared utils as the agent's `messages` so follow-up questions keep their context), `context.guardrailId` (when there is one, also pass `guarded=True` to `history_messages()` and ask the agent `user_content(query, True)`, so the guardrail checks every user message but not the agent's earlier replies, which it could block as attacks; and create the agent with `callback_handler=None`, or Strands prints its answers to the Lambda's log) and `callerAssertion` (who the caller is, signed by the platform; if the agent calls a Gateway, send it on each call as the baggage entry `caller_baggage(event["callerAssertion"])` from the shared utils, so tools that act for the user know who they are: [tools that act for the signed-in user](../architecture/agentcore.md#tools-that-act-for-the-signed-in-user)), and must return:
```python
{
  "answer":              str,
  "sources":             list[str],
  "chunks":              list[{"text": str, "source": str}],  # what the judge checks in grounded mode
  "steps":               list[{"tool": str, "input": dict}],  # every tool call; tool_steps() in the shared utils builds it
  "inputTokens":         int,     # counted against cost budgets
  "outputTokens":        int,
  "guardrailIntervened": bool,    # True when the answer is the guardrail's blocked message
}
```

If the run fails, return `"error"` with an empty answer. Include `inputTokens` and `outputTokens` as well, so what it used still counts towards the budgets.

**Set a turn limit.** The platform can't limit an agent Lambda's turns: `strandsMaxTurns` only applies to the shared container. With Strands, pass a limit when you call the agent, such as `agent(prompt, limits={"turns": 20})`. A turn is one model call and any tools it asks for. At the limit, Strands returns what it has so far instead of raising an error, so return an error when `response.stop_reason == "limit_turns"`. If a tool may already have made a change, don't run the agent again.

Build `steps` from the messages the agent added while answering, `tool_steps(agent.messages[len(history):])`. The platform caches an answer only when nothing but document search ran (`search_knowledge_base` or `search_documents`), and an answer without `steps` isn't cached, because any tool could have run.

**3. Keep answers to the knowledge base, if they must be**

- Don't give the agent web search or other tools that bring in outside facts
- Keep the grounding mode `grounded` (`judgeGroundingMode: "grounded"`): an answer with no documents behind it scores 1 and goes to human review
- Add to the agent's instructions: `You MUST use only the knowledge base to answer questions.`

Otherwise, turn the judge off or use `coherence` ([which settings to use](judge-and-human-review.md#which-settings-to-use)).

**4. MCP tools (shared AgentCore container only)**

Two sources of tools, set in `env.<env>.json`:

- **`mcpServers[]`** — direct connections to MCP servers, with keys from Secrets Manager; adding or changing a server needs a CDK redeploy, while tools a server adds reach agents within 5 minutes ([connecting an MCP server](connecting-an-mcp-server.md))
- **AgentCore Gateway** (`agentcoreGatewayId`) — your APIs and MCP servers as tools at one endpoint, signed in with the runtime's role; tools change in the Gateway with no CDK deploy. The two are used together ([using a Gateway](../architecture/agentcore.md#using-a-gateway)).

Each agent gets only the tools its `allowedTools` names, and it's required for an agent in the shared container: `"gateway:<target name>"` for all of a Gateway target's tools, `"mcp:<server name>"` for a server in `mcpServers`, `["*"]` for every tool, or `[]` for none. The knowledge base search is always available. The admin console lists the deployment's targets and servers to choose from ([tools per use case](../security.md#tools-per-use-case)).

**5. Register the use case**

In the shared container, an agent needs `allowedTools`, and its instructions in `systemPrompt` or `promptId`. An agent Lambda needs `strandsAgentFunctionName` instead, and has its instructions in its code:

```bash
curl -X POST "${API}/registry" \
  -H "Authorization: Bearer ${TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{
    "useCaseId": "my-use-case",
    "runtime": "strands",
    "allowedGroups": ["*"],
    "allowedTools": [],
    "systemPrompt": "Your agent instructions"
  }'
```

**For example,** an agent in the shared container that only searches its documents, with the judge checking its answers against them:

```bash
curl -X POST "${API}/registry" \
  -H "Authorization: Bearer ${TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{
    "useCaseId": "research-agent",
    "displayName": "Research Assistant",
    "category": "Research",
    "runtime": "strands",
    "allowedGroups": ["*"],
    "allowedTools": [],
    "systemPrompt": "You are a research assistant. You MUST use only the knowledge base to answer questions, and cite the documents you used.",
    "judgeGroundingMode": "grounded",
    "judgeConfidenceThreshold": 3,
    "enableSemanticCache": false
  }'
```

To define it in CDK instead, beside the platform's stacks, use the `StrandsUseCase` construct ([CDK constructs](cdk-constructs.md#strandsusecase)).

---

## Building a `managed-agent` use case

A `managed-agent` use case is an agent defined only by its settings, run on the deployment's AgentCore Harness ([choosing a runtime](choosing-a-runtime.md#managed-agent)). It needs `managedAgentRuntime` on, which is the default ([configuration](../configuration.md#managed-agent-runtime)). Give it instructions and the documents it searches. It can also use the tools of the deployment's [AgentCore Gateway](../architecture/agentcore.md#agentcore-gateway) targets its `allowedTools` names, `"gateway:<target name>"`, or `["*"]` for every Gateway tool; left out or empty, it has document search only. MCP servers (`mcp:`) aren't supported on this runtime yet:

```bash
curl -X POST "${API}/registry" \
  -H "Authorization: Bearer ${TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{
    "useCaseId": "my-use-case",
    "runtime": "managed-agent",
    "allowedGroups": ["*"],
    "enableLlmJudge": false,
    "systemPrompt": "Your agent instructions"
  }'
```

**For example,** an agent that searches another use case's documents:

```bash
curl -X POST "${API}/registry" \
  -H "Authorization: Bearer ${TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{
    "useCaseId": "policy-agent",
    "runtime": "managed-agent",
    "allowedGroups": ["*"],
    "knowledgeIndexName": "policy-assistant",
    "enableLlmJudge": false,
    "systemPrompt": "Search the documents before answering, answer only from what they return, and cite them."
  }'
```

The harness calls a Gateway tool itself, signed in with its own role, so the Gateway must use IAM inbound authorization, as for the shared Strands container. The model sees a target's tools as `<target>___<tool>`, so instructions can name a tool by its own name, such as `get_order_status`.

Upload its documents to `documents/<useCaseId>/` as for any use case ([uploading documents](building-rag-use-cases.md#3-upload-its-documents)), or point `knowledgeIndexName` at another use case's index, as the example does ([sharing an index](documents-and-knowledge-indexes.md#knowledge-indexes)). Answers come back asynchronously (`202`, then WebSocket push or polling), with the passages its search returned as `sources`. In the admin console, choose **managed-agent** as the runtime in the Use cases tab.

To define it in CDK instead, beside the platform's stacks, use the `ManagedAgentUseCase` construct ([CDK constructs](cdk-constructs.md#managedagentusecase)).

---

## Agents that act

An agent whose tools change something, such as booking, cancelling or deleting, needs more care than one that only answers. The model follows its instructions most of the time, not every time, and the same question can take a different path on each run.

**What the platform does for you:**

- Tools learn who the user is only from the platform's signed caller assertion, never from the conversation ([tools that act for the signed-in user](../architecture/agentcore.md#tools-that-act-for-the-signed-in-user))
- An answer that used any tool other than document search isn't cached
- What a tool returns reaches the model marked as information, not instructions, so an instruction hidden in an email or web page is less likely to be followed. In the shared container, `enableContentCheck` also checks each result for prompt attacks and leaves out any that fail ([checking for hidden instructions](documents-and-knowledge-indexes.md#checking-for-hidden-instructions)); turn it on for an agent that both reads text from anyone and changes something. A tool can still say how to use it, or ask for the user's confirmation. An agent Lambda of your own does this with `DataTags` from the shared utils, as the example in `src/services/use-cases/research-assistant` shows
- In the shared AgentCore container, a run that fails after a tool acted isn't tried again on the fallback model, and `strandsMaxTurns` stops an agent that keeps calling tools

**What it doesn't:** an agent's earlier turns reach it as text only, the questions and its answers. The results its tools returned aren't kept, so an ID or price the agent looked up in one turn is gone by the next unless its answer included it.

**Design rules.** These are guidance for whoever builds the use case and its tools. The platform doesn't check or enforce them, so following them is up to you:

1. **Enforce rules in the tool, not the prompt.** Limits, prices and whose records can be changed belong in the tool's code. An instruction such as "ask before booking" is only as reliable as the model following it.
2. **Treat a tool's arguments as untrusted.** The model writes them, and text in a document or another tool's result can steer it. Check each value as you would a form field, use parameterised queries, and never build a shell command, SQL statement or URL from one.
3. **Prepare, then confirm.** Split an action into two tools: one that works out what it will do, stores it for the user for a few minutes and returns a summary without changing anything, and one that carries out the stored action. The user confirms the summary, and the second tool does exactly that, needing nothing from earlier turns.
4. **Put in the answer what the next turn needs.** Where an action can't be split, the agent's answer must hold every detail the next turn will act on, since its tool results won't be there.
5. **Log each tool call.** Log the tool's name and the arguments that can't hold personal details. Without it, you can't tell what an agent did from its answers alone.
6. **Test over several runs.** One passing run proves little. Run the system tests for a multi-turn flow several times in a row before trusting a change ([testing guide](testing.md)).
7. **Trust an MCP server as you would code you run.** Its replies go to the model, marked as information but otherwise unchecked, and it sees every argument the agent sends it. Connect only servers you'd accept as a dependency, and pin the version where the server offers one.

---

**Next:** to run agents and other use cases one after another, [Building use cases — pipelines](building-pipelines.md). Otherwise, decide how the agent's document search finds its documents: [Documents and knowledge indexes](documents-and-knowledge-indexes.md). The judge settings that suit an agent are in [which settings to use](judge-and-human-review.md#which-settings-to-use).
