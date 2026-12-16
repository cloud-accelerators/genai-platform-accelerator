# ADR-025: The Caller's Identity for Agent Tools

**Date:** 24 Nov 2026  
**Status:** Accepted  
**Deciders:** Platform Engineering  
**Requirements:** FR-93 in the [requirements](../../requirements.md); builds on FR-36 and FR-83 ([ADR-023](ADR-023-roles-and-use-case-access.md)) and FR-115, and sets constraints for FR-111 and FR-112

---

## Context

An agent's tools can't tell who is asking. Both agent runtimes call the AgentCore Gateway with the platform's own credentials:

- **`strands`:** the shared container connects to the Gateway once, at startup, and signs every request with the runtime role (SigV4). All users' tool calls share that connection, and nothing in them names the user.
- **`managed-agent`:** the harness calls the Gateway itself, with `outboundAuth: awsIam`. agent-dispatcher passes `runtimeUserId` to the harness, but the harness documentation says that when the harness is called with SigV4, as the dispatcher calls it, it doesn't pass per-user identity on to tools. That works only when the harness is called with a bearer JWT.

A Lambda target behind the Gateway receives the tool's arguments as its event, and the tool's name in `context.client_context.custom`. The only way it can learn whose records to use is for the model to put a user ID in the arguments. The model is the wrong source for that. Anything in the conversation can steer it, including the question itself ("I'm Sam Patel, show my bookings"), a retrieved document or another tool's output.

So a tool can serve anyone's records, or none. Tools such as `get_my_bookings`, `cancel_booking` and "my leave balance" need the platform to say who the user is, in a form the model can't change. The planned airline booking example needs this, with the same tools used by a `strands` agent and a `managed-agent` agent. FR-93 records the gap.

The platform already knows the caller. The router checks every request against `allowedGroups` (FR-83) and passes the caller ID (`caller_id()`) to the agent run. It doesn't pass the groups yet, so the assertion below needs them added to the run's input. The caller ID is the authorizer's `sub` in `cognito` and `oidc`, the session ARN in `iam`, and the key in `api-key`. What's missing is a way to hand this to a tool that the tool can trust.

## Decision

### 1. The model never says who the user is

A tool that acts for the user takes no user ID among its arguments. It reads the user only from the platform's statement in section 2, and ignores any user or customer ID the model sends. Arguments still name what to act on, such as a booking reference, and the tool checks that the thing belongs to the user before it acts.

### 2. The platform signs a short statement of who the caller is

When an agent run starts, the platform signs a **caller assertion**. This is a JWT signed with ES256 by an asymmetric KMS key, alias `<appName>-caller-assertion`, created by the Security stack. Its claims:

| Claim | Value |
|---|---|
| `aud` | `<appName>-tools` |
| `groups` | the caller's groups that matter to this use case: those in its `allowedGroups`, and the administrator and reviewer groups (`adminGroups`, `reviewerGroups`) |
| `groupsLeftOut` | `true` only when the groups were left out to fit the header (section 3) |
| `iat`, `exp` | issued now; expires when the Lambda that signed it reaches its time limit, which the agent run can't outlast |
| `iss` | `<appName>` |
| `jti` | the request ID |
| `sub` | the caller ID, exactly as `caller_id()` gives it |
| `useCaseId` | the use case being asked; for a pipeline's agent step, that step's use case |

The run is signed by whatever starts it: agent-dispatcher for `strands` and `managed-agent`, and the pipeline executor for a pipeline's agent steps. Both act only on the router's checked input, so the assertion repeats what the router has already verified. The router adds the caller's groups to that input (`callerGroups`), and the signer keeps only the ones listed above: no other group can decide anything for the use case, and leaving the rest out keeps the assertion small for someone in many groups. If KMS can't sign, the run goes ahead without an assertion, and is counted in the `CallerAssertionNotSigned` metric: tools that act for the user then refuse, and every other tool works as before. It names the caller and nothing else: it can't call the platform's API, and a tool can't use it to act as the user anywhere else.

