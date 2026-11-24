# ADR-025: The Caller's Identity for Agent Tools

**Date:** 24-11-2026  
**Status:** Proposed  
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
| `iss` | `<appName>` |
| `aud` | `<appName>-tools` |
| `sub` | the caller ID, exactly as `caller_id()` gives it |
| `groups` | the caller's groups, as `caller_groups()` gives them |
| `useCaseId` | the use case being asked |
| `jti` | the request ID |
| `iat`, `exp` | issued now; expires when the agent run's time limit ends |

The run is signed by whatever starts it: agent-dispatcher for `strands` and `managed-agent`, and the pipeline executor for a pipeline's agent steps. Both act only on the router's checked input, so the assertion repeats what the router has already verified. It names the caller and nothing else: it can't call the platform's API, and a tool can't use it to act as the user anywhere else.

An asymmetric key means only the platform can sign, and every tool can check with the public key. Tools read the public key once per cold start with `kms:GetPublicKey`. KMS keeps the private key, so it never sits in a Lambda's environment or memory.

### 3. The assertion travels as a header on Gateway calls

Every Gateway call made for a request carries the assertion in an `X-Accelerator-Caller` header. A target sees it only if it lists the header in its `allowedRequestHeaders` (the Gateway's header propagation). Targets that don't need the user therefore never get it. A Lambda target reads it from `context.client_context.custom["bedrockAgentCorePropagatedHeaders"]`.

- **`strands`:** the container's Gateway client adds the header for the request being run, alongside the SigV4 signature, from a per-request context variable. The shared connection and its tool list stay as they are. An agent in its own Lambda gets the assertion in its event (`callerAssertion`) and passes it on itself.
- **`managed-agent`:** a spike on dev first checks whether the harness's `agentcore_gateway` tool can carry a header set per request. If it can, the dispatcher sets the header on every call. If it can't, the dispatcher runs the use case's Gateway tools itself, as it already runs `search_documents`. It lists the allowed targets' tools for the harness as inline tools, calls the Gateway (`tools/call`) with the header when the harness asks for one, and sends the result back. The harness then no longer calls the Gateway, so both runtimes reach tools the same way.

MCP servers named directly in `mcpServers` don't get the header. A server outside the account can't read the KMS public key, so the key would have to be published as JWKS. Sending the caller's ID and groups to a third party would also have to be switched on per server. No use case needs this yet. A server that needs the user sits behind the Gateway as an MCP server target, as it already must for `managed-agent`, and gets the header there, if the check below confirms that MCP server targets receive propagated headers.

### 4. A tool checks the assertion and refuses without one

A helper in `utils.py`, `verified_caller(context)`, does the check for the platform's own Lambda tools. It reads the header and checks the signature, `iss`, `aud` and `exp`. It returns the caller ID, groups, use case and request ID, or `None`. A tool that acts for the user and gets `None` refuses with an error result the model can pass on ("I can't tell who you are, so I can't show bookings"). It never falls back to an argument. A tool may also refuse use cases it isn't meant for by checking `useCaseId`.

Checking in each tool rather than once at the Gateway keeps one path that works for any target, and means a tool never trusts a plain header that something else could set.

### 5. Answers that used a tool aren't cached

The semantic cache is shared by everyone who asks a use case, and a cache hit skips the agent, so its tools never run. If "what are my bookings?" were cached from one user, the next user to ask would get the first user's bookings. Answers built from live data, such as seat availability, would also go stale.

So an agent's answer isn't stored in the cache if any tool other than `search_documents` ran while it was being produced. Each runtime reports the names of the tools that ran with its result. The container sees each call through Strands, and the dispatcher sees them in the harness stream. The async postprocessor skips the cache write when that list holds any other tool, and counts it under a `CacheSkippedToolUsed` metric. Answers shaped by long-term memories are already kept out (`CacheSkippedPersonalised`).

This is decided per answer, not per use case. An agent with tools still caches answers that came from its documents alone. Any tool call blocks caching, so a tool that acts for the user can't be cached by mistake, even if nothing marks it as user-specific.

## Consequences

**Positive**

- A tool can serve a user's own records safely, whatever the question says. This holds for both agent runtimes and every `authMode`.
- One small, checkable statement, with no user token passed through the model's tools. A leaked assertion names one caller for one use case, for the length of one run.
- Tools that don't need the user are unchanged: they don't list the header, so they never see it.
- Later work fits in without changing the design. Backend and channel callers (FR-111) appear as the end user they vouch for, and minimum assurance (FR-112) can add a claim.

**Negative**

- One more KMS key (about $1 a month) and a KMS `Sign` call per agent run. The dispatcher and pipeline executor need `kms:Sign`, and each tool that checks needs `kms:GetPublicKey`.
- If the harness can't carry the header, the dispatcher takes over running Gateway tools for `managed-agent`. That adds a round trip per tool call, as `search_documents` already has, and moves the Gateway call into the dispatcher's time limit.
- Each tool that acts for the user must call the check and look up ownership itself. The platform can't enforce that a tool does.
- Answers that used any tool other than document search aren't cached, even when the tool gives the same answer to everyone (such as office hours). Both runtimes must report which tools ran.

**Not decided here**

- Tools on third-party systems that need the user's own consent, such as OAuth on behalf of the user through AgentCore Identity's token vault. That's a different problem from naming the user to the platform's own tools, and is related to FR-45.
- Sending the assertion to MCP servers named directly, with the public key published as JWKS and an opt-in per server. Build it when a use case needs a server outside the Gateway to know the user.
- A Gateway request interceptor, which could check the assertion once and strip it from targets. It could be added later without changing tools.
- AgentCore Gateway policies (Cedar) on the caller, which need the Gateway to see the user as its own inbound identity.

## To check on dev before building

1. With a SigV4-signed MCP call, does a Lambda target receive an allowlisted custom header in `bedrockAgentCorePropagatedHeaders`? Must the header be signed? What header names does the Gateway accept? Can CDK set `allowedRequestHeaders` on `addLambdaTarget`?
2. Can the harness's `agentcore_gateway` tool carry a header set per request, or does anything else set per request reach the Gateway, such as `runtimeUserId` or W3C baggage? The answer decides the `managed-agent` route in section 3.
3. Does an MCP server target behind the Gateway also receive an allowlisted header?
4. Does the harness stream show the Gateway tools the harness ran itself, so the dispatcher can report them (section 5)?

## Alternatives considered

| Alternative | Why not |
|---|---|
| The model passes the user ID as a tool argument | Anything in the conversation can change it. A question that claims another user's name would reach their records. |
| Forward the caller's own sign-in token to tools | `iam` and `api-key` callers have no token. A Cognito or OIDC token can call the platform's API as the user for up to an hour, which is far more than a tool needs. Its audience is the app, not the tools. |
| The Gateway checks the user's token itself (JWT inbound auth) | A Gateway has one inbound authorizer, and the runtimes reach it with IAM. The runtimes would need the user's token, which has the same problems as forwarding it. |
| A shared secret (HMAC) for the assertion | Every tool that can check it could also forge one. |
| Keep answers from every agent with Gateway or MCP tools out of the cache | Also loses the cache for answers from documents alone. Deciding per answer is just as safe. |
| Mark user-specific Gateway targets, and skip the cache only for them | A target someone forgot to mark would leak one user's answers to another. |
| A per-request Gateway connection in the container | A new MCP session and tool list for every request costs time for no gain over a per-request header on the shared connection. |
