# Amazon Bedrock AgentCore features

AgentCore is Amazon Bedrock's managed agent infrastructure layer. The Accelerator uses three features, can use a fourth, Gateway, when you give it one, and deliberately omits two others.

| Feature | Accelerator status | Summary |
|---|---|---|
| **Runtime** | ✅ Included | Managed container runtime for Strands agents |
| **Memory** | ✅ Included | Long-term memory extraction across sessions |
| **Identity (WorkloadIdentity)** | ✅ Included | User-scoped agent invocations |
| **Gateway** | ⚙️ Optional (`agentcoreGatewayId`) | Your APIs and MCP servers as tools at one endpoint, used alongside `mcpServers` |
| **Code Interpreter** | ❌ Not included by default | Sandboxed Python execution — add per use case when needed |
| **Browser** | ❌ Not included by default | Managed headless browser — add when web access is required |

---

## What's included

### Runtime

A `strands` use case runs in one of two places. Without `strandsAgentFunctionName`, it runs in the **standard agent**: one container on AgentCore Runtime that every such use case shares, built by `cdk deploy` from `src/services/runtimes/strands` and pushed to the CDK bootstrap repository, tagged by its contents. The Runtime provides the container's lifecycle, scaling and per-session isolation. With `strandsAgentFunctionName`, it runs in that **dedicated agent Lambda**, which the agent dispatcher reaches through the Strands adapter at [src/services/runtimes/strands/src/handler.py](../../src/services/runtimes/strands/src/handler.py).

