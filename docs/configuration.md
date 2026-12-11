# Configuration reference

The Accelerator's configuration is split across two layers. Infrastructure configuration — networking, model IDs, thresholds, and feature flags — lives in `src/infra/config/env.<env>.json` and is read at CDK deploy time. Use-case configuration — runtime selection, knowledge index, system prompt, and per-use-case overrides — is registered at runtime via `POST /registry` and never requires a redeploy. This document covers the infrastructure layer only. For use-case registration fields see [Building use cases](guides/building-use-cases.md) and the [API reference](api-reference.md).

All fields live in `src/infra/config/env.<env>.json`, named after the environment, such as `env.dev.json` (copy it from `env.example.json`). TypeScript types are in [infra/lib/config.ts](../src/infra/lib/config.ts). Write true/false settings without quotes, such as `"enablePiiScrubbing": true`: the stacks refuse `"true"` or `"false"` written as text, which would otherwise count as on.

Every option has been deployed to an AWS account and checked by the [system tests](guides/testing.md#system-tests), except those with an [open issue labelled untested-path](../../../issues?q=is%3Aissue+is%3Aopen+label%3Auntested-path). Try one of those in your own dev account before relying on it; reports and help with them are especially welcome.

**Scope legend:**
- **Global** — deploy-time only, all use cases share the value
- **Global → per-use-case** — global default that each use case can override in its registry record ([use case registry](api-reference.md#use-case-registry))
- **Global switch → per-use-case off** — on only when it's on for the deployment and for the use case. Turning it off for the deployment, in `env.<env>.json` or in AppConfig, turns it off for every use case at once; a use case can turn it off for itself, but not back on
- **Global only (infra)** — cannot be per-use-case (infrastructure or auth wiring)

---

## Changing settings without a deploy (AppConfig)

A few settings are also copied into AWS AppConfig, in the `circuit-breakers` configuration profile of the AppConfig application named after your `appName`. The platform reads them from there on every request, so changing them in AppConfig takes effect within about 15 seconds, with no deploy:

| Setting in `env.<env>.json` | Name in AppConfig |
|---|---|
| `allowedModelIds` | The same, left out when it isn't set. It can only narrow the deployed list: see below. Taking `prompt-router:<name>`, or either of its models, off it switches that router off |
| `bedrockModelId` | `activeModel` |
| `enableSemanticCache`, `enableLlmJudge`, `enableHitlEscalation`, `enablePreValidation` | The same |
| `fallbackModelId` | `fallbackModel` |
| `globalDailyTokenBudget`, `perUserDailyTokenBudget` | The same |
| `judgeFallbackModelId` | `judgeFallbackModel` |
| `judgeModelId` | `judgeModel` |

**`allowedModelIds` in AppConfig can only narrow.** IAM grants only the models in the deployed list, and IAM changes only when you deploy. So removing a model in AppConfig takes effect at once, but a model added there alone is ignored, with an `allowed_models_not_deployed` warning in the logs: otherwise the registry would accept it and every call to it would fail. To add a model, change `allowedModelIds` in `env.<env>.json` and deploy. Widening the list then goes through the same review as any other config change, and the IAM permission is created at the same time. The same ceiling applies to the model flags: with a deployed list, `activeModel`, `fallbackModel`, `judgeModel` or `judgeFallbackModel` naming a model outside it keeps its deploy-time value, and a `modelOverrides` entry to one is dropped, with a warning. So AppConfig can switch between deployed models at once, which is why it's worth keeping a tested spare on the list ([when a model is retiring](runbooks/bedrock-model-access.md#when-a-model-is-retiring)).

**A deploy can put the `circuit-breakers` profile back to `env.<env>.json`.** When a deploy changes any of these settings, it writes all of them to AppConfig, so every change made in the profile since is lost. The settings can change because you changed `env.<env>.json`, or because a new version of the platform changes what goes in the profile. Turning human review back on, or a raised budget dropping to its old value, can then come from a deploy that changed something else. A deploy that changes none of them leaves the profile as it is. So:

- for a change that should last, make it in `env.<env>.json` as well as in AppConfig;
- for a temporary change, such as turning human review off in an emergency, check AppConfig after any deploy until you've changed it back.

### Incident switches

Three switches have no setting in `env.<env>.json`. They live in a second profile, `incident-switches`, in the same AppConfig application and environment. The stack deploys it once, with every switch off, and never again, so a switch you set there stays set through every deploy until you change it back:

| Name in AppConfig | Deployed as | What it does |
|---|---|---|
| `allowUncheckedBudgets` | Left out, so off | `true` answers questions whose token budgets can't be checked, which are otherwise refused with a `503`. Add it yourself when you need it: the stack never changes what it deployed here. Any value other than `true` is off. A budget known to be used up still refuses ([runbook](runbooks/cost-budget-exhaustion.md#budgets-cant-be-checked)) |
| `enableAI` | `true` | The kill switch. `false` stops every request reaching a model: the router answers every question with `503` ("AI service is temporarily unavailable"), and the nightly evaluation skips its run. The circuit breaker counts the `CircuitBreakerOpen` metric while it's off |
| `modelOverrides` | `{}` | A map from a model ID to the one to call in its place, for every request, whichever use case or setting names it, such as `{"eu.anthropic.claude-sonnet-4-6": "eu.anthropic.claude-haiku-4-5-20251001-v1:0"}`. For an incident, when a model must stop being called at once ([Circuit Breaker and Failover](runbooks/circuit-breaker-failover.md#moving-traffic-off-a-model-by-hand)). With `allowedModelIds` set, an entry whose replacement isn't on the deployed list is dropped, with a warning |

Only these three are read from `incident-switches`; any other setting there is ignored, with an `incident_switches_ignored_keys` warning in the circuit breaker's logs. Because no deploy turns them off, turn them off yourself when the incident is over: `enableAI` back to `true`, and remove the `modelOverrides` entry and `allowUncheckedBudgets`.

The runbooks that change these settings, such as [Cost Budget Exhaustion](runbooks/cost-budget-exhaustion.md) and [HITL Queue Management](runbooks/hitl-queue-management.md#disabling-hitl-temporarily), show how.

---

## Alerting

Email addresses for CloudWatch alarm notifications and HITL review requests — both are required for the platform to function correctly in production.

| Field | Type | Required | Scope | Description |
|---|---|---|---|---|
| `alarmEmailAddress` | string | Yes | Global | Email address subscribed to CloudWatch alarm notifications when the Observability stack deploys. Confirm the subscription email afterwards |
| `hitlNotificationEmail` | string | Yes | Global | Email subscribed to HITL review requests (the `<appName>-hitl-expert` topic) when the Orchestration stack deploys. Confirm the subscription email afterwards. Review outcomes for requesters are subscribed separately; see Getting Started step 5 in the README |

---

## Auth mode

Which mechanism the API Gateway uses to authenticate callers — Cognito for new deployments, OIDC for existing enterprise IdPs, IAM for AWS-to-AWS calls, or API keys for partner integrations.

**A deployment has one `authMode`.** Every route on the API uses the same sign-in method, and the `oidc` authorizer trusts one issuer, so one deployment can't take browser users through Cognito and AWS workloads through IAM signing at the same time. The internal ALB of `private-alb-waf` is the only exception (below). If you need two kinds of caller:

- **Use `oidc` for both**, if your identity provider can issue tokens to services as well as people (client credentials, supported by Entra ID, Okta, Auth0 and Keycloak). Each service is then its own caller, and can be given groups like a person.
- **Have one backend call for the others**: for example a web server that signs requests with its IAM role. Every user of that backend then counts as one caller (see [Who counts as one caller](security.md#who-counts-as-one-caller)).
- **Run two deployments**, each with its own `appName` and `authMode`. They share nothing: not the use cases, documents, budgets or review queue.

| Field | Type | Default | Scope | Description |
|---|---|---|---|---|
| `authMode` | enum | `cognito` | Global only (infra) | API Gateway authorizer |
| `cognitoUserPoolId` | string | — | Global only (infra) | Import an existing Cognito User Pool instead of creating one |
| `oidcAudience` | string | — | Global only (infra) | Expected `aud` claim. Required when `authMode=oidc` |
| `oidcIssuerUrl` | string | — | Global only (infra) | OIDC issuer URL, exactly as the provider states it: the `issuer` in its discovery document, `{oidcIssuerUrl}/.well-known/openid-configuration`, which the authorizer reads to find the signing keys. A trailing slash may be left off. Must be `https`. For Entra ID, use the tenant-specific `https://login.microsoftonline.com/{tenant-id}/v2.0`; the `common` and `organizations` endpoints publish a placeholder issuer that no token carries, so every token would be refused. Required when `authMode=oidc` |
| `oidcJwksCacheTtlSeconds` | number | `300` | Global only (infra) | Seconds to cache JWKS keys and the API GW authorizer result. Also applies to the WebSocket `$connect` authorizer in `cognito` and `oidc` modes |

| `authMode` value | Mechanism | WebSocket `$connect` | When to use |
|---|---|---|---|
| `api-key` | API Gateway usage plans + API keys | No WebSocket API: an API key identifies no individual user, so clients poll | Partner integrations, simple M2M without AWS credentials |
| `cognito` | Cognito JWT — `CognitoUserPoolsAuthorizer` | The same Cognito ID token, in the `token` query parameter | New deployments with no existing IdP |
| `iam` | SigV4-signed requests | SigV4-signed connection request | AWS-native M2M — other Lambdas, ECS, CI pipelines |
| `oidc` | Lambda Authorizer validating any OIDC JWT via JWKS | The same token, in the `token` query parameter | Existing IdP: Okta, Entra ID, Auth0, Ping, Keycloak. **Requires Docker at deploy time.** |

**Browser UIs in `cognito` mode** sign users in on the Cognito hosted sign-in page, at the Security stack's `CognitoHostedUiDomain`. Each UI has its own app client on the user pool, holding the addresses Cognito may send a signed-in user back to. The platform doesn't list them: whoever builds a UI creates its app client, in their own stack or the console, and the REST API and WebSocket `$connect` accept an ID token from any app client of the pool. Adding a UI needs no platform setting or redeploy. The example frontends' app client is in the optional ExampleFrontends stack ([Example frontends](guides/example-frontends.md)). The platform's own app client, the `UserPoolClientId` output, is for programs that sign in with a password (SRP), such as the system tests, and has no sign-in page.

### What each mode supports

The Lambdas use the caller's identity for per-user token budgets, conversation sessions, session deletion and WebSocket connection ownership, and the caller's groups for [roles and access](#roles-and-access), so what a mode can identify decides what works:

| | `api-key` | `cognito` | `iam` | `oidc` |
|---|---|---|---|---|
| Browser UIs on the Cognito hosted sign-in page | No | Yes | No | No |
| Each caller identified (own budget, own sessions) | No: everyone holding the key is one caller | Yes, per user | Yes, per IAM user or role session: callers on one role with different session names are different callers | Yes, per user |
| WebSocket push (with `regional-waf`) | No: clients poll `GET /query/{requestId}` | Yes | Yes | Yes |
| Where the caller's groups come from | `principalGroups` in the config, one set for everyone holding the key | Cognito user pool groups | `principalGroups` in the config | The token claim named by `oidcGroupsClaim` |

**With `networkMode: "private-alb-waf"`**, browser users sign in with Cognito at the internal ALB, whatever `authMode` is, and the ALB calls the Lambdas directly. They aren't yet identified individually: every user who comes through the ALB counts as one caller, sharing sessions and budgets. `authMode` still applies to callers that reach the private API Gateway through its VPC endpoint.

### Choosing a mode

| Scenario | `authMode` | Why |
|---|---|---|
| An outside partner's system with no AWS credentials | `api-key` | The simplest to hand over, but everyone using a key is one caller, with one budget and shared sessions |
| Another AWS workload calling the API: a Lambda, an ECS service or a CI pipeline | `iam` | Requests are signed with the workload's IAM role, so there's no secret to store or rotate. Any principal allowed to invoke the API counts as signed in, including roles with broad permissions such as AdministratorAccess, so also set `userGroups` and list the allowed roles in `principalGroups` |
| Staff or customers signing in to a web app, with no identity provider to reuse | `cognito` | The stacks create the user pool, and the example frontends work with it |
| Staff who already sign in with Entra ID, Okta, Auth0, Ping or Keycloak, including SAML providers through their OIDC endpoint | `oidc` | Users keep one sign-in, and the IdP stays where accounts are managed |

**SAML enterprises:** SAML is not used directly for API authentication — use `authMode=oidc` instead. Every major SAML IdP (Okta, Entra ID, Ping, Keycloak) also exposes an OIDC endpoint; the OIDC authorizer validates those tokens without any SAML assertions reaching the Accelerator.

Which caller each mode identifies, and the details that matter, such as session names in `iam` mode, are in [Who counts as one caller](security.md#who-counts-as-one-caller). See [ADR-009](architecture/adr/ADR-009-pluggable-auth.md) for full rationale.

### Roles and access

Who may change use cases and decide reviews, who may ask each use case, and optionally who may use the platform at all ([ADR-023](architecture/adr/ADR-023-roles-and-use-case-access.md)). The checks are always on; there's no setting to turn them off.

Access works at two levels. The platform has three roles, given by the groups below:

| Role | Who | Allowed to |
|---|---|---|
| Administrator | Members of `adminGroups` | Register, change and deregister use cases, and see every use case with its full settings. Everything a reviewer can do |
| Reviewer | Members of `reviewerGroups` | List, read and decide human reviews, but never a review of their own question; administrators can't either |
| User | Any caller, person, service or backend, that asks use cases: every signed-in caller, or only members of `userGroups` when it's set | Ask the use cases open to them, list those use cases (without their prompts, models or index names), fetch their own async answers, and list, reopen and erase their own conversations |

Each use case then says who may ask it, in its `allowedGroups`: `["*"]` for every user, or the groups whose members may ask it, such as `["hr-staff"]`. It's set when the use case is registered, and required, so a use case is open only when an administrator says so ([use case fields](api-reference.md#use-case-registry)). A user outside those groups doesn't see the use case listed, gets `404` fetching it and `403` asking it, before any work is done on the question, so not even a cached answer reaches them. A pipeline also needs the caller to be allowed on every step.

Roles don't stack, except that an administrator can do everything a reviewer can. In particular, **an administrator isn't let into every use case**: to ask one limited to `hr-staff`, they add themselves to `hr-staff`, which leaves a record, or change its `allowedGroups`. Groups for use cases are made like the role groups: in Cognito by hand ([managing users](runbooks/managing-users.md#groups-for-use-case-access)), or in your identity provider.

| Field | Type | Default | Scope | Description |
|---|---|---|---|---|
| `adminGroups` | string[] | `["admins"]` | Global only (infra) | Groups whose members are administrators. The Security stack creates them as Cognito groups when it creates the user pool. At least one |
| `oidcGroupsClaim` | string | `groups` | Global only (infra) | With `authMode: "oidc"`, the token claim holding the caller's groups: `groups` for Okta and Entra ID security groups (Entra ID sends group object IDs, not names), `roles` for Entra ID app roles, which are recommended because a user in more than 200 groups gets no `groups` claim at all |
| `principalGroups` | map of caller to string[] | `{}` | Global only (infra) | With `iam` or `api-key`, the groups each caller is in. Keys are an IAM role ARN (`arn:aws:iam::111122223333:role/ci-deployer`), which matches every session of the role; an IAM user ARN; or `api-key:<key ID>` (the `ApiKeyId` stack output, so add it after the first deploy). Write a role ARN **without its path**: requests carry the role's name but not its path, so `role/service-role/ci-deployer` would never match, and the deploy refuses it |
| `reviewerGroups` | string[] | `["reviewers"]` | Global only (infra) | Groups whose members are reviewers. Created as Cognito groups like `adminGroups`. At least one |
| `userGroups` | string[] | `[]` (every signed-in caller) | Global only (infra) | When set, only callers in one of these groups, or in an administrator or reviewer group, may use any route; everyone else gets `403`. Recommended with `iam`. Setting it without adding your users to a group locks out everyone but administrators and reviewers |

No group name may be `*`, which is kept for use cases open to every signed-in caller.

**Groups must come from something users can't change.** Cognito groups can only be changed by an administrator. With `oidc`, check that your identity provider fills the groups claim from groups or app roles that administrators assign, not from a profile field users can edit.

**With `oidc`, limit who can sign in to the app in your identity provider**, for example Entra ID's "Assignment required" setting. Every signed-in caller is a user and can ask every use case open to `["*"]`, so anyone your identity provider lets in can use them; if you can't change that setting, set `userGroups`.

**Group changes take effect on the user's next token**, within an hour with Cognito: sign out and in again to pick one up at once. `principalGroups` changes take effect when the Orchestration stack is deployed.

[Managing users](runbooks/managing-users.md#roles-administrators-and-reviewers) shows how to add someone to a group.

---

## Capacity

How the account's Lambda concurrency is shared between questions and document ingestion. The other limits, such as API throttling, can't be configured yet ([requirements](requirements.md)).

| Field | Type | Default | Scope | Description |
|---|---|---|---|---|
| `ingestionMaxConcurrency` | number | `5` | Global only (infra) | The most documents ingested at once, 2–1,000. The rest wait in the queue, so a burst of uploads takes less of the Lambda concurrency that questions need, but large uploads take longer. The default is a judgement, not measured |
| `routerReservedConcurrency` | number | — (none reserved) | Global only (infra) | Lambda concurrency kept for the runtime router, 1–10,000. **It's also the most the router can use:** beyond it, questions fail with a `500` and need to be sent again |

**`ingestionMaxConcurrency` doesn't reserve anything for questions.** It only limits the ingestion Lambda's main queue. An account with a low quota can still run out of concurrency, so raise the quota first ([From users to load](design-envelope.md#from-users-to-load)).

**Before setting `routerReservedConcurrency`:**

- **Check your quota.** AWS needs [100 left unreserved](https://docs.aws.amazon.com/lambda/latest/dg/configuration-concurrency.html) in the account and Region, after every function's reservation. If there isn't enough, the deploy fails, so an account with a quota of about 100 or less can't use it.
- **Allow for your busiest time.** A sync question uses the router until it's answered, so the router needs about as much concurrency as questions being answered at once.
- **It only covers the router.** The runtimes, retrieval, the judge and everything else share what's left, so reserving more for the router leaves less for them.

---

## Conversation memory

Whether the platform keeps each conversation's history in DynamoDB, so follow-up questions make sense, and how many turns to keep per conversation. Each conversation is its own session, owned by the user who started it, and users can list and reopen theirs ([Conversations](api-reference.md#conversations)). With it on, each turn is also saved to AgentCore Memory, except an answer waiting for human review, which distils each user's preferences for the router to give their later sessions with the same use case ([AgentCore Memory](architecture/agentcore.md#memory)); there's no separate setting for that.

| Field | Type | Default | Scope | Description |
|---|---|---|---|---|
| `enableConversationMemory` | boolean | `true` | Global → per-use-case | Maintain multi-turn session history in DynamoDB |
| `maxConversationTurns` | number | `20` | Global → per-use-case | Maximum turns retained per session before oldest are pruned, 1–50 ([how to change it](#changing-answer-settings), [maximums](#maximums)) |

---

## Cost controls

Daily token budgets at global, per-user, and per-use-case level. A day is a UTC day: each counter starts again at midnight UTC, which isn't midnight local time in every Region or season. There's no spend alarm yet: `costAlertThresholdUsd` is reserved for a planned dollar-threshold alarm.

| Field | Type | Default | Scope | Description |
|---|---|---|---|---|
| `costAlertThresholdUsd` | number | `50` | Global | Threshold in USD for the estimated daily spend alarm. **Not used yet:** nothing reads it until the alarm is built |
| `globalDailyTokenBudget` | number | `5000000` | Global | Maximum tokens across all users and use cases per calendar day. Deployed in the circuit-breaker flags, so it can be raised in AppConfig without a deploy ([runbook](runbooks/cost-budget-exhaustion.md#immediate-relief--emergency-budget-increase)); a deploy can undo that ([changing settings without a deploy](#changing-settings-without-a-deploy-appconfig)) |
| `perUserDailyTokenBudget` | number | `100000` | Global | Maximum tokens per individual user per calendar day. Can be raised in AppConfig without a deploy, like `globalDailyTokenBudget` |
| *(use case field)* `dailyTokenBudget` | number | — | Per-use-case | Maximum tokens for this use case across all users per calendar day |

**Who counts as a user.** The per-user budget follows the caller's identity, which depends on `authMode` ([What each mode supports](#what-each-mode-supports)): with `cognito` or `oidc` each person who signs in has their own budget, with `iam` each IAM role or user, and with `api-key` everyone holding a key shares one. So when an application's backend calls the API for many people with one key or role, they all share one per-user budget: raise `perUserDailyTokenBudget` to suit it, and rely on the per-use-case and global budgets. Budgets for each customer organisation, and per-person budgets behind one backend, aren't built yet ([requirements](requirements.md)).

**What a refusal covers.** Each budget refuses only its own scope with a `429`: a user who reaches theirs is refused until midnight UTC while everyone else carries on; a use case's budget refuses that use case for everyone; the global budget refuses every request. A request is checked before any model call and counted after it, so the request that crosses a budget still completes, and requests running at the same time can each take it a little further over. Nothing warns before a budget runs out yet. So budgets limit spending, but aren't a hard cap.

**What counts.** The tokens the answering model and the judge report, including those from failed agent and pipeline runs, and from an agent's first try before its fallback model. Every token counts the same, whichever model used it. An agent Lambda's failed run only counts if the Lambda returns its token counts. A run that crashes or times out before it reports its tokens isn't counted. Embeddings, guardrail checks, the nightly evaluation and AgentCore Memory's own model use aren't counted.

**If a budget can't be checked,** because DynamoDB returns an error, the question is refused with a `503`, not a `429`. Operators can allow these questions during an incident with `allowUncheckedBudgets` ([incident switches](#incident-switches)). If tokens can't be recorded after an answer, the answer is still returned, but the counters are too low. The `<appName>-budget-table-errors` alarm covers both.

<a id="changing-answer-settings"></a>**Changing `ragTopK`, `maxTokens` and `maxConversationTurns`.** A use case's own value overrides the deployment's.

- **For the deployment:** change the value in `env.<env>.json`. For `ragTopK` or `maxTokens`, deploy Knowledge, Orchestration and Observability. For `maxConversationTurns`, deploy Orchestration. They can't be changed in AppConfig.
- **For one use case:** use the admin console or `PUT /registry/{useCaseId}` ([API reference](api-reference.md#use-case-registry)). There's no deploy, and the change applies from the next question. To go back to the deployment's value, use **Reset** in the console, or send `null`.
- **For a use case defined in CDK:** `SimpleRagUseCase` takes `ragTopK`. **If it's left out, the construct saves 5**, so the use case doesn't follow the deployment's value. None of the constructs takes `maxTokens` or `maxConversationTurns`. If a later deploy changes a use case's record, it writes the whole record again, so **it replaces changes made in the console or API**, including any settings the construct doesn't take.

| Setting | Name in the console | Section |
|---|---|---|
| `maxConversationTurns` | Turns kept | Cache and memory, when conversation memory is on |
| `maxTokens` | Max answer length (tokens) | Model |
| `ragTopK` | Passages per search | Knowledge Base |

A pipeline's steps use their own `ragTopK` and `maxTokens`, but the pipeline's `maxConversationTurns`. An agent in its own Lambda uses `ragTopK` and `maxTokens` only if its code does ([which runtimes use each setting](api-reference.md#use-case-registry)).

<a id="maximums"></a>**Maximums.** `ragTopK` can be at most 50, `maxTokens` 8,192 for each model call, and `maxConversationTurns` 50, so one question can't use far more tokens than expected. They're fixed limits, not settings, and apply to the deployment and to each use case. They don't limit an agent's total tokens, as it can call the model several times.

- **Deployment:** synth stops if a value is above its maximum.
- **Use cases:** the registry refuses a new value above its maximum, and synth stops if a `SimpleRagUseCase` has a `ragTopK` above 50.
- **Use cases already above a maximum** keep working, and can be changed without lowering that value. Administrators see which settings are too high in `GET /registry` (`overMaximum`) and the admin console.

**Sizing.** What a question costs depends mostly on how much text it sends the model: the retrieved chunks (`ragTopK` × `chunkSize`), the conversation history and the answer. With the defaults, answering a simple-rag question over real documents takes roughly 3,000–5,000 tokens. The judge reads its own instructions, the passages, the question and the answer, so with it on, allow for 2 to 2.5 times that: roughly 6,000–12,500 tokens. This is a rough guide: in one test question with short passages, the answer used 872 tokens and the judge 1,208, about 2.4 times the answer alone. The default 100,000 per user is then about 8–16 questions a day with the judge on, or 20–30 with it off; each pipeline step and each agent tool call adds about as much again, and a cached answer costs nothing. Set `globalDailyTokenBudget` to the questions you expect across everyone in a day times that cost, with headroom, then adjust from real usage in the audit records (`inputTokens` and `outputTokens` for the answer, `judgeInputTokens` and `judgeOutputTokens` for the judge) and the budget counters ([Monitoring usage](guides/building-use-cases.md#monitoring-usage)).

---

## Evaluation

Nightly quality evaluation schedule, whether it runs, and the scores that alarm. Each use case's golden dataset goes at `eval/{useCaseId}/golden-dataset.jsonl` in the knowledge bucket; there's no setting for it ([maintaining the golden dataset](runbooks/ragas-evaluation.md#maintaining-the-golden-dataset)). `goldenDatasetS3Key`, which named one dataset for the whole deployment, was removed, and synth stops with an error while it's still set.

| Field | Type | Default | Scope | Description |
|---|---|---|---|---|
| `enableInvocationLogging` | boolean | `false` | Global | Log every Bedrock request and response body to CloudWatch (`/aws/bedrock/model-invocations`, 90-day retention). **Account-level singleton** — there is only one Bedrock logging configuration per account per region. Deploying this will overwrite any existing configuration set by another stack or team, and vice versa. Applies to all Bedrock calls in the region, not just Accelerator calls. Adds ~$0.75/GB CloudWatch Logs ingestion cost. |
| `enablePiiScrubbing` | boolean | `false` | Global | Run Comprehend `DetectPiiEntities` on every `query` and `answer` before writing to the audit log (`METRICS_TABLE`). Replaces detected entities with `[REDACTED:<TYPE>]` tokens. Recommended for GDPR/HIPAA deployments where audit logs must not contain identifiable personal data. Long text is checked in overlapping parts. If any part can't be checked, that question or answer is stored as `[SCRUB_FAILED]`, never as it was written, and `PiiScrubFailed` is counted ([metrics](guides/alarms-and-metrics.md#dimensions)). Adds ~100–300 ms per audit write, and more for text over 24,000 characters. Comprehend checks the text as English, so it can miss personal data in other languages. Enabling this also grants `comprehend:DetectPiiEntities` to the runtime-router and async-postprocessor Lambdas, and creates the Comprehend VPC endpoint (~$15/month) if pre-validation hasn't.. |
| `evaluationMode` | `"ragas"` \| `"disabled"` | `"ragas"` | Global | Whether the nightly evaluation runs: `"ragas"` scores each `simple-rag` use case that has a golden dataset with RAGAS-style metrics, and `"disabled"` turns it off. Synth refuses any other value, including `"bedrock"` and `"both"`, which were removed |
| `evaluationSchedule` | string | `cron(0 2 * * ? *)` | Global | CloudWatch Events schedule for the nightly evaluation, which then evaluates every active simple-rag use case with a golden dataset |
| `evaluationThresholds` | object | `faithfulness` 0.75, `answerRelevancy` 0.45, `contextPrecision` 0.65, `contextRecall` 0.65 | Global | Scores (0–1) below which the RAGAS evaluation alarms and emails, the same for every use case. Set only the metrics you want to change; the others keep their defaults. Answer relevancy's default is low because Titan Text Embeddings v2 scores questions that mean the same thing around 0.5–0.7. Synth refuses an unknown metric or a value outside 0–1. See [RAGAS Evaluation Alerts](runbooks/ragas-evaluation.md#alert-thresholds) |

`"ragas"` asks each use case its golden questions, then scores what it retrieves and answers with the judge model. The scores go to CloudWatch, where the alarms watch them ([what the scores measure](runbooks/ragas-evaluation.md#what-the-scores-measure)). Besides `evaluationThresholds`, a score that falls by 0.1 or more since the use case's last run of the same dataset alarms, and so does a run that leaves 20% or more of its questions unanswered; those limits are fixed ([alert thresholds](runbooks/ragas-evaluation.md#alert-thresholds)). With `"disabled"`, no evaluation runs, and the score alarms stay OK because they have no data.

Scoring the same passages and answers with Amazon Bedrock RAG evaluation is planned but isn't built yet (see the [requirements](requirements.md)).

---

## Guardrails

Topic restrictions, competitor blocking, and PII handling applied to every Bedrock inference call via a managed Bedrock Guardrail resource provisioned by CDK. The guardrail doesn't check answers against their sources ([ADR-026](architecture/adr/ADR-026-no-guardrail-grounding-check.md)): the LLM judge does, when it's on in its default `grounded` mode.

| Field | Type | Default | Scope | Description |
|---|---|---|---|---|
| `guardrail.competitorNames` | string[] | `[]` | Global | Competitor names the model will not promote |
| `guardrail.deniedTopics` | string[] | `[]` | Global | Topics the model will refuse to discuss |
| `guardrail.piiTypesToAnonymize` | string[] | see `env.example.json` | Global | PII types anonymised in the user's messages before they reach the model (e.g. `EMAIL`, `NAME`), in every runtime ([what's masked](#what-the-guardrail-masks)). `ADDRESS` isn't in the default list because it also matches place names: "What is the hotel cap in London?" reaches the model as "…in {ADDRESS}?". Add it only for use cases where users would type real postal addresses |
| `guardrail.piiTypesToBlock` | string[] | see `env.example.json` | Global | Bedrock Guardrails PII types that block the request entirely (e.g. `US_SOCIAL_SECURITY_NUMBER`, `CREDIT_DEBIT_CARD_NUMBER`) |
| *(use case field)* `guardrailId` | string | — | Per-use-case | Override the global Bedrock guardrail for this use case, in every runtime. Any guardrail in the deployment's account and Region; its `DRAFT` version is used |

**Every runtime uses the guardrail's working draft (`DRAFT`)**, the deployment's and a use case's own, never a published version. A change to a guardrail applies to every question at once, and there's no earlier version to go back to: test changes on a copy, through a use case's `guardrailId`, before changing one in use. Published guardrail versions are planned (see the [requirements](requirements.md)).

### What the guardrail masks

The guardrail masks the types in `piiTypesToAnonymize` only in what the user typed, the question and their earlier messages, before the model sees them. Retrieved documents, tool results and the model's earlier answers aren't checked as user input, so personal details in them reach the model as they are. Answers are checked, but not masked: they're drawn from your own documents, and masking names or places there corrupts them.

| Runtime | How the user's messages are masked |
|---|---|
| `managed-agent` | Masked with the guardrail before they're sent to the AgentCore Harness. Its answer is checked once the Harness has finished ([ADR-024](architecture/adr/ADR-024-managed-agent-runtime.md)) |
| `pipeline` | Each step masks as its own runtime does |
| `simple-rag` | Sent to the model as guarded content, which the guardrail checks and masks |
| `strands`, in an agent Lambda | Decided by the agent's code. `history_messages()` and `user_content()` in the shared utils mark them for the guardrail, as the example research assistant does |
| `strands`, in the shared container | The same |

**Stored copies aren't masked.** The conversation, the audit record (unless `enablePiiScrubbing` is on), human reviews, async results and Step Functions history keep the question as the user typed it ([where each is kept, and for how long](runbooks/managing-users.md#what-an-erasure-request-deletes)). Masking text once and storing only the masked text is planned (see the [requirements](requirements.md)).

**Names in questions.** With `NAME` anonymised, as in the default list, a user's "My name is Sam" reaches the model as "My name is {NAME}", in every runtime and in the earlier turns of a conversation too. Every runtime's instructions say what these masks are, so the model doesn't mistake one for an unfilled template: asked "What's my name?", it says it was hidden for privacy. They also tell it never to write a mask itself, and to use any detail it can see, such as a name a tool returns. The original text is still kept in the conversation and the audit record. A use case that needs to use people's names, such as one that greets users, can have its own guardrail without `NAME` anonymised, through its `guardrailId`; removing `NAME` from this list sends names to the model for every use case.

---

## Infrastructure

Region, tags and the VPC the Lambdas run in. The VPC fields must match your Landing Zone, and are needed only with `serviceNetwork: "vpc"`; the default, `"public"`, needs no VPC ([Service network](#service-network)). The stacks take the VPC from these fields and never look it up, so synth needs no AWS access, and only the subnets you list are used. Synth refuses VPC fields that are missing or don't match each other.

To find the values for your VPC (replace `vpc-0123456789abcdef0` with its ID):

```bash
export AWS_PAGER=""
aws ec2 describe-vpcs --vpc-ids vpc-0123456789abcdef0 --query 'Vpcs[0].CidrBlock' --output text
aws ec2 describe-route-tables --filters Name=vpc-id,Values=vpc-0123456789abcdef0 --query 'RouteTables[].{routeTable:RouteTableId,subnets:Associations[].SubnetId,egress:Routes[?NatGatewayId||InstanceId||TransitGatewayId].DestinationCidrBlock}'
aws ec2 describe-subnets --filters Name=vpc-id,Values=vpc-0123456789abcdef0 --query 'Subnets[].[SubnetId,AvailabilityZone]' --output text
```

A private subnet's route table is the one with an `egress` route listed, through a NAT or a transit gateway; a subnet with no association of its own uses the VPC's main route table.

**Transit gateways.** The subnets only need a route out to the internet, so egress through a transit gateway to a central NAT or firewall works as well as a NAT in the VPC. A firewall must allow the AWS services the platform calls. Two Landing Zone patterns aren't supported yet:

- **Shared interface endpoints.** The Foundation stack creates its own interface endpoints with private DNS on: `bedrock-runtime` and `textract` always, and others for the features in use, such as `execute-api` with a private network mode. If the VPC already resolves those services' names through private hosted zones shared from a central endpoints VPC, the Foundation deploy fails with a conflicting DNS domain error.
- **Private API callers outside the VPC.** With `networkMode` `private` or `private-alb-waf`, the execute-api endpoint and the ALB accept HTTPS only from `vpcCidrBlock`. Clients in other VPCs or on-premises, coming in over the transit gateway, are refused.

| Field | Type | Required | Description |
|---|---|---|---|
| `appName` | string | No (default `genai-accelerator`) | The name of this deployment. Every resource name starts with it (`<appName>-metrics`, `<appName>-runtime-router`, `<appName>-knowledge-<account>-<region>`; `<appName>_…` where AWS allows no hyphens, such as AgentCore), it is the default `Project` tag (a `Project` in `tags` wins), and it names the AWS AppConfig application that holds the circuit-breaker flags. 2–20 characters: lowercase letters, numbers and hyphens, starting with a letter and not ending in a hyphen; the limit keeps bucket and load balancer names within AWS limits. Two deployments in the same account and Region need different values. **Choose it before the first deploy:** changing it later makes CloudFormation replace every named resource, and the kept tables and buckets stay behind under the old name with their data. To change it, run `teardown_environment.py` with the old value, then deploy with the new one. It also starts the default Cognito domain prefix (`<appName>-<account>`), which must not contain `aws`, `amazon` or `cognito`. |
| `availabilityZones` | string[] | With `serviceNetwork: "vpc"` | The Availability Zone of each subnet, in the same order (e.g. `["eu-west-1a","eu-west-1b"]`) |
| `deploymentType` | enum | No (default `prod`) | Which rules the deployment gets: `dev` or `prod`. Any other value fails before anything is deployed. **Only `dev` relaxes the rules**: with `prod`, or when it's left out, the WAF rule groups are required ([`enableWafThreatRules`](#network-mode)), and the system tests need `--allow-prod`. The environment name (`--context env=`) never decides this, so an environment called `live` gets the production rules. A test environment that mirrors production sets `prod`. |
| `logRetentionDays` | number | No (default `90`) | How many days CloudWatch keeps the logs of every log group the deployment makes, including those API Gateway and AgentCore create for it. Use a period CloudWatch offers, such as `30`, `90`, `180` or `365`: any other value fails before anything is deployed, with a list of the periods, and logs can't be kept forever. **Shortening it permanently deletes logs older than the new period**, including access logs. If you need them for longer, set a longer period or export them before you deploy. The exception is the Lambda CDK adds to set these periods: the first time it runs, it gives its own log group, which Lambda creates, a period of 1 day. Step Functions history, X-Ray traces and audit records have their own periods ([what's kept, and for how long](runbooks/managing-users.md#what-an-erasure-request-deletes)) |
| `privateSubnetIds` | string[] | With `serviceNetwork: "vpc"` | At least two private subnets, in different Availability Zones, each with a route to the internet through a NAT or a transit gateway ([Transit gateways](#infrastructure)). The Lambdas, the AgentCore Runtime, the interface VPC endpoints and the ALB go in these subnets only |
| `privateSubnetRouteTableIds` | string[] | With `serviceNetwork: "vpc"` | The route table of each subnet, in the same order. The S3 and DynamoDB gateway endpoints are added to them |
| `region` | string | No (default: your AWS setup's Region) | The AWS Region to deploy into. Left out, it's the Region from your AWS setup: `AWS_REGION`, then `AWS_DEFAULT_REGION`, then your profile's `region` (`aws configure`). Set it to pin the config to one Region, whatever your setup says. The scripts and system tests use the same Region; `aws` commands in these docs without `--region` use your AWS setup's, so add `--region` to them if you set a different one here. Check the Bedrock models you'll use are available there |
| `retainLogsOnDelete` | boolean | No (default `false`) | Keep CloudWatch log groups when their stack is deleted. With `false`, every log group the stacks create (Lambda, Step Functions, API access, Bedrock invocation logs) is deleted with its stack, so a failed first deploy or a destroy and redeploy doesn't fail on a log group that already exists. Set `true` in production to keep logs after a stack is deleted; a retried first deploy then needs any leftover log groups deleted first. Log groups that AgentCore creates itself aren't managed by the stacks and are always kept. |
| `tags` | object | Yes | Resource tags applied to all stacks. Recommended keys: `Project`, `Owner`, `CostCentre`, `ManagedBy`, `DataClassification`, `Backup`, `CriticalityLevel`, `Team`. `Project` names the deployment for cost reports and defaults to `appName`, so set it here only to use a different value; add `Application` too only if your tagging policy needs the workload's ID from an application inventory as well, and remove keys your organisation doesn't use. `Environment` is always added from the environment you deploy (`--context env=`), overriding any value here. Other keys have no defaults. See the Tags section below for `Backup` setup requirements. |
| `vpcCidrBlock` | string | With `serviceNetwork: "vpc"` | The VPC's IPv4 CIDR block (e.g. `10.0.0.0/16`). The VPC endpoints, and the ALB in `private-alb-waf`, accept HTTPS from it |
| `vpcId` | string | With `serviceNetwork: "vpc"` | VPC ID from your Landing Zone |

### One account per environment

Deploy each environment (dev, test, prod) to its own AWS account, as a Landing Zone sets up. The environment you deploy (`--context env=dev`) picks the config file and goes into the stack names (`<Stack>Foundation-dev`, where `<Stack>` is the `appName` in PascalCase: `GenaiAcceleratorFoundation-dev` by default), but not into resource names: `<appName>-metrics` and `<appName>-knowledge-<account>-<region>` are the same for every environment. Separate accounts keep each environment's data, IAM, quotas and costs apart, and keep a dev change from touching prod.

The environment's name doesn't choose its rules. Set `deploymentType` ([above](#infrastructure)) in each config file:

| Environment | `deploymentType` |
|---|---|
| Dev | `"dev"` |
| Production, whatever it's called (`prod`, `live`) | `"prod"` |
| Test that mirrors production | `"prod"`, so it's tested under production's rules. Its system tests need `--allow-prod` |

If two environments must share an account and Region, give each its own `appName` (for example `genai-dev` and `genai-prod`); otherwise the second deploy fails on the first resource name the first one already has. The teardown script works the same way: it removes every deployment with the config's `appName` from the account and Region.

### Activating cost allocation tags

Tags are applied at deploy time but don't appear in Cost Explorer until activated in AWS Billing.

1. Deploy the stack first — a tag must exist on at least one resource before AWS will offer it for activation
2. Open **AWS Billing → Cost allocation tags → User-defined** in the target account
3. Select and activate: `Project`, `CostCentre`, `CriticalityLevel`, `DataClassification`, `Environment`, `Owner`, `Team`
4. Allow up to 24 hours for tags to appear in Cost Explorer

> `ManagedBy` is informational; there is no cost-analysis value in activating it. Activation is forward-only — historical spend before activation is not retroactively attributed.

### Enabling backup protection (`Backup` tag)

The `Backup=enabled` tag is a **convention, not a trigger**. CDK applies the tag to every resource in every stack, but nothing backs those resources up until you create an AWS Backup Plan that targets it.

To wire up backup protection after deploying:

1. Open **AWS Backup → Backup plans → Create backup plan**
2. Choose **Build a new plan**, name it (e.g. `<appName>-daily`)
3. Add a rule: daily schedule, 35-day retention (adjust to your RPO/RTO requirements)
4. Under **Resource assignment**, choose **Tag-based** and add: key `Backup`, value `enabled`
5. Save — AWS Backup will discover and protect all matching DynamoDB tables, S3 buckets, and other supported resources automatically

AWS Backup does not protect Lambda functions (stateless) or DynamoDB Streams (replayed from the table). The DynamoDB tables (`<appName>-conversations`, `<appName>-semantic-cache`, `<appName>-use-case-registry`, etc.) and the knowledge S3 bucket are the resources worth protecting.

---

## Judge grounding source

By default the LLM-as-Judge verifies the answer against the same chunks returned by the retrieval pipeline. This is a circular dependency: if retrieval was poor, both the answer and the verification use bad context.

Setting `judgeGroundingSource: "bedrock-kb"` breaks this by having the judge independently retrieve from a separate authoritative Knowledge Base. It costs one Knowledge Base `Retrieve` call per judged answer, on top of the judge's model call.

**Not to be confused with the grounding mode (`judgeGroundingMode`).** `judgeGroundingSource` is deployment-wide and decides *which* documents the judge checks an answer against. The grounding mode is set per use case ([grounding modes](guides/building-use-cases.md#grounding-modes)) and decides *whether* every claim must come from documents at all: `grounded` (the default) requires it, and also that the answer addresses the question; `coherence` only checks the answer is relevant and consistent. When Knowledge Base grounding supplies the chunks, the judge uses `grounded` whatever the use case's grounding mode, since retrieving documents only to ignore them would make no sense. When it falls back to the retrieved chunks (see below), the use case's own grounding mode applies.

| Mode | How it works | Circular dependency | Best for |
|---|---|---|---|
| `bedrock-kb` | Judge independently calls BKB `Retrieve` | No | High-stakes use cases (legal, compliance) where independent fact-checking matters |
| `retrieved-chunks` (default) | Judge uses the chunks already fetched during generation | Yes | Most deployments; sufficient when retrieval quality is high |

**Required fields when `judgeGroundingSource = "bedrock-kb"`:**

```json
{
  "judgeGroundingSource": "bedrock-kb",
  "judgeKnowledgeBaseId": "kb-XXXXXXXXXX"
}
```

`judgeKnowledgeBaseId` can be a separate authoritative Knowledge Base, or the deployment's own (`bedrockKnowledgeBaseId`, or the `KnowledgeBaseId` output when the Foundation stack created it).

**How the judge chooses its grounding.** The deployment's own Knowledge Base holds every use case's documents ([ADR-019](architecture/adr/ADR-019-bedrock-knowledge-bases-backend.md)), so the judge must only check an answer against the use case's own. It does that with the same `indexName` filter retrieval uses, which only works for use cases on the Knowledge Base. Where it can't get grounding scoped to the use case, it falls back to the chunks retrieval found for the answer, as if `judgeGroundingSource` were `retrieved-chunks`, rather than checking against other use cases' documents or against nothing:

| Situation | The judge checks the answer against |
|---|---|
| A `pipeline` use case, with `judgeKnowledgeBaseId` a separate Knowledge Base | That Knowledge Base, unfiltered, searched with the user's question: not what the steps retrieved |
| A `pipeline` use case, with `judgeKnowledgeBaseId` the deployment's own | Usually the chunks every step retrieved, combined: the search is filtered to the pipeline's own `knowledgeIndexName`, which holds no documents unless some were uploaded for the pipeline itself |
| `judgeGroundingSource` is `retrieved-chunks` (default) | The chunks retrieval found for the answer |
| `judgeKnowledgeBaseId` is a separate Knowledge Base | That Knowledge Base, unfiltered: it holds no use case's documents |
| `judgeKnowledgeBaseId` is the deployment's own, and the filtered search finds nothing (documents not synced yet) | The chunks retrieval found |
| `judgeKnowledgeBaseId` is the deployment's own, and the use case is on `bedrock-kb` | The Knowledge Base, filtered to the use case's `knowledgeIndexName` |
| `judgeKnowledgeBaseId` is the deployment's own, and the use case is on `s3vectors` or `opensearch` | The chunks retrieval found: the use case's documents in the Knowledge Base have no metadata, so they can't be picked out |
| The Knowledge Base search fails | The chunks retrieval found |

Each fallback is logged by `<appName>-llm-judge` (`judge_kb_grounding_skipped` with the reason, or `judge_bkb_grounding_failed`) and counted in the `JudgeBKBGroundingSkipped` or `JudgeBKBGroundingFailed` metric; grounding that did come from the Knowledge Base is counted in `JudgeBKBGrounding`. Without the fallbacks, a use case not on the Knowledge Base would have every answer scored 1 and sent to human review.

Independent grounding helps most with a separate Knowledge Base holding only authoritative content. Pointed at the deployment's own, it gives the use cases on it a second, independent search of their own documents.

| Field | Type | Default | Scope | Description |
|---|---|---|---|---|
| `judgeGroundingSource` | `retrieved-chunks` \| `bedrock-kb` | `retrieved-chunks` | Global | Where the judge retrieves grounding context |
| `judgeKnowledgeBaseId` | string | — | Global | KB ID for judge grounding. Required when `judgeGroundingSource = "bedrock-kb"`. |

---

## Managed-agent runtime

Use cases registered with `runtime: "managed-agent"` run their agent on one AgentCore Harness shared by the whole deployment ([ADR-024](architecture/adr/ADR-024-managed-agent-runtime.md)). Each request sets the use case's model and instructions, and agent-dispatcher applies its guardrail to every user message before the agent runs and to the answer before it's returned, so registering one creates no AWS resources. Its agent searches the use case's documents, and can use the tools of the AgentCore Gateway targets its `allowedTools` names (on the `agentcoreGatewayId` Gateway), which the harness calls with its own role. MCP servers aren't supported for it yet, so `allowedTools` can't name `mcp:` entries.

| Field | Type | Default | Scope | Description |
|---|---|---|---|---|
| `managedAgentMaxIterations` | number | `10` | Global only (infra) | The most tool rounds a request may take, 1–50. A request that needs more fails rather than answering |
| `managedAgentRuntime` | boolean | `true` | Global only (infra) | Deploy the harness. Set `false` in a Region without AgentCore Harness; the registry then refuses `runtime: "managed-agent"` |
| `managedAgentTimeoutSeconds` | number | `300` | Global only (infra) | The longest a request may run, in seconds, 30–330, so that a request and its retry on the fallback model fit in the 12 minutes agent-dispatcher has |

**When to turn it off.** Set `managedAgentRuntime: false` only when the Region doesn't have AgentCore Harness. The setting isn't a cost saving, since an unused harness costs nothing. With it on in such a Region, the Orchestration deploy fails when it creates the harness. To check a Region, list its harnesses:

```bash
aws bedrock-agentcore-control list-harnesses --region ${REGION} --max-results 1
```

In a Region with the service, this returns a list, empty or not. Where the service isn't available, it fails with `Could not connect to the endpoint URL`.

Turning it off on a deployment that already has `managed-agent` use cases leaves them registered, but their requests then fail. Move each one to another runtime, or delete it, before you deploy with the setting off.

The harness runs on the same network as the Strands agent: in the VPC with `serviceNetwork: "vpc"` and `agentcoreInVpc: true`, otherwise on AgentCore's public network. In the VPC it pulls its AWS managed container image from a private Amazon ECR repository in the Region at the start of each session, so it needs egress, such as a NAT. The platform gives the harness's role permission to pull that image.

---

## MCP servers

Applies **only to the AgentCore Runtime container** — `simple-rag` has no tool loop.

| Field | Type | Default | Scope | Description |
|---|---|---|---|---|
| `agentcoreGatewayId` | string | — | Global (Strands AgentCore Runtime) | An [AgentCore Gateway](architecture/agentcore.md#agentcore-gateway)'s ID. The container connects to it, signing in with its runtime role, and gives each agent the tools of the targets its use case's `allowedTools` names (`gateway:<target name>`), alongside `mcpServers`, re-reading them every 5 minutes. The Gateway must use IAM inbound authorization. The platform never creates one: in dev and test, the example tools include one ([the example Gateway](examples/example-tools.md#the-example-gateway)) |
| `agentcoreTracingEnabled` | boolean | `false` | Global (Strands AgentCore Runtime) | Send the Runtime's traces to X-Ray, viewable in CloudWatch. Needs CloudWatch Transaction Search enabled once per account and Region first (see below); without it the Orchestration deploy fails with "X-Ray Delivery Destination is supported with CloudWatch Logs as a Trace Segment Destination". The Lambdas' own X-Ray tracing doesn't depend on this. |
| `mcpServers` | `McpServerConfig[]` | `[]` | Global (Strands AgentCore Runtime) | MCP servers the container connects to. It reads each server's tools at startup and again every 5 minutes (every 30 seconds while it has none, such as when the server couldn't be reached), so tools a server adds reach agents without a restart. Used alongside a Gateway when `agentcoreGatewayId` is set. An agent gets a server's tools when its use case's `allowedTools` names it (`mcp:<name>`) or is `["*"]`. To build one, see [connecting an MCP server](guides/connecting-an-mcp-server.md); in dev and test, the example tools include a mock ([the example MCP server](examples/example-tools.md#the-example-mcp-server)) |
| `strandsMaxTurns` | number | `20` | Global (Strands AgentCore Runtime) | The most turns a run in the shared Strands container may take, 1–100, to stop a runaway agent. A turn is one model call and any tools it asks for. A run that reaches it fails, with no partial answer. If a tool may already have made a change, the user is told to check. Each `pipeline` step has its own limit. Agent Lambdas run their own loops, so this doesn't limit them ([set a limit in each one](guides/building-use-cases.md#building-a-strands-use-case)) |

Each `McpServerConfig` entry:

| Field | Type | Required | Description |
|---|---|---|---|
| `headers` | object | No | HTTP headers sent on every request. A value is either the text to send, or `{ "secret": "<name or ARN>" }` to send a Secrets Manager secret's value. The container reads secrets each time it connects, so a rotated key is used from its next connection, and Orchestration lets the runtime role read only the secrets named here. Synth refuses the old `${ENV_VAR}` form, which the container's environment could never supply |
| `name` | string | Yes | The server's name, unique among `mcpServers`: shown in logs, and how a use case's `allowedTools` names it (`mcp:<name>`). Renaming a server takes it away from the use cases that name it until they're changed |
| `transport` | `"streamable-http"` \| `"sse"` | No | How the container connects. Default `"streamable-http"`, MCP's current transport. Use `"sse"` only for a server that offers just the older HTTP+SSE transport, which MCP replaced in 2025 |
| `url` | string | Yes | The server's MCP endpoint, starting `https://`, such as `https://mcp.example.com/mcp` (its SSE endpoint with `transport: "sse"`). It must be reachable from where the AgentCore Runtime runs: through the VPC's egress, such as a NAT, with `agentcoreInVpc: true`, or over the internet with `false` |

Example, with an API key kept in Secrets Manager:
```json
"mcpServers": [
  {
    "name": "internal-data-api",
    "url": "https://data-api.internal.example.com/mcp",
    "headers": { "x-api-key": { "secret": "internal-data-api-key" } }
  }
]
```

Create the secret in the deployment's account and Region, holding the whole header value: for an `Authorization` header, that's `Bearer <token>`, not just the token. A secret encrypted with your own KMS key also needs `kms:Decrypt` for the AgentCore runtime role, `<appName>-agentcore-execution`; the default `aws/secretsmanager` key needs nothing more. See [ADR-012](architecture/adr/ADR-012-mcp-support.md) for the design.

For the Gateway switching guide, see [docs/architecture/agentcore.md](architecture/agentcore.md).

### Enabling AgentCore tracing

**AgentCore tracing is off by default** (`agentcoreTracingEnabled: false`). The Strands agent's step-by-step traces aren't recorded, but its Runtime logs still go to CloudWatch, and the audit table and async results are unaffected. It's off because AWS only accepts the Runtime's trace delivery once CloudWatch Transaction Search is enabled in the account. Without that, the Orchestration deploy fails.

To switch it on:

1. Turn on CloudWatch Transaction Search in the account and Region. It's a one-time, account-wide setting: every X-Ray trace in that Region is then stored in CloudWatch Logs (the `aws/spans` log group, billed as log ingestion). That includes the accelerator's own Lambda, API Gateway and Step Functions traces as well as anything else in the account. Replace `REGION` and `ACCOUNT_ID`:

   ```bash
   aws logs put-resource-policy --region ${REGION} --policy-name TransactionSearchXRayAccess \
     --policy-document '{"Version":"2012-10-17","Statement":[{"Sid":"TransactionSearchXRayAccess","Effect":"Allow","Principal":{"Service":"xray.amazonaws.com"},"Action":"logs:PutLogEvents","Resource":["arn:aws:logs:REGION:ACCOUNT_ID:log-group:aws/spans:*","arn:aws:logs:REGION:ACCOUNT_ID:log-group:/aws/application-signals/data:*"],"Condition":{"ArnLike":{"aws:SourceArn":"arn:aws:xray:REGION:ACCOUNT_ID:*"},"StringEquals":{"aws:SourceAccount":"ACCOUNT_ID"}}}]}'
   aws xray update-trace-segment-destination --region ${REGION} --destination CloudWatchLogs
   ```

2. Check it took effect. It should print `CloudWatchLogs` and `ACTIVE`:

   ```bash
   aws xray get-trace-segment-destination --region ${REGION}
   ```

3. Set `"agentcoreTracingEnabled": true` in `src/infra/config/env.<env>.json`.
4. Redeploy the Orchestration stack: `npx cdk deploy ${STACK}Orchestration-${ENV} --context env=${ENV}` (from `src/infra`).

Traces then appear in the CloudWatch console under **Application Signals → Transaction Search** and the trace map, alongside the Lambda and API Gateway traces.

To switch it off, do it in this order:

1. Set the flag back to `false` and redeploy the Orchestration stack, which removes the Runtime's trace delivery.
2. Optionally, return the account to the default with `aws xray update-trace-segment-destination --region ${REGION} --destination XRay`, if nothing else there uses Transaction Search.

The other way round, the next Orchestration deploy fails on the trace delivery again while the flag is still `true`.

---

## Models

Which Bedrock models the platform uses for inference, judgment, embedding, and failover, plus the threshold at which a failing model is switched to its fallback. The answer and judge models are also in AppConfig, where they can be changed without a deploy ([Changing settings without a deploy](#changing-settings-without-a-deploy-appconfig)).

| Field | Type | Default | Scope | Description |
|---|---|---|---|---|
| `allowedModelIds` | string[] | none: any model | Global | The models a use case may choose as its `modelId` or `fallbackModelId`: model IDs, inference profile IDs or custom model ARNs. Each router in `promptRouters` is added for you, as `prompt-router:<name>`, with its models and its `fallbackModelId`; synth refuses a router or router ARN listed here. Must include `bedrockModelId`, `fallbackModelId`, `judgeModelId` and `judgeFallbackModelId`, or synth fails. The registry refuses any other model, and the admin console offers only these. A use case whose model is later taken off the list answers with the deployment's models instead, with a warning in the logs, and the daily model check emails its name. IAM enforces it too: every platform role, and every agent Lambda built with `StrandsUseCase`, may call only these models and `embeddingModelId`, so an agent's own code can't call another. List the models behind an application inference profile as well as its ARN, and the models behind a router in `promptRouters` given by `arn`, which aren't known until Foundation deploys (synth warns). **To add a model, change this list and deploy**: IAM is built from it at deploy time. The copy in AppConfig can only narrow it, for example to stop a model being chosen during an incident; a model added there alone is ignored, with a warning in the logs, because IAM wouldn't let it be called. A service control policy in your Landing Zone that denies a model wins over this list: the registry accepts the model, but every call to it fails with `AccessDeniedException`, so keep the list within what your SCPs allow |
| `bedrockModelId` | string | `eu.anthropic.claude-sonnet-4-6` | Global → per-use-case (`modelId`) | Primary LLM for inference. May be a model ID, a cross-Region inference profile ID (current Claude models require one — `eu.*` keeps inference in EU Regions, `global.*` can route worldwide), or a custom model ARN. Used by every runtime, except agents in their own Lambda (`strandsAgentFunctionName`), which choose their own model. **Not a prompt router:** routing is chosen per `simple-rag` use case, as its `modelId` ([Intelligent Prompt Routing](guides/intelligent-prompt-routing.md#routing-is-chosen-per-use-case), [ADR-016](architecture/adr/ADR-016-intelligent-prompt-routing.md)). |
| `embeddingModelId` | string | `amazon.titan-embed-text-v2:0` | Global only | One of `amazon.titan-embed-text-v2:0`, `amazon.titan-embed-text-v1`, `cohere.embed-english-v3` or `cohere.embed-multilingual-v3`; synth fails on any other. Every stored vector and cached answer records it, and searches only compare with the same model's, so changing it means re-ingesting every document and reviewed answer ([Changing the embedding model](runbooks/bedrock-model-access.md#changing-the-embedding-model)) |
| `fallbackModelId` | string | `judgeModelId` | Global → per-use-case | Model retried automatically when the primary is throttled or unavailable. Must be a model or inference profile ID, never a prompt router (synth refuses one), so that when a use case's router fails, the fallback skips routing entirely. |
| `judgeFallbackModelId` | string | `bedrockModelId` | Global | Model the judge retries on when `judgeModelId` is throttled or unavailable, and calls first while `judgeModelId` keeps failing. A model or inference profile ID |
| `judgeModelId` | string | `eu.anthropic.claude-haiku-4-5-20251001-v1:0` | Global | Model used by LLM-as-Judge |
| `modelFailoverThreshold` | number | `5` | Global | Failed calls of a model in the last 15 minutes before its fallback is called first, for every request that would use it: a use case's own model, the deployment's or the judge's. It switches back by itself once the failures stop ([runbook](runbooks/circuit-breaker-failover.md)). |
| `promptRouters` | object | none: no routers | Global → per-use-case (`modelId`) | Up to three Intelligent Prompt Routing routers, keyed by a name of 1–20 lowercase letters, numbers and hyphens. None is used by default: an administrator chooses one as a `simple-rag` use case's `modelId`, as `prompt-router:<name>`. Each router is either created by the Foundation stack from `defaultModelId`, `alternateModelId` (two models or inference profile IDs from the same provider) and `responseQualityDifference` (a percentage, 0–100 in steps of 5), or an existing router given by `arn` (in the deployment's account and Region). Either may set `fallbackModelId`, the plain model its use cases fall back to when they have none of their own. Changing a created router's settings replaces it on the next deploy, and use cases keep working, because they save its name. A use case whose router is removed or switched off answers with its fallback model, else the deployment's. See the table below and [Intelligent Prompt Routing](guides/intelligent-prompt-routing.md). |

Each entry of `promptRouters`:

| Field | Type | Default | Description |
|---|---|---|---|
| `alternateModelId` | string | none | The other model, from the same provider as `defaultModelId` |
| `arn` | string | none | ARN of a router that already exists in the deployment's account and Region (`prompt-router/…` or AWS's `default-prompt-router/…`), instead of a model pair. Foundation reads its models when it deploys, so a missing router fails the deploy. With `allowedModelIds` set, list its models there too |
| `defaultModelId` | string | none | The model the router uses unless it expects the other to answer clearly better (AWS's *fallback model* of a router). A model or inference profile ID, not an ARN. With `alternateModelId` and `responseQualityDifference`, instead of `arn` |
| `fallbackModelId` | string | none: the deployment's | The plain model tried when the router fails, for use cases on this router without their own `fallbackModelId`. Never a router |
| `responseQualityDifference` | number | none | How much better, in percent, the alternate model's answer must be expected to be before the router chooses it: 0–100 in steps of 5 (Bedrock refuses other values). Higher keeps more questions on the default model |

The routers' ARNs, models and fallbacks are written by name to the SSM parameter `/<appName>-prompt-routers`, which the Lambdas read at runtime, so a router replaced with a new ARN needs only the Foundation deploy.

> **Model lifecycle:** these defaults were current on 30-09-2026, but Bedrock retires models over time. Once a model reaches end-of-life every call to it fails, and during its Legacy period the price may rise. Check model status before deploying and at least quarterly, and update `bedrockModelId`, `judgeModelId`, `fallbackModelId` and `judgeFallbackModelId` together. See [Model lifecycle](runbooks/bedrock-model-access.md#model-lifecycle--models-are-retired-over-time) for the checks and the full list of places model IDs are set.

### Models outside the EU

The default models are `eu.*` cross-Region inference profiles, which route only between EU Regions, so they work only in a deployment in an EU Region. In any other Region, change the `eu.` prefix of `bedrockModelId`, `judgeModelId`, `fallbackModelId`, `judgeFallbackModelId`, every entry in `allowedModelIds` and the models in any `promptRouters`:

| Prefix | Routes between |
|---|---|
| `apac.` | Asia Pacific Regions |
| `global.` | Commercial Regions worldwide |
| `us.` | US Regions |

Not every model has a profile for every geography: check the [supported Regions and models for inference profiles](https://docs.aws.amazon.com/bedrock/latest/userguide/inference-profiles-support.html) before you deploy. `embeddingModelId` is called in your Region without a profile, so it keeps its value. Synth doesn't check the prefix against the Region, so a mismatch shows up as failed questions.

---

## Network mode

How the API Gateway is exposed — regional with WAF, fully private, or private behind an internal ALB — determined by your Landing Zone's network topology.

| Field | Type | Default | Scope | Description |
|---|---|---|---|---|
| `albCertificateArn` | string | — | Global only (infra) | ACM certificate ARN for the internal ALB HTTPS listener. Required when `networkMode=private-alb-waf` |
| `cognitoUserPoolDomainPrefix` | string | auto | Global only (infra) | Prefix of the Cognito hosted sign-in domain, which browser UIs use in `cognito` mode and the ALB in `private-alb-waf` (default `<appName>-{account}`). With `cognitoUserPoolId`, the existing pool's own domain prefix: required for `private-alb-waf`, and for browser UIs to sign in |
| `enableBotControl` | boolean | `false` | Global only (infra) | Add AWS WAF Bot Control (common level) to the WAF ACL. A paid add-on (about $10/month plus per-request charges) aimed at browser traffic. When on, its `CategoryHttpLibrary` rule counts instead of blocking, so programmatic clients such as `curl`, SDKs and backend services still get through. Without it, the WAF still applies the common rule set, a per-IP rate limit and, when they're on, the rule groups below |
| `enableWafThreatRules` | boolean | `true` with `deploymentType: "prod"`, `false` with `"dev"` | Global only (infra) | Add two AWS managed rule groups to the WAF ACL: known bad inputs (requests that match known exploits, such as Log4j) and Amazon's IP reputation list (addresses linked to malicious activity). About $2/month for both. Production needs them: unless `deploymentType` is `"dev"`, `false` fails before anything is deployed. A question that quotes an exploit can be blocked with a `403`. They protect the REST API, not the WebSocket API, and have no effect with `networkMode: "private"`, where the ACL isn't attached to anything |
| `networkMode` | enum | `regional-waf` | Global only (infra) | API Gateway topology |

| `networkMode` value | API Gateway type | WAF | WebSocket API | When to use |
|---|---|---|---|---|
| `private` | PRIVATE | None (LZ handles it) | No — clients poll `GET /query/{requestId}` | Fully private: reachable only through the execute-api VPC endpoint. WAF handled at network layer |
| `private-alb-waf` | PRIVATE | On internal ALB | No — clients poll `GET /query/{requestId}` | Fully private + WAF required |
| `regional-waf` | REGIONAL | On the REST API stage (not the WebSocket API) | Yes, signed in like the REST API (except with `authMode: "api-key"`) | Default — lowest friction, good for dev/staging. Reachable from the internet, protected by WAF and the authorizer |

The private modes also create the execute-api VPC endpoint (~$15/month), which `regional-waf` doesn't need.

The WebSocket API (pushed async results and streamed tokens) isn't created in the private modes because API Gateway can't make a WebSocket API private and AWS WAF can't be attached to one, so it would be the deployment's one internet-facing endpoint. See [ADR-008](architecture/adr/ADR-008-network-mode.md) for full rationale. For how each mode combines with `serviceNetwork`, see [Choosing a combination](#choosing-a-combination).

In `regional-waf`, AWS WAF protects the REST API but not the WebSocket API, which is reachable from the internet. What protects it is the `$connect` sign-in (the same JWT or SigV4 signing as the REST API), the router only pushing results to the caller's own connection, and its one client route, `$default`, which only replies with the connection ID. WAF's rate-based rules don't cover connection attempts. The stack sets no throttling on the WebSocket stage, so only API Gateway's account-wide limit applies. Each connection, message and disconnection is recorded in the `/<appName>/ws-access` log group for `logRetentionDays`, with the IP address, status and connection ID but never the sign-in token.

---

## Quality and HITL

Pre-validation gates, the judge's confidence threshold, and whether an answer scored below it goes to human review ([which settings to use](guides/building-use-cases.md#which-settings-to-use)).

| Field | Type | Default | Scope | Description |
|---|---|---|---|---|
| `enableHighRiskPiiCheck` | boolean | `true` | Global | Have pre-validation refuse a question with a card, passport or US Social Security number ([what turning it off means](runbooks/pre-validation-false-positives.md#turning-off-only-the-personal-data-check)). It's on even when the guardrail handles PII. A change needs a deploy. Has no effect with `enablePreValidation` off. While it's on, each question that gets this far pays Comprehend's charge for finding personal data |
| `enableHitlEscalation` | boolean | `true` | Global switch → per-use-case off | Send answers scored below the confidence threshold to human review. When off, they're delivered anyway, with their score, and not cached ([when an answer goes to human review](guides/building-use-cases.md#when-an-answer-goes-to-human-review)). Set `false` for a deployment where nobody reviews answers, such as a dev or test deployment, or an organisation without reviewers: an escalated answer waits in the review queue, and if nobody decides it within `hitlTimeoutHours`, the user never gets one. For a temporary change, turn it off per use case or in AppConfig ([runbook](runbooks/hitl-queue-management.md#disabling-hitl-temporarily)); a deploy can undo an AppConfig change ([changing settings without a deploy](#changing-settings-without-a-deploy-appconfig)) |
| `enableLlmJudge` | boolean | `true` | Global switch → per-use-case off | Have the judge score each answer. Meant for use cases that answer from documents; usually off for agents ([turning the judge on and off](guides/building-use-cases.md#turning-the-judge-on-and-off)). Can be changed in AppConfig without a deploy |
| `enablePreValidation` | boolean | `true` | Global | Run Comprehend's language and PII checks on every request. Questions in languages other than English, German, French, Spanish, Italian, Dutch and Portuguese are refused ([pre-validation](runbooks/pre-validation-false-positives.md)). Set `false` for internal-only deployments to save 200–500 ms per request. Toggleable at runtime via AppConfig without a CDK redeploy. When on at deploy time, also creates the Comprehend VPC endpoint (~$15/month); if it's off then and turned on later through AppConfig, Comprehend calls leave through the NAT until a deploy with it on. |
| `hitlReviewUrl` | string | — | Global | URL of your reviewer UI (e.g. a hosted copy of `src/frontend/hitl-review`, or `http://localhost:5173/` for the [local copy](guides/example-frontends.md)). Expert emails link to `{hitlReviewUrl}?reviewId={id}`; when unset they show the review ID only. |
| `hitlTimeoutHours` | number | `24` | Global | How long the HITL Step Functions state machine waits for a reviewer decision. Align with your support SLA. A review can still be decided afterwards, but the user isn't told; the admin console marks it **Window passed** (`frontend_config.py` copies the value into its `config.js`) |
| `judgeConfidenceThreshold` | number | `3` | Global → per-use-case | The confidence threshold: the lowest score a use case accepts, a whole number from 1 to 6. An answer scored below it goes to human review; 6, above the top score of 5, sends every answer, when `enableHitlEscalation` is on ([confidence thresholds](guides/building-use-cases.md#confidence-thresholds)). Set per use case in the registry or on its CDK construct; the global value changes only on a deploy |

---

## RAG and chunking

Controls how documents are split at ingestion time and how many chunks are retrieved at query time — directly affecting answer quality, cost, and latency.

| Field | Type | Default | Scope | Description |
|---|---|---|---|---|
| `chunkOverlap` | number | `50` | Global | Word overlap between adjacent chunks |
| `chunkSize` | number | `500` | Global | Target words per chunk during ingestion |
| `defaultChunkStrategy` | `semantic` \| `hierarchical` \| `fixed` | `semantic` | Global → per-use-case (`chunkStrategy`) | Chunking strategy at ingestion time. Not applicable when `vectorStoreBackend = "bedrock-kb"`. |
| `maxTokens` | number | `2048` | Global → per-use-case | Maximum output tokens for each model call, 1–8,192 ([how to change it](#changing-answer-settings), [maximums](#maximums)). Set higher for summarisation (such as `8192`), lower for Q&A (such as `512`) to reduce cost |
| `ragTopK` | number | `5` | Global → per-use-case | Number of chunks retrieved from the vector store per query, 1–50 ([how to change it](#changing-answer-settings), [maximums](#maximums)) |
| `similarityThreshold` | number | `0.92` | Global → per-use-case | Minimum cosine similarity for a semantic cache hit. Legal/contract use cases should set `0.97`+ |

---

## Semantic cache

Caches validated answers by embedding similarity within each use case, so semantically equivalent repeat queries skip Bedrock entirely. A use case is only ever answered from its own cached answers. An answer is cached when the judge scores it at or above the use case's threshold, unless it says any of what was asked isn't in the documents. An honest "the documents don't say", or a partial answer that says so for part of the question, isn't cached, so a document uploaded later is used straight away. Nor is a `strands` agent's answer when the agent was given the user's long-term memories ([AgentCore Memory](architecture/agentcore.md#memory)): the cache is shared by everyone who asks the use case, so it would pass one person's circumstances to another. Those users still get answers other people's questions have cached. Nor is an agent's answer when any tool other than document search ran while it was being produced, including in an agent step of a pipeline: the tool may have acted for that user, such as looking up their bookings, or read live data, so its answer mustn't go to the next person who asks. Each such skip is counted in the `CacheSkippedToolUsed` metric. An agent Lambda that doesn't report the tools it called (`steps`) counts as having used one. Questions later in a conversation skip the cache altogether, because the earlier turns change the right answer. It applies to every runtime: an async use case (`strands`, `managed-agent`, `pipeline`) answered from the cache returns `200` with the answer and `"cached": true` instead of `202`. Turn it off for agents whose answers depend on memory or on live data they get without a tool.

| Field | Type | Default | Scope | Description |
|---|---|---|---|---|
| `enableSemanticCache` | boolean | `true` | Global switch → per-use-case off | Cache validated answers by embedding similarity, scoped per use case namespace. Can be changed in AppConfig without a deploy |
| `semanticCacheTtlSeconds` | number | `86400` | Global | How long a cached answer can be served (seconds), from when it's stored. Lower for fast-changing data (news, market data). `86400` = 24 h. An expired answer is never served; DynamoDB deletes it from the table some time later, often days later. |

---

## Service network

Where the platform's Lambdas run, and so how they reach AWS services ([ADR-021](architecture/adr/ADR-021-service-network.md)). It doesn't change how clients reach the API: that's `networkMode`.

| Field | Type | Default | Scope | Description |
|---|---|---|---|---|
| `agentcoreInVpc` | boolean | `true` | Global only (infra) | With `serviceNetwork: "vpc"`, run the Strands agent's AgentCore Runtime in the VPC too. Set `false` to run it on AgentCore's public network while the Lambdas stay in the VPC ([below](#keeping-the-agent-out-of-the-vpc)). Ignored with `public`, where `true` is refused |
| `serviceNetwork` | enum | `public` | Global only (infra) | Run the Lambdas outside any VPC (`public`) or in the VPC's private subnets (`vpc`) |

| `serviceNetwork` value | Lambdas run | Needs | VPC endpoints | When to use |
|---|---|---|---|---|
| `public` | Outside any VPC | No VPC, so the three VPC fields can be left out | None | Default. Dev and other `regional-waf` deployments with no private-network requirement. No endpoint or NAT cost, and deploys and deletions don't wait for Lambda to release network interfaces |
| `vpc` | Every Lambda and the AgentCore Runtime (unless `agentcoreInVpc` is `false`), except the authorizers, in the private subnets of `vpcId`. The Lambdas share one security group; the AgentCore Runtime has its own | A VPC with private subnets and a NAT or other egress: `vpcId`, `vpcCidrBlock`, `privateSubnetIds`, `availabilityZones`, `privateSubnetRouteTableIds` | Created for the features in use, ~$15/month each (~$44/month with the other settings at their defaults) | Required by the private network modes and the `opensearch` backend, and where policy keeps service traffic inside your VPC. Set it explicitly |

With `public`, Lambda traffic to AWS services goes over the services' public endpoints instead of through your VPC. It's still TLS and IAM-signed, but if your organisation requires that traffic to stay in the VPC, keep `vpc`. Synth refuses `public` with `networkMode` `private` or `private-alb-waf`, whose API is reachable only inside a VPC, and with `vectorStoreBackend: "opensearch"`, whose collection is reachable only through its VPC endpoint. The authorizers (the WebSocket `$connect` authorizer, and the REST API's in `oidc` mode) run outside the VPC with either setting: they handle only tokens, and fetch the identity provider's signing keys from the internet ([ADR-009](architecture/adr/ADR-009-pluggable-auth.md)). So do the small helper functions CDK adds for custom resources.

### Keeping the agent out of the VPC

`agentcoreInVpc: false` runs the AgentCore Runtime on AgentCore's public network while every Lambda stays in the VPC. Its traffic to AWS services then uses their public endpoints (TLS, IAM-signed). It applies to the whole deployment: every use case that runs on the shared AgentCore Runtime gets the same network, while Strands use cases with their own agent Lambda follow `serviceNetwork`. Turn it off when:

- AgentCore doesn't support the Availability Zone of one of your subnets, so the Orchestration deploy fails on the Runtime
- the agent's tools are on the internet, such as public MCP servers or an AgentCore Gateway (an AWS endpoint reached over the internet), so its traffic would leave through the NAT anyway.

The [managed-agent harness](#managed-agent-runtime) follows the same setting.

Changing it on a live deployment updates the Runtime and the harness in place. From `false` to `true`, deploy Foundation with Orchestration, since Foundation only exports the AgentCore security group once a stack uses it:

```bash
npx cdk deploy ${STACK}Foundation-${ENV} ${STACK}Orchestration-${ENV} --exclusively --context env=${ENV}
```

### Choosing a combination

`networkMode` decides how clients reach the API, and `serviceNetwork` how the Lambdas reach AWS services. Four of the six combinations work:

| `networkMode` | With `serviceNetwork: "vpc"` | With `serviceNetwork: "public"` (default) |
|---|---|---|
| `private` | API reachable only from inside your VPC. Clients poll `GET /query/{requestId}` for async results. Any vector store | Refused at synth |
| `private-alb-waf` | As `private`, plus AWS WAF and Cognito sign-in on an internal ALB. Needs `albCertificateArn`. Any vector store. Users signed in at the ALB aren't yet identified individually | Refused at synth |
| `regional-waf` (default) | API reachable from the internet behind AWS WAF; service traffic stays in your VPC. WebSocket push. Any vector store | API reachable from the internet behind AWS WAF; no VPC needed. WebSocket push. S3 Vectors or Bedrock Knowledge Bases, not OpenSearch Serverless |

WebSocket push also needs an `authMode` other than `api-key`. Bedrock Knowledge Bases and S3 Vectors work in every combination.

Typical choices:

| Scenario | `networkMode` | `serviceNetwork` | Why |
|---|---|---|---|
| High-throughput retrieval on OpenSearch Serverless | any | `vpc` | The collection is reachable only through its VPC endpoint |
| Internal tool used only from your corporate network (VPN, Direct Connect or Transit Gateway into the VPC), with WAF handled by your network | `private` | `vpc` | The API has no internet-facing endpoint |
| Internal tool used only from your corporate network, where WAF must sit in front of the API | `private-alb-waf` | `vpc` | The internal ALB carries the WAF and Cognito sign-in |
| Staff or customer app used over the internet, where policy keeps service traffic in your VPC | `regional-waf` | `vpc` | Clients reach the API directly; the Lambdas reach AWS through your VPC endpoints and egress |
| Trying it out, a dev account, or no Landing Zone VPC | `regional-waf` | `public` | Lowest cost: no VPC endpoints or NAT, and deletions don't wait for network interfaces |

### Switching an existing deployment

Set these once per terminal, from the repository root in the virtual environment. They give the commands below your deployment's Region and the names of its stacks and resources (`dev` is the environment; use yours):

```bash
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py dev --shell)"
```

**From `vpc` to `public`:** Foundation stops creating the security groups that the Knowledge, Orchestration, Observability, UseCases and ExampleTools stacks import, and CloudFormation can't remove an export while another stack uses it. Deploy those stacks on their own first (leave out the example stacks you don't have), which moves their Lambdas and the AgentCore Runtime out of the VPC, then Foundation, which deletes the Lambdas' security group and the endpoints:

```bash
npx cdk deploy ${STACK}Knowledge-${ENV} ${STACK}Orchestration-${ENV} ${STACK}Observability-${ENV} ${STACK}UseCases-${ENV} ${STACK}ExampleTools-${ENV} --exclusively --context env=${ENV}
npx cdk deploy ${STACK}Foundation-${ENV} --context env=${ENV}
```

Foundation's update can then sit in `UPDATE_COMPLETE_CLEANUP_IN_PROGRESS` for up to about an hour, with `resource sg-… has a dependent object` in its events: CloudFormation can't delete the Lambdas' security group while AWS still holds Lambda's network interfaces in it. The deployment already works on `"public"` meanwhile. If AWS hasn't deleted them by then, CloudFormation gives up, the stack still ends `UPDATE_COMPLETE`, and the group is left behind. Foundation also keeps the AgentCore Runtime's security group on purpose, because AgentCore can hold its interfaces for up to 8 hours. So once Foundation's update has finished, run the network clean-up, which deletes detached Lambda interfaces and then each group nothing holds:

The first command lists what was left behind; the second deletes it:

```bash
python src/scripts/clean_up_network.py ${ENV}
python src/scripts/clean_up_network.py ${ENV} --delete
```

Run it again later for the AgentCore Runtime's group. Don't skip it: until the Lambdas' group is gone, switching back to `vpc` fails, because the group's name is taken. The network system tests flag both groups. [Teardown and Network Clean-up Failures](runbooks/teardown-failures.md) says how to check what holds a group.

**From `public` to `vpc`:** set the VPC fields and deploy the stacks as usual ([updating a deployment](guides/deployment.md#updating-a-deployment)). Foundation deploys first and creates what the other stacks need.

---

## Streaming

Whether Bedrock tokens are pushed to the client via WebSocket as they are generated — applies to the `simple-rag` runtime only.

Streaming needs a WebSocket connection, so it only happens when the deployment has a WebSocket API (`networkMode: "regional-waf"` with an `authMode` other than `api-key`) and the request includes the caller's `connectionId`. Otherwise `enableStreaming` has no effect and the full answer comes back in the `POST /query` response as normal.

**An answer that could be sent for human review is never streamed.** Once text has been streamed, it can't be taken back. So when the judge (`enableLlmJudge`) and human review (`enableHitlEscalation`) are both on for the use case, nothing is sent until the judge has scored the whole answer. If it passes, the whole answer is sent over the WebSocket. If not, only the review message is sent. Both are on by default. **To stream a use case's answers, set its own `enableStreaming` to `true`, and turn off its human review or its judge.** Low-scoring answers then go to users, not reviewers, and if the judge is off, answers aren't scored at all. The guardrail still checks them.

**Streaming has no deployment setting.** Each use case chooses, and it's off unless the use case sets `enableStreaming` to `true`: in its registry entry ([API reference](api-reference.md)), in the admin console, or with the `SimpleRagUseCase` construct ([props](guides/building-use-cases.md#simpleragusecase)).

---

## Vector store (retrieval backend)

`vectorStoreBackend` sets the deployment's backend. Ingestion, retrieval (`inbound-rag`) and the feedback loop all use it, unless a use case chooses another (see [Per-use-case backends](#per-use-case-backends) below).

| Backend | Cost model | Query latency | Chunking control | Best for |
|---|---|---|---|---|
| `bedrock-kb` | Per-request retrieval + managed storage | ~100–300ms | Managed by BKB (configured in KB console) | Fully managed pipeline — BKB handles chunking, embedding, indexing from S3 |
| `opensearch` | Always-on OCU pricing (~$350/month minimum) | ~10–50ms | Full (fixed/semantic/hierarchical) | High query volume, large document sets, sub-50ms p99 required |
| `s3vectors` (default) | Per-request + per-GB stored, no cluster | ~50–200ms | Full (fixed/semantic/hierarchical) | Most deployments — no minimum cost, scales to zero |

**Bedrock Knowledge Bases (`bedrock-kb`) trade-offs:**
- Ingestion is managed: for each upload the Lambda writes a metadata file beside the document, syncs the data source and waits for the sync; BKB chunks, embeds and indexes
- Custom chunk strategies (`fixed`, `semantic`, `hierarchical`) are not available
- No local embedding call at query time — BKB's own kNN search is used
- **When to use:** zero infrastructure to manage, need BKB native integrations (Confluence, SharePoint, web crawl)
- **When to stick with s3vectors/opensearch:** custom chunking, per-use-case embedding model control, custom document-level invalidation on re-upload or delete

**Turning it on** takes one field. The Foundation stack then creates the Knowledge Base:

```json
{
  "vectorStoreBackend": "bedrock-kb"
}
```

| Field | Type | Default | Scope | Description |
|---|---|---|---|---|
| `bedrockKnowledgeBaseDataSourceId` | string | — | Global | Required with `bedrockKnowledgeBaseId`: its data source pointing at the accelerator-knowledge S3 bucket. |
| `bedrockKnowledgeBaseId` | string | — | Global | Optional. An existing Knowledge Base to use, with `bedrock-kb` or `enableBedrockKnowledgeBase`, instead of creating one. |
| `enableBedrockKnowledgeBase` | boolean | `false` | Global | Also provide a Knowledge Base when `vectorStoreBackend` is another backend, so individual use cases can choose `bedrock-kb`. |
| `knowledgeBaseParsingModelId` | string | — (Bedrock's default parser, text only) | Global | The model or inference profile that parses documents for the Knowledge Base the Foundation stack creates, so text in images, such as scanned pages, is read, as Textract reads it for the other backends. A Claude, Nova or Llama 4 vision model, such as `eu.anthropic.claude-haiku-4-5-20251001-v1:0`; it must be in `allowedModelIds` when that's set. It parses every PDF, scanned or not, at the model's price per token ([running costs](running-costs.md#knowledge-base-parsing)). Changing it replaces the Knowledge Base's data source, which takes its passages with it, and reads every document again. Deploy Foundation. Not with `bedrockKnowledgeBaseId`: choose your own Knowledge Base's parser on its data source. |
| `vectorStoreBackend` | `opensearch` \| `s3vectors` \| `bedrock-kb` | `s3vectors` | Global → per-use-case (`vectorStoreBackend`) | Pluggable vector store backend. Changing after initial deploy requires re-ingesting all documents. The OpenSearch Serverless collection (and its VPC endpoint) is only created for `opensearch`. The S3 vector bucket is created for `s3vectors`, and with a stack-created Knowledge Base. |

**The Knowledge Base the stack creates** (`<appName>-knowledge-base`) stores its vectors in an `<appName>-bedrock-kb` index in the accelerator's S3 Vectors bucket, embeds with `embeddingModelId`, and syncs the knowledge bucket's `documents/` prefix with Bedrock's default chunking. The index's vector size comes from the embedding model; the supported models are listed in `EMBEDDING_DIMENSIONS` in `config.ts`. Deploy Foundation first, then Knowledge and Orchestration, which pick up its ID. Because the S3 Vectors bucket exists in both modes, switching between `s3vectors` and `bedrock-kb` doesn't delete it. Switching back to `s3vectors` removes the Knowledge Base outputs that Knowledge and Orchestration use, so deploy those two with `--exclusively` before Foundation (see [CDK deploy failures](runbooks/cdk-deploy-failures.md)).

Bedrock's default parser reads only a document's text, so a scanned page, or a page that's an image inside a digital PDF, is lost. Set `knowledgeBaseParsingModelId` to have a foundation model read each page as an image instead, so the text on a scanned page is read too. Bedrock can't change the parser of a data source, so changing that setting replaces it: the new data source reads every document again as soon as Foundation deploys, and the old one goes with its passages. Its ID is kept in the `/<appName>-knowledge-base-data-source` SSM parameter, which ingestion reads when it syncs, so Knowledge and Orchestration don't need deploying again.

**Using an existing Knowledge Base** instead: set `bedrockKnowledgeBaseId` and `bedrockKnowledgeBaseDataSourceId`, and the stacks use yours rather than creating one ([Using an existing Knowledge Base](#using-an-existing-knowledge-base)).

**How use cases stay separate.** One Knowledge Base serves every use case. When a document is uploaded to `documents/<useCaseId>/`, ingestion writes `<document>.metadata.json` beside it with the use case's `knowledgeIndexName`. Retrieval filters on that value, so a use case only sees documents ingested for its index, as it would with the other backends. A document added to the bucket some other way, without its metadata file, isn't returned to any use case: upload it again under `documents/<useCaseId>/`.

**Ingestion status** in `<appName>-ingestion`: `SYNCING` while the sync runs (`bkbJobId` holds the job), then `COMPLETE` or `FAILED`. Bedrock runs one sync per data source at a time, so ingestion waits for a sync that's already running. If that one doesn't finish within the Lambda's time, the document shows `WAITING_FOR_SYNC` and SQS retries it. A sync that outlasts the Lambda leaves `SYNCING`; check the job in the Bedrock console. Deleting a document deletes its metadata file and syncs again, which removes it from the Knowledge Base: `DELETING`, then `DELETED`.

**Human corrections.** When a reviewer adds an approved answer to the knowledge base, the feedback loop saves it as `documents/<useCaseId>/corrections/correction-<reviewId>.txt`, and ingestion syncs it like any other document.

### Using an existing Knowledge Base

Bring your own Knowledge Base when you want to manage it yourself: its vector store, chunking or parser. The platform still owns the documents. Your Knowledge Base reads them from the platform's knowledge bucket, and ingestion writes each document's metadata file and starts the sync, as it does for the Knowledge Base the stack creates. What yours needs:

| Part | What it needs |
|---|---|
| Data source | An S3 data source on `<appName>-knowledge-<account>-<region>` with the inclusion prefix `documents/`, so the review and feedback files elsewhere in the bucket aren't indexed. A data deletion policy of `DELETE`, so a deleted document's passages go with it |
| Embedding model | Any the Knowledge Base supports. It needn't be `embeddingModelId`, which the platform still uses for the semantic cache |
| Metadata | `indexName` must stay filterable, since retrieval filters on it to keep use cases apart. With S3 Vectors, make Bedrock's own `AMAZON_BEDROCK_TEXT` and `AMAZON_BEDROCK_METADATA` keys non-filterable when you create the index, or a long passage goes over the index's limit on filterable metadata |
| Parser | Chosen on the data source. Bedrock's default reads only text; to read scanned pages, choose a foundation model, as `knowledgeBaseParsingModelId` does for the Knowledge Base the stack creates |
| Service role | Read access to `documents/` in the knowledge bucket, `bedrock:InvokeModel` on the embedding and parsing models (and `bedrock:GetInferenceProfile` when the parser is an inference profile), and access to the vector store |

The commands below create one that stores its vectors in a new S3 Vectors bucket, embeds with Titan Text Embeddings v2 and parses with Claude Haiku 4.5 through its `eu` inference profile. Change the models to suit your Region. First set the variables, from the repository root with the virtual environment active:

```bash
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py dev --shell)"
export VB="${APP}-own-kb-${ACCOUNT}-${REGION}"
export EMBED="amazon.titan-embed-text-v2:0"
export PARSER="eu.anthropic.claude-haiku-4-5-20251001-v1:0"
export PARSER_MODEL="anthropic.claude-haiku-4-5-20251001-v1:0"
```

Create the vector bucket and its index, with a vector size to match the embedding model (1024 for Titan v2):

```bash
aws s3vectors create-vector-bucket --vector-bucket-name "${VB}"
aws s3vectors create-index --vector-bucket-name "${VB}" --index-name knowledge --data-type float32 --dimension 1024 --distance-metric cosine --metadata-configuration '{"nonFilterableMetadataKeys":["AMAZON_BEDROCK_TEXT","AMAZON_BEDROCK_METADATA"]}'
```

Create the Knowledge Base's service role:

```bash
cat > kb-trust.json <<EOF
{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"Service":"bedrock.amazonaws.com"},"Action":"sts:AssumeRole",
 "Condition":{"StringEquals":{"aws:SourceAccount":"${ACCOUNT}"},"ArnLike":{"aws:SourceArn":"arn:aws:bedrock:${REGION}:${ACCOUNT}:knowledge-base/*"}}}]}
EOF
cat > kb-policy.json <<EOF
{"Version":"2012-10-17","Statement":[
 {"Effect":"Allow","Action":"s3:GetObject","Resource":"arn:aws:s3:::${APP}-knowledge-${ACCOUNT}-${REGION}/documents/*"},
 {"Effect":"Allow","Action":"s3:ListBucket","Resource":"arn:aws:s3:::${APP}-knowledge-${ACCOUNT}-${REGION}","Condition":{"StringLike":{"s3:prefix":["documents/*"]}}},
 {"Effect":"Allow","Action":"bedrock:InvokeModel","Resource":"arn:aws:bedrock:${REGION}::foundation-model/${EMBED}"},
 {"Effect":"Allow","Action":["bedrock:InvokeModel","bedrock:GetInferenceProfile"],"Resource":["arn:aws:bedrock:${REGION}:${ACCOUNT}:inference-profile/${PARSER}","arn:aws:bedrock:*::foundation-model/${PARSER_MODEL}"]},
 {"Effect":"Allow","Action":["s3vectors:PutVectors","s3vectors:GetVectors","s3vectors:DeleteVectors","s3vectors:QueryVectors","s3vectors:GetIndex"],"Resource":"arn:aws:s3vectors:${REGION}:${ACCOUNT}:bucket/${VB}/index/knowledge"}]}
EOF
aws iam create-role --role-name "${APP}-own-kb-${REGION}" --assume-role-policy-document file://kb-trust.json
aws iam put-role-policy --role-name "${APP}-own-kb-${REGION}" --policy-name knowledge-base --policy-document file://kb-policy.json
```

Create the Knowledge Base. A new role takes a few seconds to reach Bedrock: if this fails with "unable to assume the given role", wait ten seconds and run it again. Note the ID it prints:

```bash
aws bedrock-agent create-knowledge-base --name "${APP}-own-kb" --role-arn "arn:aws:iam::${ACCOUNT}:role/${APP}-own-kb-${REGION}" --knowledge-base-configuration "{\"type\":\"VECTOR\",\"vectorKnowledgeBaseConfiguration\":{\"embeddingModelArn\":\"arn:aws:bedrock:${REGION}::foundation-model/${EMBED}\"}}" --storage-configuration "{\"type\":\"S3_VECTORS\",\"s3VectorsConfiguration\":{\"indexArn\":\"arn:aws:s3vectors:${REGION}:${ACCOUNT}:bucket/${VB}/index/knowledge\"}}" --query knowledgeBase.knowledgeBaseId --output text
```

Then its data source, with the Knowledge Base's ID in place of `KB0000000`. Note the ID this prints too:

```bash
export KB_ID=KB0000000
aws bedrock-agent create-data-source --knowledge-base-id "${KB_ID}" --name knowledge --data-deletion-policy DELETE --data-source-configuration "{\"type\":\"S3\",\"s3Configuration\":{\"bucketArn\":\"arn:aws:s3:::${APP}-knowledge-${ACCOUNT}-${REGION}\",\"inclusionPrefixes\":[\"documents/\"]}}" --vector-ingestion-configuration "{\"parsingConfiguration\":{\"parsingStrategy\":\"BEDROCK_FOUNDATION_MODEL\",\"bedrockFoundationModelConfiguration\":{\"modelArn\":\"arn:aws:bedrock:${REGION}:${ACCOUNT}:inference-profile/${PARSER}\"}}}" --query dataSource.dataSourceId --output text
```

Leave out `--vector-ingestion-configuration` to keep Bedrock's default parser, and the `GetInferenceProfile` statement with it.

Set both IDs in `env.<env>.json`, alongside `"vectorStoreBackend": "bedrock-kb"` or `"enableBedrockKnowledgeBase": true`:

```json
{
  "bedrockKnowledgeBaseId": "KB0000000",
  "bedrockKnowledgeBaseDataSourceId": "DS0000000"
}
```

**On a new deployment**, deploy as usual. **On a deployment whose Foundation stack created a Knowledge Base**, switching to yours deletes that one and its index, and with `bedrock-kb` as the deployment's backend, the S3 Vectors bucket too. A use case that chose `s3vectors` must move to `bedrock-kb` first ([per-use-case backends](#per-use-case-backends)), because CloudFormation can't delete a bucket with indexes in it. Then deploy the stacks that import the bucket before Foundation, so its export can go:

```bash
cd src/infra
npx cdk deploy ${STACK}Knowledge-${ENV} ${STACK}Orchestration-${ENV} --exclusively --context env=${ENV} --require-approval never
npx cdk deploy ${STACK}UseCases-${ENV} --exclusively --context env=${ENV} --require-approval never
npx cdk deploy ${STACK}Foundation-${ENV} --context env=${ENV} --require-approval never
cd ../..
```

Leave out the UseCases line if you don't deploy the example stacks. Once Foundation has deployed, sync the data source once, so your Knowledge Base reads the documents already in the bucket, with the metadata files ingestion wrote for them:

```bash
aws bedrock-agent start-ingestion-job --knowledge-base-id "${KB_ID}" --data-source-id DS0000000 --query ingestionJob.ingestionJobId --output text
```

From then on, ingestion syncs it whenever a document is uploaded or deleted. The data source's ID is kept in the `/<appName>-knowledge-base-data-source` SSM parameter, so a later change of data source needs only a Foundation deploy.

### Switching to OpenSearch Serverless

Set `"vectorStoreBackend": "opensearch"` in `env.<env>.json` **before the first deploy**. No code changes are needed. The collection bills a minimum of 2 OCUs (about $350/month) even when idle, so it's only worth it for high query volumes or sub-50 ms retrieval.

Switching an existing deployment is disruptive, so the simplest route is a fresh environment. On an existing one, expect:

- **Cross-stack references block a plain redeploy.** The Knowledge, Orchestration and UseCases stacks import the vector bucket or collection ARN from Foundation, and CloudFormation won't remove an export that's still in use. Destroy those stacks first (`cdk destroy`), then redeploy everything from Foundation.
- **The old store isn't cleaned up for you.** CloudFormation can only delete the S3 vector bucket once it's empty, and the Accelerator's own indexes are created at runtime, not by CloudFormation. Delete them (`aws s3vectors list-indexes` / `delete-index`) before switching away from `s3vectors`.
- **Everything has to be re-indexed.** Re-upload documents to trigger ingestion into the new store.

### Per-use-case backends

The design, and the alternatives considered, are in [ADR-019](architecture/adr/ADR-019-bedrock-knowledge-bases-backend.md).

A use case can store its documents in a different backend from the deployment's by setting `vectorStoreBackend` in its registry entry (`POST /registry`, or the `SimpleRagUseCase` construct's prop). Ingestion, retrieval and the feedback loop then use that backend for its documents. It must be a backend the deployment created, and the registry API rejects any other:

| Deployment | Use cases can choose |
|---|---|
| `bedrock-kb`, existing Knowledge Base | `bedrock-kb` |
| `bedrock-kb`, Knowledge Base created by the stack | `bedrock-kb` or `s3vectors` (the Knowledge Base's bucket) |
| `opensearch` | `opensearch`; plus `bedrock-kb` and `s3vectors` with `enableBedrockKnowledgeBase: true` |
| `s3vectors` | `s3vectors`; plus `bedrock-kb` with `enableBedrockKnowledgeBase: true` |

OpenSearch Serverless can only be the deployment's backend, because the collection costs about $350/month whether one use case uses it or all of them. Changing a use case's backend moves its documents to the new one, in the background ([changing a use case's index](guides/building-use-cases.md#knowledge-indexes)). Agent runtimes that call `inbound-rag` directly (Strands tools) don't send the use case's backend, so they search the deployment's.
