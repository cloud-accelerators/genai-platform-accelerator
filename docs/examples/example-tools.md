# The example tools

The optional ExampleTools stack gives a dev or test deployment tools to try agents with, without building your own: an AgentCore Gateway and a mock MCP server. The platform uses them exactly as it would yours, through `agentcoreGatewayId` and `mcpServers`, so what works with them works with your own tools. They return made-up data. Don't deploy the stack to production.

| Tool | What uses it |
|---|---|
| [The example Gateway](#the-example-gateway) | `it-service-desk` (the desk's opening hours), the airline assistants (their tools are added to it), and the system tests' Gateway, caller identity and managed agent checks |
| [The example MCP server](#the-example-mcp-server) | `expenses-assistant` (allowances and exchange rates), and the system tests' MCP checks |

---

## Deploying them

On route A in [Getting started](../../README.md#-getting-started), this is already done. On route B, or to add the tools to a deployment that doesn't have them, follow these steps.

The stack needs Foundation, and the other stacks need its outputs in your config, so on a first deploy it goes in between. From the repository root, in the virtual environment (`dev` is the environment; use yours):

```bash
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py dev --shell)"
(cd src/infra && npx cdk deploy ${STACK}Foundation-${ENV} ${STACK}ExampleTools-${ENV} --context env=${ENV})
aws cloudformation describe-stacks --stack-name ${STACK}ExampleTools-${ENV} \
  --query "Stacks[0].Outputs[?OutputKey=='ExampleGatewayId'].OutputValue" --output text
aws cloudformation describe-stacks --stack-name ${STACK}ExampleTools-${ENV} \
  --query "Stacks[0].Outputs[?OutputKey=='ExampleMcpServerConfig'].OutputValue" --output text
```

In `env.dev.json`:

- set `agentcoreGatewayId` to the Gateway ID the first command prints
- add the entry the second prints to `mcpServers`: `"mcpServers": [ <the entry> ]`

Then deploy the other stacks. If they're already deployed, deploy Orchestration again, so the agents get the tools, and UseCases, if you have it or are about to add it, so it registers the examples that need them ([setting up the examples](README.md#set-them-up)). Neither value changes unless the ExampleTools stack is deleted and deployed again.

Point `agentcoreGatewayId` only at this Gateway on a deployment with the UseCases stack, never at one other deployments share: the UseCases stack adds its examples' tools to whichever Gateway it names.

---

## The example Gateway

The stack creates an AgentCore Gateway with IAM inbound authorization and three targets:

| Target | Tools | What it shows |
|---|---|---|
| `office-hours` | `get_office_hours`, a Lambda tool | A Gateway tool. It returns deliberately unusual opening hours, so an answer that has them can only have come through the Gateway |
| `staff-records` | `get_my_staff_number` | A tool that acts for the signed-in user. It checks the platform's caller assertion and gives each user their own made-up staff number ([tools that act for the signed-in user](../architecture/agentcore.md#tools-that-act-for-the-signed-in-user)) |
| `expenses-rates` | The mock MCP server's tools | An MCP server as a Gateway target ([below](#the-example-mcp-server)) |

Agents get it the same way as any Gateway, through `agentcoreGatewayId`, so a dev deployment runs exactly as production does with its own Gateway. The UseCases stack also adds its examples' tools to it, such as the airline's `flight-status` and `my-bookings` ([below](#adding-example-tools-to-the-gateway)).

`get_my_staff_number` ([`example-gateway-tool`](../../src/services/example-gateway-tool/src/handler.py)) is the smallest tool that acts for the signed-in user. `runtimes/test_caller_identity.py` in the system tests checks it gives each user their own number, even when the question claims to be someone else, and that it refuses an assertion that's missing, changed or expired. The airline's `my-bookings` tools ([`airline-tools`](../../src/services/use-cases/airline-tools/src/handler.py)) are a fuller one: they list the user's bookings, act on a booking only if it's theirs, answering about anyone else's as if it didn't exist, save changes against the user, and delete it all on request ([the airline example](airline-assistant.md)).

### Trying the example Gateway by hand

Do steps 1 to 3 of [from the command line](README.md#from-the-command-line) on the example use cases page, then register an agent told to use the office hours tool, and ask it:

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
ask help-desk-hours "When is the HR helpdesk open?"
```

**Expect:** `"status": "COMPLETED"` and Monday to Thursday, 07:45 to 16:15. The judge is off because the answer comes from a tool, not from documents.

If the agent says it has no such tool, look for `gateway_connected` in the AgentCore Runtime's log group:

```bash
LOG_GROUP=$(aws logs describe-log-groups --region ${REGION} --log-group-name-prefix /aws/bedrock-agentcore/runtimes/ --query "logGroups[0].logGroupName" --output text)
aws logs filter-log-events --region ${REGION} --log-group-name ${LOG_GROUP} --filter-pattern gateway_connected --query "events[-1].message" --output text
```

Its `tools=` list should include a name ending `get_office_hours`. If it doesn't straight after a deploy, ask again in a new conversation a few minutes later. Remove the use case afterwards with `python src/scripts/clean_up_system_test.py ${ENV} --use-case help-desk-hours --delete`.

The system tests ask the same tool through a `strands` agent (`runtimes/test_gateway.py`) and a `managed-agent` (`runtimes/test_managed_agent.py`), as `it-service-desk` does.

### Adding example tools to the Gateway

The `ExampleGatewayTool` construct adds a tool Lambda as a target of the example Gateway from any stack, so an example keeps its tools with its use case. It creates the Lambda, named `<appName>-example-tool-<targetName>`, which the example Gateway's role may invoke by that name, and the target, with each tool's name, description and arguments. Set `forSignedInUser: true` for tools that act for the user: the target then allows the `baggage` header, and the Lambda gets what `verified_caller()` needs to check the caller assertion. The UseCases stack adds the airline example's `flight-status` target this way:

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

---

## The example MCP server

The stack also runs a mock MCP server: a Lambda behind a public function URL that speaks streamable HTTP, with three travel and expenses tools from fixed tables, `get_daily_allowance`, `convert_currency` and `get_mileage_rate`. Callers send an API key, which the stack generates in the Secrets Manager secret `<appName>-example-mcp-server-api-key`. It stands in for an MCP server that another team or a supplier runs, so agents reach it exactly as they'd reach yours. Its rates are made up: don't use them for real claims. A public URL with only a key is fine for a mock, not for a production server ([securing it](../guides/connecting-an-mcp-server.md#securing-it)).

Its `ExampleMcpServerConfig` output is a ready-made `mcpServers` entry, named `expenses-rates`, with the key as a secret header ([deploying them](#deploying-them)). The UseCases stack registers `expenses-assistant` only when that entry is there.

The example Gateway also has the mock as its MCP server target `expenses-rates`, with the key held by the Gateway (an AgentCore Identity credential provider filled from the same secret). That's how a `managed-agent` use case gets its tools, as `gateway:expenses-rates`, since managed agents can't name servers in `mcpServers` ([managed agents and the Gateway](../guides/connecting-an-mcp-server.md#managed-agents-and-the-gateway)). It needs only `agentcoreGatewayId`, not the `mcpServers` entry.

### Trying the example MCP server

Ask `expenses-assistant`, in the chat app or [from the command line](README.md#from-the-command-line):

```bash
ask expenses-assistant "I'm going to Lisbon for 3 days. What daily allowance can I claim in total, in pounds?"
```

The policy says to claim each day and to claim in pounds; only the mock knows Lisbon's allowance, €87 a day, and the expenses rate, €1.25 to the pound, so the answer, £208.80, can only have come from both. If it says it can't get the rates, check the Strands container logged `mcp_server_connected server=expenses-rates` ([connecting an MCP server](../guides/connecting-an-mcp-server.md#connecting-it)).

The system tests ask it too (`use_cases/test_examples.py`), check the server directly and through the example Gateway (`runtimes/test_mcp_server.py`), and check a managed agent using it through the Gateway (`runtimes/test_managed_agent.py`).
