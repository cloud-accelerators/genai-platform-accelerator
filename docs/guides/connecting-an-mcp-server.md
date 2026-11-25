# Connecting an MCP server

An MCP server publishes tools that any MCP client can list and call. The platform's shared Strands container is an MCP client: add a server to `mcpServers`, name it in a use case's `allowedTools`, and that use case's agent can call the server's tools alongside its document search.

This guide is for teams who build an MCP server for the platform, or connect one that another team or a supplier runs. It uses the ExampleTools stack's mock server, the `expenses-rates` server behind the `expenses-assistant` example, as a worked example: [its code](../../src/services/example-mcp-server/src/handler.py) is about 200 lines with no dependencies beyond the Lambda runtime.

For the settings themselves, see [MCP servers](../configuration.md#mcp-servers). For the design, see [ADR-012](../architecture/adr/ADR-012-mcp-support.md).

---

## MCP server or AgentCore Gateway?

The container also takes tools from an AgentCore Gateway (`agentcoreGatewayId`), which can put Lambda functions, REST APIs and MCP servers behind one endpoint ([AgentCore Gateway](../architecture/agentcore.md#agentcore-gateway)).

| You have | Use |
|---|---|
| An MCP server that already exists, run by another team or a supplier | `mcpServers`, as this guide describes, or put it behind your Gateway if you have one |
| A few tools you're building, and only this platform's agents call them | Either. An MCP server keeps them usable by other MCP clients too; a Lambda behind a Gateway is less code |
| Many tools, tools shared with other agents, or tools that need their own credentials held centrally | A Gateway |
| Tools for `managed-agent` use cases | The server behind your Gateway, as an MCP server target ([below](#managed-agents-and-the-gateway)): those use cases can't name servers in `mcpServers` |

---

## What the platform expects of a server

| | What the container does | What your server needs |
|---|---|---|
| **Transport** | Connects over streamable HTTP, MCP's current transport, unless the entry says `"transport": "sse"` | Accept MCP messages as `POST` requests to one endpoint, such as `https://…/mcp`. Answering each with one JSON response is enough: the server needs no sessions and no response streaming, so it can run on a Lambda function URL, API Gateway or a container. Answer `GET` with `405` if you don't offer a server-to-client stream |
| **Protocol** | Sends `initialize`, then `notifications/initialized`, then `tools/list` (following `nextCursor` across pages) and `tools/call` | Answer `initialize` with the protocol version the client asked for (if you support it), `capabilities: { "tools": {} }` and your server's name. Acknowledge notifications with `202` and no body |
| **Authentication** | Sends the entry's `headers` on every request, reading `{ "secret": … }` values from Secrets Manager | Check a key or token in a header. The container can't sign requests with SigV4 or run an OAuth flow to an MCP server; a server that needs either belongs behind a Gateway |
| **Reachability** | Calls the URL from where the AgentCore Runtime runs | Be reachable from there: over the internet with `agentcoreInVpc: false`, or through the VPC's egress (a NAT, or a route to a private endpoint) with `agentcoreInVpc: true` |
| **Availability** | Reads the tools at startup, then every 5 minutes, or every 30 seconds while it has none. A server it can't reach gives its agents no tools until a later try works, and the container starts anyway | Nothing special, but agents notice an outage: their tools disappear until the server is back |

A server written with an MCP SDK in stateless mode, such as the Python SDK's `FastMCP` with `stateless_http=True` and `json_response=True`, meets all of this. The mock writes the few JSON-RPC methods by hand instead, to show there's nothing more to it.

---

## Designing the tools

The model chooses tools from their names, descriptions and input schemas alone, so these matter as much as the code.

- **One job per tool, named as a verb:** `get_daily_allowance`, `convert_currency`. Avoid one tool with a `mode` argument; the model picks the wrong mode more often than the wrong tool.
- **Say what the tool returns and in what units** in its description: "in that city's local currency", "in pence per mile". The model can then combine tools correctly, such as converting an allowance before adding it up.
- **Describe every argument and list the values it accepts**, such as "GBP, EUR or USD", and mark the required ones in `required`.
- **Return structured results.** Put the result as JSON text in `content` (what the model reads), and as `structuredContent` too, for clients that use it.
- **Report a problem the agent can fix as a tool error, not a protocol error.** For an unknown city, return `isError: true` with text that names the cities you know; the model reads it and tries again. Keep JSON-RPC errors for broken requests, such as an unknown tool name.
- **Keep results small.** Everything a tool returns goes into the model's context and counts against the use case's token budget.
- **Never trust the arguments.** They come from the model, which takes them from the user's question. Check each one as you would any user input, and never let an argument choose whose data is returned: the server can't tell which user is asking.

---

## Securing it

- **Keep the key in Secrets Manager**, in the deployment's account and Region, and name it in the entry: `"headers": { "x-api-key": { "secret": "<name>" } }`. The secret holds the whole header value, so for `Authorization` that's `Bearer <token>`. Orchestration lets the container read only the secrets named in `mcpServers`.
- **Compare keys in constant time** on the server (`hmac.compare_digest` in Python), and refuse a missing or wrong key with `401` before doing anything else.
- **Rotating the key:** have the server accept the old and the new key for a few minutes. The container keeps using the key it connected with until it next reconnects ([after rotating a key](../runbooks/agentcore-container-deployment.md#mcp-server-secrets)).
- **Give the server only the access its tools need.** Every agent allowed the server can call every one of its tools, with any arguments: `allowedTools` chooses servers, not individual tools.

---

## Connecting it

1. **Deploy the server** and note its endpoint URL.
2. **Create the key's secret**, if it needs one. With the shell variables from `accelerator_config.py --shell` (README step 3) and the key in `MCP_KEY`:
   ```bash
   aws secretsmanager create-secret --region ${REGION} --name ${APP}-expenses-rates-key --secret-string "${MCP_KEY}"
   ```
3. **Add the server** to `mcpServers` in `env.<env>.json`:
   ```json
   "mcpServers": [
     {
       "name": "expenses-rates",
       "url": "https://abc123.lambda-url.eu-west-1.on.aws/",
       "headers": { "x-api-key": { "secret": "<appName>-expenses-rates-key" } }
     }
   ]
   ```
4. **Deploy the Orchestration stack.** The container restarts with the new setting, and the registry learns the server's name.
5. **Give it to an agent:** add `"mcp:expenses-rates"` to the `allowedTools` of a `strands` use case in the shared container, in the admin console or with `PUT /registry/{useCaseId}`. Each agent gets only the servers its use case names.
6. **Check the agent has the tools.** The container logs `mcp_server_connected server=expenses-rates` with the names of the tools, in the AgentCore Runtime's log group (`/aws/bedrock-agentcore/runtimes/…`), and `agent_tools` with the tools each request's agent got. If it can't connect, it logs `mcp_server_connection_failed server=expenses-rates` with the reason.

Tools you add to the server later reach agents within 5 minutes, with no deploy. Adding or removing a server, or changing its URL or headers, needs step 4 again.

---

## Managed agents and the Gateway

A `managed-agent` use case can't name a server in `mcpServers` (`mcp:<server>`); the registry and the admin console refuse it. It uses an MCP server through the deployment's AgentCore Gateway instead, which works for agents in the shared container too:

1. **Add the server to the Gateway as an MCP server target**, in the console, with the `bedrock-agentcore-control` API, or in CDK with `gateway.addMcpServerTarget(...)`, as the ExampleTools stack does ([example-tools.ts](../../src/infra/lib/stacks/example-tools.ts)). Give it a short target name, such as `expenses-rates`.
2. **Choose how the Gateway signs in to the server:** an API key it holds in an AgentCore Identity credential provider (the example fills one from the server's Secrets Manager secret, and the Gateway sends it as `Authorization: Bearer <key>`); OAuth, including a user's own sign-in; SigV4 with the Gateway's role, for a server on a Lambda function URL, API Gateway or AgentCore Runtime; or none. The server's key stays in the Gateway: neither the platform nor the agent ever sees it.
3. **Name the target in `allowedTools`:** `"gateway:expenses-rates"`. The agent sees the tools as `<target>___<tool>`, such as `expenses-rates___get_mileage_rate`, so instructions that name a tool by its own name still work.

Creating the target makes the Gateway list the server's tools, which checks it can reach the server and talk to it. The Gateway keeps that list: when the server's tools change later, call `SynchronizeGatewayTargets` on the Gateway, or agents won't see the change ([new tools on an MCP server target](../architecture/agentcore.md#new-tools-on-an-mcp-server-target)). The server must support at least one of the MCP protocol versions the Gateway speaks, and be reachable from the Gateway. A public HTTPS endpoint, as the example's is, is the tested case. A server that acts for the signed-in user, such as one that reads their own records, learns who they are only this way: allow the `baggage` header on its target, and check the platform's caller assertion in it ([tools that act for the signed-in user](../architecture/agentcore.md#tools-that-act-for-the-signed-in-user)). A server named directly in `mcpServers` never gets it. A server only reachable inside a VPC can be a target too, through a private endpoint on the target, which the Gateway reaches through VPC Lattice in subnets you choose ([AgentCore documentation](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/vpc-egress-private-endpoints.html)); this platform hasn't tested that.

**Why managed agents can't name `mcpServers` directly.** The servers in `mcpServers` are connected by the shared Strands container; a managed agent runs on the AgentCore Harness instead, which only has the tools the platform passes it on each request. Passing a server directly would send its key with every request, where behind the Gateway the platform never handles it; it would only support fixed headers, where many remote MCP servers need OAuth; and it would be a second way to do what the Gateway already does. It would save setting up a Gateway, so it's planned for when a deployment needs that ([ADR-024](../architecture/adr/ADR-024-managed-agent-runtime.md#mcp-servers-through-the-gateway)).

---

## Trying it with the example server

On a dev or test deployment, the ExampleTools stack runs the mock and outputs a ready-made `mcpServers` entry ([the example MCP server](../configuration.md#the-example-mcp-server-dev-and-test)). With that entry added and Orchestration and UseCases deployed, the UseCases stack registers `expenses-assistant`, which answers from a sample travel and expenses policy and takes the rates from the mock:

```bash
ask_async expenses-assistant "I'm going to Lisbon for 3 days. What daily allowance can I claim in total, in pounds?"
```

(`ask_async` and the shell variables it needs are set up in the [example use cases](../examples/README.md#before-you-start).) The policy says to claim each day and to claim in pounds; only the mock knows Lisbon's allowance, €87 a day, and the expenses rate, €1.25 to the pound, so the answer, £208.80, can only have come from both. The system tests ask it too (`use_cases/test_examples.py`), check the server directly and through the example Gateway (`runtimes/test_mcp_server.py`), and check a managed agent using it through the Gateway (`runtimes/test_managed_agent.py`).

The mock's rates are made up: don't use them for real claims.