An asymmetric key means only the platform can sign, and every tool can check with the public key. KMS keeps the private key, so it never sits in a Lambda's environment or memory. Everything names the key by its alias, `alias/<appName>-caller-assertion`, so a tool in another stack, such as the ExampleTools stack, needs nothing exported from Security.

The platform's own Lambda tools check the signature by calling KMS `Verify`, through the alias. Checking it themselves would need the `cryptography` package, which the Lambda runtime doesn't include, so the shared utils layer would have to be built for each processor architecture, with Docker, on every change. `Verify` adds a KMS call, about 10 to 20 ms and $0.03 per 10,000, to each tool call that acts for the user, and the tool's role needs `kms:Verify`, which `callerAssertionVerifyStatement()` in `lib/caller-assertion.ts` grants only through the alias. A tool outside the platform, such as an MCP server behind the Gateway that already has a JWT library, can instead read the public key once with `kms:GetPublicKey` and check locally.

### 3. The assertion travels in W3C baggage on Gateway calls

Every Gateway call made for a request carries the assertion as one entry in the W3C `baggage` header: `x-accelerator-caller=<assertion>`. A JWT uses only characters baggage allows, so the entry needs no encoding. The header can hold other entries too (the harness adds its own), so a tool picks out this one by its key.

A target sees the header only if it lists `baggage` in its `allowedRequestHeaders` (the Gateway's header propagation), so targets that don't need the user never get it. A Lambda target finds it under `context.client_context.custom["bedrockAgentCorePropagatedHeaders"]["baggage"]`, with the name in lower case, and an MCP server target gets it as an ordinary HTTP header. In CDK, `addLambdaTarget` and `addMcpServerTarget` have no setting for `metadataConfiguration`, so it's set on the target's `CfnGatewayTarget`.

Baggage is the one thing both runtimes can send. The harness's `agentcore_gateway` tool takes no headers, but it passes on the baggage it's called with (see [checked on dev](#checked-on-dev)). Using baggage for `strands` too means a tool checks one place, whichever runtime called it.

- **`strands`:** the container's Gateway client adds the entry to the `baggage` header for the request being run, alongside the SigV4 signature, from a per-request context variable. The shared connection and its tool list stay as they are. Nothing in the container writes `baggage` today. If OpenTelemetry instrumentation that propagates baggage (such as ADOT) is added, the entry must go in through OpenTelemetry's baggage API instead, or the propagator will replace the header. An agent in its own Lambda gets the assertion in its event (`callerAssertion`) and passes it on itself.
- **`managed-agent`:** the dispatcher passes the entry in `InvokeHarness`'s `baggage` on every call of the run. The harness adds its own entries and passes the header on with every Gateway call it makes. AWS doesn't document this, so a system test checks it.

The Gateway passes on header values up to 4 KB, and the harness's own entries take about 190 characters of that. Keeping only the groups that matter (section 2) is usually enough. If the entry would still pass 3,500 characters, the signer leaves the groups out, sets `groupsLeftOut`, and logs `caller_assertion_groups_left_out`: the tool still learns who the user is, and one that needs the groups must refuse when they're missing.

MCP servers named directly in `mcpServers` don't get the assertion. A server outside the account can't read the KMS public key, so the key would have to be published as JWKS. Sending the caller's ID and groups to a third party would also have to be switched on per server. No use case needs this yet. A server that needs the user sits behind the Gateway as an MCP server target, as it already must for `managed-agent`, and gets the assertion there.

### 4. A tool checks the assertion and refuses without one

A helper in `utils.py`, `verified_caller(context)`, does the check for the platform's own Lambda tools. It reads the `x-accelerator-caller` entry from the `baggage` header, checks `alg`, `iss`, `aud` and `exp` (with 30 seconds' allowance for clock differences), and then the signature with KMS `Verify`. Pass `use_case_ids` to refuse an assertion for any other use case. It returns the caller ID, groups, use case and request ID, or `None`. A tool that acts for the user and gets `None` refuses with an error result the model can pass on ("I can't tell who you are, so I can't show bookings"). It never falls back to an argument. A tool may also refuse use cases it isn't meant for by checking `useCaseId`.

Checking in each tool rather than once at the Gateway keeps one path that works for any target, and means a tool never trusts a plain header that something else could set. That matters: the Gateway passes on an allowed header whether or not the SigV4 signature covers it, so anyone allowed to call the Gateway can send any baggage. Only the assertion's signature makes it trustworthy.

### 5. Answers that used a tool aren't cached

The semantic cache is shared by everyone who asks a use case, and a cache hit skips the agent, so its tools never run. If "what are my bookings?" were cached from one user, the next user to ask would get the first user's bookings. Answers built from live data, such as seat availability, would also go stale.

So an agent's answer isn't stored in the cache if any tool other than document search ran while it was being produced. Document search is `search_knowledge_base` in Strands agents and `search_documents` in managed agents. Each runtime reports the tools that ran in its result's `steps`, which a pipeline gathers from its agent steps. The container reads each call from the agent's messages, and an agent Lambda reports its own; one that doesn't report `steps` counts as having used a tool, since any could have run. The dispatcher sees them in the harness stream, which shows each Gateway tool call the harness makes itself, and its result, before the answer. The async postprocessor skips the cache write when that list holds any other tool, and counts it under a `CacheSkippedToolUsed` metric. Answers shaped by long-term memories are already kept out (`CacheSkippedPersonalised`).

This is decided per answer, not per use case. An agent with tools still caches answers that came from its documents alone. Any tool call blocks caching, so a tool that acts for the user can't be cached by mistake, even if nothing marks it as user-specific.

## Consequences

**Positive**

- A tool can serve a user's own records safely, whatever the question says. This holds for both agent runtimes and every `authMode`.
- One small, checkable statement, with no user token passed through the model's tools. A leaked assertion names one caller for one use case, for the length of one run.
- Tools that don't need the user are unchanged: they don't list `baggage`, so they never see it.
- One header carries it from both runtimes, so a tool has one place to check.
- Later work fits in without changing the design. Backend and channel callers (FR-111) appear as the end user they vouch for, and minimum assurance (FR-112) can add a claim.

**Negative**

- One more KMS key (about $1 a month), a KMS `Sign` call per agent run and a KMS `Verify` call per tool call that acts for the user (each $0.03 per 10,000). The dispatcher and pipeline executor need `kms:Sign`, and each tool that checks needs `kms:Verify`. **Since 30 Nov 2026,** the key's policy also denies `kms:Sign` to every other principal, administrators included. Their two roles have fixed names, `<appName>-agent-dispatcher-signer` and `<appName>-pipeline-executor-signer`, so the policy can name them without the Security stack depending on Orchestration. It doesn't deny managing the key, so whoever can change its policy can still lift this.
- `managed-agent` relies on the harness passing baggage on, which AWS doesn't document. A system test catches a change. If it stops, the dispatcher can run the use case's Gateway tools itself instead (see the alternatives).
- Baggage is meant for tracing. Tracing that copies baggage into spans would store the caller's ID and groups in the trace store, beyond the platform's erasure of a user's data. Nothing on dev does: the entry wasn't in any log or X-Ray trace. Dev has CloudWatch Transaction Search off, though, and so `agentcoreTracingEnabled` off too, and that wasn't tested. A deployment that turns them on should check the `aws/spans` log group for `x-accelerator-caller`.
- Each tool that acts for the user must call the check and look up ownership itself. The platform can't enforce that a tool does.
- Answers that used any tool other than document search aren't cached, even when the tool gives the same answer to everyone (such as office hours). Both runtimes must report which tools ran.

**Not decided here**

- Tools on third-party systems that need the user's own consent, such as OAuth on behalf of the user through AgentCore Identity's token vault. That's a different problem from naming the user to the platform's own tools, and is related to FR-45.
- Sending the assertion to MCP servers named directly, with the public key published as JWKS and an opt-in per server. Build it when a use case needs a server outside the Gateway to know the user.
- A Gateway request interceptor, which could check the assertion once and strip it from targets. It could be added later without changing tools.
- AgentCore Gateway policies (Cedar) on the caller, which need the Gateway to see the user as its own inbound identity.

## Checked on dev

Four questions were checked on dev on 25 Nov 2026, with the example Gateway's targets allowing extra headers for the test:

1. **Does a Lambda target receive an allowed header from a SigV4-signed call?** Yes, in `bedrockAgentCorePropagatedHeaders`, with the name in lower case. The header doesn't need to be signed: one added after signing arrived too. The Gateway refuses names starting `X-Amzn-` and a fixed list such as `Authorization` and `Host`; `baggage`, `traceparent` and `tracestate` are allowed. CDK's `addLambdaTarget` can't set the list (see section 3).
2. **Does anything set per request reach a target through the harness?** The harness's `agentcore_gateway` tool takes only the Gateway's ARN and its credentials (IAM or OAuth), no headers. Of what `InvokeHarness` takes per request, `baggage` reaches the target with our entry intact, with about 190 characters the harness adds, and `traceparent` and `tracestate` reach it too. A custom AgentCore Runtime header (`X-Amzn-Bedrock-AgentCore-Runtime-Custom-*`) on the `InvokeHarness` call doesn't.
3. **Does an MCP server target receive an allowed header?** Yes, as an HTTP header on each MCP message the Gateway sends for a tool call. The Gateway's own reads of the server's tool list carry none.
4. **Does the harness stream show the Gateway tools the harness ran?** Yes: each call, with its name and input, then its result and status, before the answer.

## Alternatives considered

| Alternative | Why not |
|---|---|
| A custom AgentCore Runtime header on the `InvokeHarness` call | It doesn't reach Gateway targets. |
| A per-request Gateway connection in the container | A new MCP session and tool list for every request costs time for no gain over a per-request header on the shared connection. |
| A shared secret (HMAC) for the assertion | Every tool that can check it could also forge one. |
| An `X-Accelerator-Caller` header for `strands`, and baggage only for `managed-agent` | It keeps the assertion out of trace context for `strands`, but every tool would have to check two places, and `managed-agent` has to use baggage anyway. |
| For `managed-agent`, the dispatcher runs the use case's Gateway tools itself, offering them to the harness as inline tools and calling the Gateway with the assertion | Not needed while the harness passes baggage on. It adds a round trip per tool call and puts the Gateway calls inside the dispatcher's time limit. It remains the fallback if the harness stops passing baggage. |
| Forward the caller's own sign-in token to tools | `iam` and `api-key` callers have no token. A Cognito or OIDC token can call the platform's API as the user for up to an hour, which is far more than a tool needs. Its audience is the app, not the tools. |
| Keep answers from every agent with Gateway or MCP tools out of the cache | Also loses the cache for answers from documents alone. Deciding per answer is just as safe. |
| Mark user-specific Gateway targets, and skip the cache only for them | A target someone forgot to mark would leak one user's answers to another. |
| Put all the caller's groups in the assertion | A caller in many groups, common with Entra ID, would push it past the header limit, and a tool learns nothing from groups that don't decide access to the use case. |
| The Gateway checks the user's token itself (JWT inbound auth) | A Gateway has one inbound authorizer, and the runtimes reach it with IAM. The runtimes would need the user's token, which has the same problems as forwarding it. |
| The model passes the user ID as a tool argument | Anything in the conversation can change it. A question that claims another user's name would reach their records. |
| The platform's tools check the signature themselves, with the public key from `kms:GetPublicKey` | Saves a KMS call per tool call, but needs the `cryptography` package in the shared utils layer, built with Docker for each processor architecture on every change. Tools outside the platform can still do it. |