Runtime tracing is off by default; see [Enabling AgentCore tracing](../configuration.md#enabling-agentcore-tracing) to switch it on.

### The standard agent

The standard agent is the platform's no-code agent: registering a `strands` use case without `strandsAgentFunctionName` gives you an agent, with no code to write and nothing to deploy. It isn't a container AWS supplies. It's this project's own image, [src/services/runtimes/strands](../../src/services/runtimes/strands):

| Part | What it is |
|---|---|
| Base image | The official `python:3.12-slim` image from Docker Hub, pinned to an exact version and digest in the `Dockerfile` |
| Packages | The [Strands Agents SDK](https://strandsagents.com/) (AWS's open-source agent library), the MCP client, and FastAPI and uvicorn to serve it, all pinned in `requirements.txt` ([updating them](../runbooks/agentcore-container-deployment.md#updating-packages-and-the-base-image)) |
| Application | [agentcore_handler.py](../../src/services/runtimes/strands/src/agentcore_handler.py): the two routes AgentCore Runtime calls, `POST /invocations` and `GET /ping`, on port 8080 |

**How each answer is made.** For every question, the container builds a fresh Strands agent from the use case's registry record and the request the router sends:

- **Model:** the use case's `modelId`, or the deployment's model, or its fallback first while that model keeps failing (the router checks before dispatching), at most `maxTokens` per answer. If Bedrock is throttled or unavailable, it tries the fallback model once, as `simple-rag` does, and counts the failure in the cost-budgets table, so repeated failures switch the model for later requests.
- **Guardrail:** the use case's or the deployment's, applied to every model call.
- **Instructions:** the use case's Prompt Management prompt (`promptId`, with `{{date}}`, `{{useCaseId}}` and `{{userName}}` filled in), or else its `systemPrompt`, or else built-in instructions: *"You are a trusted enterprise AI assistant. Use the search_knowledge_base tool to find relevant information. Always cite your sources. If the answer is not in the knowledge base, say so clearly."*
- **Conversation:** the session's earlier turns, which the router loads from DynamoDB, become the agent's starting messages, so a follow-up question keeps its context. Turns are tidied into the alternating shape Bedrock needs: a question whose answer failed is left out.
- **Long-term memory:** at the start of a conversation, the user's preferences from AgentCore Memory are added to the instructions, as context about the user rather than a source of facts ([Memory](#memory)).
- **Tools:** `search_knowledge_base`, always, which searches the use case's own index and backend for `ragTopK` passages through `inbound-rag`; the model decides when to search, with what query and how often. Plus the tools of the AgentCore Gateway targets and MCP servers the use case's `allowedTools` names ([Which agents get the tools](#which-agents-get-the-tools)).

It returns the answer, its sources, the passages it retrieved (which the judge checks), its token use and whether the guardrail intervened. The router then applies the judge, human review, the semantic cache, budgets and the audit record as for any runtime.

**What it doesn't do.** It's a single agent with Strands' standard loop: the model calls tools until it can answer. It has no tools of its own beyond the knowledge base search, no planning step or sub-agents, and doesn't stream: answers arrive whole, asynchronously. For work across several use cases, use a [pipeline](../guides/building-use-cases.md#building-a-pipeline-use-case).

**When to use something else.**

| Need | Use |
|---|---|
| Answers from documents, plus tools you connect | The standard agent |
| Tools or logic written in code, short-running (under 15 minutes) | A dedicated agent Lambda (`strandsAgentFunctionName`), such as the UseCases stack's `research-assistant`; it receives the same request, including `conversationHistory` ([building a `strands` use case](../guides/building-use-cases.md#building-a-strands-use-case)) |
| An agent loop AWS runs, with no container to maintain | AgentCore Harness, planned as the `managed-agent` runtime ([ADR-024](adr/ADR-024-managed-agent-runtime.md)) |
| Your own agent image | Bring your own agent container, planned ([requirements](../requirements.md)) |

Because the standard agent is this project's image, you own its updates: rebuild it when the base image or a package has a fix ([image scanning](../runbooks/agentcore-container-deployment.md#image-scanning)).

### Memory

The runtime router saves every turn, whatever the use case's runtime, as an event in AgentCore Memory, filed under the user and the session; the async post-processor does the same for agent and pipeline answers. An answer sent for human review isn't saved, so nothing is learned from a draft nobody has checked. In the background, a few minutes later, AgentCore distils each user's **preferences** from the events, such as their role, how they like answers set out and recurring concerns, and files them under `/accelerator/users/{userId}/{sessionId}/preferences`, kept for 90 days. At the start of each new conversation (a new session) the router retrieves the user's preferences from all their sessions, under `/accelerator/users/{userId}/`, and passes them to the runtime. The Strands agent adds them to its instructions as context about the user, not as a source of facts: it still searches the knowledge base for the answer. An answer given them is personal, so it isn't stored in the semantic cache, which everyone who asks the use case shares.

Only preferences are extracted. AgentCore can also summarise sessions and extract facts, but those restate earlier answers: an agent given them answers from memory instead of the use case's documents, so the judge can't check the answer against its sources, and the memory goes stale when a document changes. Personal data nothing uses isn't kept either. Summaries and facts filed before the platform stopped extracting them are never passed to a runtime, and expire within 90 days.

```mermaid
flowchart TB
    Session["Session\nruntime router and async post-processor"]
    Turns[("DynamoDB\n{appName}-conversations\nraw turn content · short-term")]
    Events[("AgentCore Memory events\nper user and session")]
    Extract["Preference extraction\nin the background, minutes after each turn"]
    Prefs[("/accelerator/users/{userId}/{sessionId}/preferences\n90 days")]

    Session <-->|"turn history for the Converse API"| Turns
    Session -->|"each turn"| Events --> Extract --> Prefs
    Prefs -->|"a new session: the user's preferences from every session"| Session
```

Memory complements the short-term conversation history in DynamoDB, which holds raw turn content for Bedrock Converse API injection. Memory keeps what's lasting about the user; DynamoDB holds verbatim turns.

Filing memories per session costs some consolidation: a preference stated in two sessions is kept twice, and retrieval's search picks the best matches. In return, a session can be erased exactly. `DELETE /sessions/{sessionId}` deletes the caller's events in the session, listed by the caller's user ID so nobody can erase anyone else's, and every memory under `/accelerator/users/{userId}/{sessionId}/` ([API reference](../api-reference.md)). A memory still being extracted when the request arrives is missed; asking again a few minutes later deletes it. The layout is defined once, in `src/infra/lib/agentcore-memory.ts`.

### Identity (WorkloadIdentity)

The Lambdas that call the Runtime (the runtime router and the agent dispatcher) are granted `bedrock-agentcore:InvokeAgentRuntimeForUser` and pass the signed-in caller's ID, so each agent session runs for that user. Long-term memory is kept per user by the platform itself, which files every turn under the user and the session ([Memory](#memory)).

---

## AgentCore Gateway

AgentCore Gateway is a managed service that turns your APIs, Lambda functions and existing MCP servers into tools for agents, published at one MCP endpoint. It holds the credentials each backend needs, so the agent never sees them, and logs every tool call.

The shared Strands container takes tools from two places, used together:

| | `mcpServers` | AgentCore Gateway (`agentcoreGatewayId`) |
|---|---|---|
| Where tools are defined | MCP server URLs in `env.<env>.json` | Registered in the Gateway, in the console or with the API |
| Add or change a server | Edit `env.<env>.json` and deploy the Orchestration stack; a tool the server adds reaches agents within 5 minutes | Change it in the Gateway; agents get it within 5 minutes, with no deploy or restart. A tool an MCP server target adds needs a [sync](#new-tools-on-an-mcp-server-target) first |
| Backend credentials | Secrets Manager secrets named in the headers, read by the container | Held by the Gateway |
| Tool audit log | The container's logs | The Gateway logs every tool call |
| Best for | A few tools, development | Production, many tools, tools shared with other agents |

**Which to use.** Start with `mcpServers` for a few tools while developing, such as a public MCP server or one your team runs ([connecting an MCP server](../guides/connecting-an-mcp-server.md)). For production, use a Gateway: it can sit in front of REST APIs (from an OpenAPI or Smithy description), Lambda functions **and MCP servers**, so the MCP servers you'd otherwise connect directly can go behind it, with their credentials, and every tool is managed in one place. The two work together, so you can move tools to the Gateway one at a time.

### Using a Gateway

1. **Create the Gateway** in the console or with the `bedrock-agentcore-control` API, with **IAM inbound authorization**, and register your tools as its targets.
2. **Set its ID** in `env.<env>.json` and deploy the Orchestration stack:
   ```json
   "agentcoreGatewayId": "tools-abc123"
   ```
   The deploy gives the Runtime's role `bedrock-agentcore:InvokeGateway` on that Gateway.
3. **Check the agent has the tools.** The container connects to `https://<gatewayId>.gateway.bedrock-agentcore.<region>.amazonaws.com/mcp`, signing each request with its role (SigV4), and logs `gateway_connected` with the number and names of the tools, in the AgentCore Runtime's log group (`/aws/bedrock-agentcore/runtimes/…`). It reads the tools when it starts and again when an agent runs, once the list is due: every 30 seconds while it has none, then every 5 minutes. AgentCore starts the container once per deploy and starts each conversation's session from that saved state, tools list included, so a session's first request reads the list again once it's more than 5 minutes old. A tool that wasn't ready at the deploy, or a target you add or change later, reaches agents within about 5 minutes, without a deploy or restart. If it can't connect, it logs `gateway_connection_failed` and the agent runs without the Gateway's tools until the next try.

The Gateway also offers its own tool-search tool, `x_amz_bedrock_agentcore_search`, alongside yours, and names your tools `<target>___<tool>`, such as `office-hours___get_office_hours`.

**To try it without building a Gateway,** deploy the ExampleTools stack on a dev or test deployment and use its Gateway's ID in step 2 ([try it](#trying-it-with-the-example-gateway)).

#### New tools on an MCP server target

The Gateway keeps its own copy of an MCP server target's tools, read when the target is created or updated. With the target's default listing mode it doesn't notice tools the server adds, changes or removes later: call `SynchronizeGatewayTargets` on the Gateway after each such change, and the container picks the new list up within 5 minutes after that. With the CLI, from the repository root in the virtual environment, first set your Gateway's ID (`agentcoreGatewayId`) and list its targets:

```bash
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py dev --shell)"
GW=your-gateway-id
aws bedrock-agentcore-control list-gateway-targets --region ${REGION} --gateway-identifier ${GW} --query "items[].[name,targetId,targetType]" --output text
```

Then synchronise the MCP server target by its ID:

```bash
TARGET=the-target-id
aws bedrock-agentcore-control synchronize-gateway-targets --region ${REGION} --gateway-identifier ${GW} --target-id-list ${TARGET}
```

The target shows `SYNCHRONIZING` until it's done, then `READY` with a new `lastSynchronizedAt`. A target in `DYNAMIC` listing mode asks the server each time instead, so needs no sync, but it can't be used with the Gateway's tool search or with OAuth sign-in on a user's behalf (authorization code), and listing its tools fails while the server is down. Choose `DYNAMIC` for a server someone else runs, such as a supplier's, whose tools change without anyone telling you, unless you need either of those. Keep the default for a server you run, and synchronise as part of releasing it. Set the mode when you create or update the target; in CDK, `addMcpServerTarget` has no setting for it, so override `TargetConfiguration.Mcp.McpServer.ListingMode` on the target's `CfnGatewayTarget`. Other targets, such as Lambda functions and OpenAPI or Smithy descriptions, offer the tools you registered, so need no sync.

### How a tool call works

The platform itself runs no MCP server (the ExampleTools stack's mock is an example, not part of it). **The Gateway is the MCP server**, hosted by AWS, and **the shared Strands container is its MCP client**. Behind the Gateway, a target such as a Lambda function doesn't speak MCP at all: the Gateway turns each MCP tool call into an ordinary invocation. The agent's knowledge base search isn't MCP either: it's a Python tool in the container that invokes the `inbound-rag` Lambda directly.

Taking the example Gateway's tool, here's what happens when a `strands` use case is asked "When is the HR helpdesk open?":

```mermaid
sequenceDiagram
    autonumber
    participant C as Client
    participant R as Router and agent workflow
    participant A as Strands container (MCP client)
    participant M as Bedrock model
    participant G as AgentCore Gateway (MCP server)
    participant L as Tool Lambda
    Note over A,G: At startup, then every 5 minutes (every 30 seconds while it has none)
    A->>G: MCP tools/list, signed with the runtime role (SigV4)
    G-->>A: office-hours___get_office_hours, x_amz_bedrock_agentcore_search
    C->>R: POST /query
    R->>A: Invoke the agent
    A->>M: The question, the instructions and every tool
    M-->>A: Call office-hours___get_office_hours, office = hr-helpdesk
    A->>G: MCP tools/call, signed with the runtime role
    G->>G: Check the caller may invoke it (bedrock-agentcore:InvokeGateway)
    G->>L: Invoke with the arguments, using the Gateway's own role
    L-->>G: Hours: Monday to Thursday, 07:45 to 16:15
    G-->>A: The MCP tool result
    A->>M: The tool result
    M-->>A: The answer
    A-->>R: The answer, with token counts
    R-->>C: 202, then the answer by polling or WebSocket push
```

The model decides which tools to call, and may call several, or the same one more than once, before it answers. The Gateway takes part in steps 1–2 (listing the tools) and 7–11 (one tool call); the rest is the same for every `strands` use case ([request flows](request-flows.md)).

### Which agents get the tools

An agent in the **shared container** gets the tools its use case's `allowedTools` names, alongside its knowledge base search: `"gateway:<target name>"` for all the tools of a Gateway target, `"mcp:<server name>"` for a server in `mcpServers`, `["*"]` for every tool, or `[]` for none ([tools per use case](../security.md#tools-per-use-case)). The Gateway names each tool `<target name>___<tool name>`, which is how the container tells which target a tool belongs to. An agent that runs in **its own Lambda** (`strandsAgentFunctionName`), such as the UseCases stack's `research-assistant`, gets only the tools in its code. To give it a Gateway's tools, connect to the Gateway from that code.

A **`managed-agent`** use case gets Gateway tools the same way, `"gateway:<target name>"` or `["*"]` for every Gateway tool. It can't name a server in `mcpServers` (`mcp:`): to give it an MCP server, add the server to the Gateway as an MCP server target, as the example Gateway does with `expenses-rates` ([connecting an MCP server](../guides/connecting-an-mcp-server.md#managed-agents-and-the-gateway)). The platform passes the Gateway to the AgentCore Harness on each request, and the harness lists the tools and calls them itself, signed in with its own role ([ADR-024](adr/ADR-024-managed-agent-runtime.md)). Without `allowedTools` it has none.

With `agentcoreInVpc: true`, the container reaches the Gateway through the VPC's internet egress, such as a NAT.

### Tools that act for the signed-in user

A tool that shows or changes the user's own records, such as their bookings or leave balance, must know who the user is, and must not take that from the model: anything in the conversation can steer the model, including a question that claims to be someone else. So for every `strands` and `managed-agent` run, the platform signs a short **caller assertion**: a JWT, signed with a KMS key (alias `<appName>-caller-assertion`, created by the Security stack), naming the caller, the groups of theirs that matter to the use case, the use case and the request. It sends it on every Gateway call of that run as one entry, `x-accelerator-caller=<assertion>`, in the W3C `baggage` header ([ADR-025](adr/ADR-025-caller-identity-for-tools.md)). It lasts only as long as the run.

A target sees the header only if it allows it, so tools that don't need the user never get it. To write a tool that acts for the user, as a Lambda target:

1. **Allow the header on the target:** `baggage` in its `metadataConfiguration.allowedRequestHeaders`. In CDK, `addLambdaTarget` has no setting for it, so override it on the target's `CfnGatewayTarget`, as the ExampleTools stack does for `staff-records`:
   ```typescript
   (target.node.defaultChild as agentcore.CfnGatewayTarget).addPropertyOverride(
     "MetadataConfiguration", { AllowedRequestHeaders: ["baggage"] });
   ```
2. **Give the Lambda the environment and permission to check it:** spread `callerAssertionToolEnv(names)` into its environment, and add `callerAssertionVerifyStatement(this, names)` to its role (both in `lib/caller-assertion.ts`). The statement allows `kms:Verify` only through the key's alias.
3. **Check it in the handler** with `verified_caller(context)` from the shared utils. It reads the assertion from the header, checks its issuer, audience, expiry and, with KMS `Verify`, its signature, and returns the caller's ID, groups, use case and request ID, or `None`. Pass `use_case_ids` to accept only some use cases. Take no user ID among the tool's arguments; when it returns `None`, refuse with an error the model can pass on, and never fall back to an argument:
   ```python
   caller = verified_caller(context)
   if not caller:
       return {"error": "I can't tell who you are, so I can't show your bookings."}
   bookings = bookings_of(caller["callerId"])   # then check any booking the model names belongs to them
   ```

The airline example's `my-bookings` tools ([`airline-tools`](../../src/services/use-cases/airline-tools/src/handler.py)) show the whole pattern: they list the user's bookings, act on a booking only if it's theirs, answering about anyone else's as if it didn't exist, and save seat changes, new bookings, cancellations and travellers against the user, with a tool that deletes it all ([example use cases](../examples/README.md)). The example Gateway's `get_my_staff_number` tool ([`example-gateway-tool`](../../src/services/example-gateway-tool/src/handler.py)) is the smallest, and `runtimes/test_caller_identity.py` in the system tests checks that it gives each user their own number, even when the question claims to be someone else, and refuses an assertion that's missing, changed or expired.

Anyone allowed to call the Gateway can send any header, so a tool must always check the signature, never just read the header. An MCP server behind the Gateway as a target gets the header the same way, if its target allows it. It can check the assertion with the public key from `kms:GetPublicKey` and a JWT library (ES256, issuer `<appName>`, audience `<appName>-tools`) instead of calling `Verify`. Servers named directly in `mcpServers` never get it, and an agent in its own Lambda gets it in its event as `callerAssertion` and must send it on itself. An answer that used any tool other than document search is never cached, so one user's answer is never given to another.

### Trying it with the example Gateway

On a dev or test deployment, the optional ExampleTools stack creates a Gateway with three targets: `office-hours`, with one Lambda tool, `get_office_hours`; `staff-records`, with `get_my_staff_number`, a tool for the signed-in user ([tools that act for the signed-in user](#tools-that-act-for-the-signed-in-user)); and `expenses-rates`, the stack's mock MCP server. The UseCases stack adds its examples' own targets, such as `flight-status`, with the `ExampleGatewayTool` construct. The examples here use `get_office_hours`, which returns deliberately unusual opening hours, so an answer that has them can only have come through the Gateway. Deploy it before Orchestration and set `agentcoreGatewayId` to its `ExampleGatewayId` output ([the example Gateway](../configuration.md#the-example-gateway-dev-and-test)): the platform then uses it exactly as it would a Gateway of your own. The system tests use it (`runtimes/test_gateway.py`). To try it by hand, set the shell variables and `ask_async` from the [example use cases](../examples/README.md#before-you-start), then register an agent told to use the tool:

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

Set these once per terminal, from the repository root in the virtual environment. They give the commands below your deployment's Region and the names of its stacks and resources (`dev` is the environment; use yours):

```bash
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py dev --shell)"
```

**Expect:** `"status": "COMPLETED"` and Monday to Thursday, 07:45 to 16:15. The judge is off because the answer comes from a tool, not from documents. If the agent says it has no such tool, look for `gateway_connected` in the AgentCore Runtime's log group:

```bash
LOG_GROUP=$(aws logs describe-log-groups --region ${REGION} --log-group-name-prefix /aws/bedrock-agentcore/runtimes/ --query "logGroups[0].logGroupName" --output text)
aws logs filter-log-events --region ${REGION} --log-group-name ${LOG_GROUP} --filter-pattern gateway_connected --query "events[-1].message" --output text
```

Its `tools=` list should include a name ending `get_office_hours`. If it doesn't straight after a deploy, ask again in a new conversation a few minutes later. Remove the use case afterwards with `python src/scripts/clean_up_system_test.py ${ENV} --use-case help-desk-hours --delete`.

The UseCases stack's `it-service-desk` example is a `managed-agent` use case given the same tool ([example use cases](../examples/README.md)); `runtimes/test_managed_agent.py` checks a managed agent using it.

---

## Code Interpreter — add when use cases need it

AgentCore's Code Interpreter is a sandboxed Python execution environment built into the Runtime. Agents can write and execute code without you provisioning compute.

**Why it's not included by default:**
- The current use cases (HR assistant, contract review, research via knowledge base) don't require code execution
- Adds attack surface — even sandboxed arbitrary computation carries risk
- Per-execution cost accumulates at scale

**When to add it:** any use case that needs dynamic computation — financial modelling, data analysis, chart generation, ad-hoc SQL construction. It is a built-in tool in the Strands SDK; no infrastructure change is required, only a tool registration change in your Strands agent Lambda.

---

## Browser — add when agents need web access

AgentCore's Browser tool provides a managed headless browser. Agents can navigate pages, extract content, and interact with web interfaces.

**Why it's not included by default:**
- Current use cases are knowledge-base-grounded (private enterprise documents). Mixing web content introduces uncontrolled external data, raising hallucination risk and conflicting with enterprise data governance.
- In regulated environments, uncontrolled web access by an AI agent is a compliance concern.
- Non-trivial latency and cost per page load.

**When to add it:** the research assistant use case, if current-information web access is genuinely needed alongside KB retrieval. Pair with Guardrails to constrain what the agent can do with retrieved web content, and consider a scoped allowlist of approved domains rather than open web access.
