# ADR-023: Roles and Use Case Access

**Date:** 12 Nov 2026  
**Status:** Accepted  
**Deciders:** Platform Engineering  
**Requirements:** FR-36, FR-83 and FR-110 in the [requirements](../../requirements.md); sets constraints for FR-31 (callers behind the internal ALB), FR-48, FR-91, FR-97, FR-111 and FR-112

---

## Context

Every signed-in caller can do everything. In every `authMode`, a caller who gets past API Gateway can:

- **decide human reviews.** `PUT /hitl/{reviewId}` approves or rejects any review, including one escalated from the caller's own question. An approved answer is written to the use case's knowledge index, so later users of the use case get it back as a verified answer.
- **change use cases.** `POST`, `PUT` and `DELETE /registry` can rewrite a system prompt, turn off the judge or guardrail, or deregister a use case.
- **read every review.** `GET /hitl` lists every escalated question and draft answer, from every use case.
- **ask any use case.** `POST /query` accepts any `useCaseId`, so anyone with an account can ask the HR, legal or finance assistant and get answers drawn from documents meant for others.

The handlers already identify the caller in every mode with `caller_id()` in `utils.py` (ADR-009, update 03 Nov 2026), but nothing says what a caller is allowed to do. Each mode carries different information:

| `authMode` | Caller ID today | Group information available |
|---|---|---|
| `api-key` | `api-key:{apiKeyId}` | None. Everyone with the key is one caller |
| `cognito` | `authorizer.claims.sub` | `cognito:groups` claim in the ID and access tokens, from Cognito user pool groups |
| `iam` | `identity.userArn` | None. The caller is an IAM principal |
| `oidc` | `authorizer.sub` (our Lambda authorizer's context) | A groups or roles claim in the token, named differently by each identity provider (`groups` for Okta and Entra ID security groups, `roles` for Entra ID app roles). The authorizer passes on only `sub`, `email` and `name` today |

## Decision

### 1. Every caller has a set of groups

A new `caller_groups(event)` in `utils.py`, next to `caller_id()`, returns the caller's groups the same way in every mode:

| `authMode` | Where the groups come from |
|---|---|
| `cognito` | The `cognito:groups` claim |
| `iam`, `api-key` | `principalGroups` in the deployment config: a map from caller ID to groups, for example `{"arn:aws:iam::111122223333:role/ci-deployer": ["admins"]}`. An assumed-role caller is matched on its role ARN, not its session ARN, so the session name doesn't matter. A caller not in the map has no groups |
| `oidc` | The claim named by `oidcGroupsClaim` (default `groups`). The OIDC authorizer reads it from the token and passes it on as a JSON string, because an API Gateway authorizer context holds only strings, numbers and booleans |

Groups are plain names. The platform gives two of them a meaning (section 2); every other group is for use case access (section 3). With `oidc`, a group is whatever the identity provider puts in the claim: a name, or with Entra ID security groups an object ID. App roles (`oidcGroupsClaim: "roles"`) are recommended for Entra ID, because a user in more than 200 groups gets no `groups` claim at all.

**Groups must come from something users can't change themselves.** Cognito groups can only be changed by an administrator. An identity provider that fills the groups claim from a profile field the user can edit, such as a Cognito custom attribute that isn't read-only, would let a user give themselves any group. The configuration guide warns about this.

Group logic stays in this one place, so later work adds sources rather than new rules: FR-91 (several identity providers) adds a groups claim per issuer, FR-31's internal ALB gap (callers behind the internal ALB) reads groups from the ALB's signed header, and FR-111 (callers through a trusted backend or channel) reads them from what the backend states.

### 2. Two platform roles: administrator and reviewer

| Role | Groups that grant it (config, default) | Allowed to |
|---|---|---|
| Administrator | `adminGroups` (`["admins"]`) | Register, change and deregister use cases; see every use case's full settings; manage revocations (section 4); everything a reviewer can do |
| Reviewer | `reviewerGroups` (`["reviewers"]`) | List, read and decide human reviews |
| User: any caller, person, service or backend, that asks use cases | — (every signed-in caller; `userGroups` when set, section 4) | Ask the use cases they're allowed to (section 4); list those use cases; fetch their own async answers; erase their own sessions |

Each handler checks the role itself with a shared helper (`require_role(event, "admin")`, returning `error("Forbidden", 403)`):

| Route | Who |
|---|---|
| `GET /hitl`, `GET /hitl/{reviewId}`, `PUT /hitl/{reviewId}` | Reviewers and administrators |
| `GET /registry`, `GET /registry/{useCaseId}` | Any signed-in caller, but see section 3. Non-administrators get only the fields a client needs (ID, display name, description, runtime); the system prompt, models, thresholds and index names are for administrators |
| `POST /query`, `GET /query/{requestId}`, `DELETE /sessions/{sessionId}` | Any signed-in caller, as today (ownership checks unchanged) |
| `POST`, `PUT`, `DELETE /registry…` | Administrators |
| `PUT`, `GET`, `DELETE /admin/revocations…` | Administrators (section 4) |

The registry stores `createdBy` and `updatedBy` (the caller's ID) on every write, and logs each change with the caller, so every change to a use case, its prompt or its `allowedGroups` can be traced to a person.

Checks live in the Lambdas, not in API Gateway. A Cognito authorizer can't check groups per method, and a Lambda authorizer that did would duplicate the role table for every mode. The Lambdas already read the caller, and the unit tests can cover every route and mode.

**Cognito:** the Security stack creates a user pool group for each name in `adminGroups` and `reviewerGroups`. Administrators add users with `aws cognito-idp admin-add-user-to-group`; the getting-started guide adds the first administrator straight after the first deploy. Groups for use case access (section 3) are made the same way, by hand, because use cases are registered at runtime, not deployed.

### 3. No one decides a review of their own question

`PUT /hitl/{reviewId}` refuses a decision, with `403`, when the review's `userId` is the caller's ID, administrators included. A review with no `userId` is never treated as a match.

The role check in section 2 is the main fix: it stops ordinary users deciding reviews at all. This rule is a second layer against reviewers, and closes two narrower paths:

- **Choosing the question.** Getting an answer escalated is easy: ask something the documents don't cover and the judge scores it low. Without this rule, a reviewer could make an escalation for any question they like and approve their own text against it, putting that text into the knowledge base where they want it. With it, they'd have to wait for someone else to ask a question close enough.
- **Conflict of interest.** A reviewer who asks "am I entitled to 10 days' compassionate leave?" and approves "yes" isn't acting in bad faith, but is the wrong person to decide, and the approved answer is then served to everyone who asks.

The rule doesn't stop a reviewer approving bad text on someone else's review; that's what `reviewedBy` on every correction, and choosing reviewers carefully, are for.

**The cost:** a reviewer's own escalations wait for another reviewer. If a use case has only one reviewer (likelier once FR-48 gives each use case its own), that reviewer's escalations time out after 24 hours. A one-person deployment tests review with a second account, as the system tests already do.

### 4. Use case access: `allowedGroups`

A new registry field, required on every use case:

| Field | Type | Meaning |
|---|---|---|
| `allowedGroups` | list of group names, or `["*"]` | Only callers in at least one of these groups can ask the use case. `["*"]` opens it to every signed-in caller |

**Open only on purpose.** The registry refuses a use case without `allowedGroups`, and a change that removes it, so a use case is never open because someone forgot to restrict it; opening it is something an administrator states. `*` can't be used as a group name or mixed with other groups. Use cases registered before this change have no field and are treated as `["*"]`, so upgrading doesn't break them, and the registry shows them as open so administrators can see and tighten them.

**An ordinary user needs no group.** A user with no groups can ask every `["*"]` use case. Groups other than the role groups exist only to reach restricted use cases, and the role groups open no use case by themselves. Who counts as "signed in" is decided by the identity provider: in `cognito` mode only users an administrator creates (self sign-up is off), but in `oidc` mode possibly everyone in the organisation's directory. The configuration guide tells `oidc` deployers to limit who can sign in to the app in their identity provider (for example Entra ID's "Assignment required"), because `["*"]` use cases are open to everyone it lets in.

**An optional gate on the whole platform: `userGroups`.** Empty by default, which keeps the behaviour above. When set, for example `["genai-users"]`, a caller must be in one of its groups, or in an administrator or reviewer group, to use any route; anyone else gets `403` before a use case is looked up, and `["*"]` then means every caller who passed this gate. It's for deployments where the identity provider doesn't limit who signs in: an `oidc` app whose settings the platform team doesn't control, and especially `iam` mode, where any IAM principal allowed `execute-api:Invoke` on the API counts as signed in, including every role with broad permissions such as AdministratorAccess, in the account and any account the API's resource policy lets in. With `iam`, setting `userGroups` and listing the allowed principals in `principalGroups` is the platform's only way to say who may call it, so the configuration guide recommends it there. A deployment that sets it and forgets to add its users locks out everyone but administrators and reviewers, which fails closed and is easy to see.

The router checks it straight after the registry lookup and before the cache, pre-validation or any model call, and refuses with `403` and no use case details. Because the check is before the cache, a cached answer can never reach a caller who isn't allowed.

The same rule applies everywhere a caller sees use cases:

- `GET /registry` lists only the use cases the caller may ask, so the example chat UI shows only those. Administrators see them all.
- `GET /registry/{useCaseId}` returns `404` for a use case the caller may not ask, so its existence isn't confirmed.

**Administrators aren't let into every use case.** An administrator who needs to ask a restricted use case adds one of its groups to their account, or changes `allowedGroups`. Either is a deliberate act, recorded by `updatedBy` or in the identity provider, and it keeps "can manage the platform" apart from "can read the HR documents". A bypass would add no power an administrator doesn't already have, but it would remove the record of using it.

**Pipelines are checked on every step.** A pipeline's steps are other use cases, so an open pipeline whose first step is the HR-staff-only `hr-assistant` would otherwise let anyone search the HR documents. Before returning `202`, the router reads each step's use case and refuses with `403` unless the caller is allowed on the pipeline and on every step. In effect a pipeline is open only to people allowed on all its steps; its own `allowedGroups` still decides who sees it listed. Checking at query time rather than at registration means a step restricted later is covered too.

### 5. Removing access

Groups come from the token, so a group change reaches a caller on their next token: within an hour with Cognito's one-hour tokens (a mobile or web app renewing tokens silently picks up the change then), plus up to `oidcJwksCacheTtlSeconds` (default 300 seconds) while API Gateway caches the OIDC authorizer's result. `principalGroups` changes take effect on deploy.

Disabling a user in Cognito or the identity provider stops them signing in again, but doesn't end tokens they already hold. API Gateway's Cognito authorizer checks a token's signature and expiry, so signing a user out everywhere (`admin-user-global-sign-out`) isn't assumed to cut off a token already issued; this is to be confirmed on a deployment when FR-110 is built.

**A revocation list removes access at once (FR-110).** A DynamoDB table, keyed on caller ID, holds two kinds of entry:

| Kind | Effect | Use |
|---|---|---|
| Block | Refuses every request until an administrator removes the entry, and closes the caller's open WebSocket connections | A leaver or a compromised account, alongside disabling them in the identity provider |
| Re-sign-in | Refuses tokens issued before the entry's time (the token's `iat`). The user signs in again, or the app renews silently, and gets their current groups. The entry expires on its own once no older token can still be valid | Someone removed from a group must lose that access now |

The shared helper every handler calls first checks the list, with a short cache in each Lambda (up to 60 seconds), and refuses the request if the read fails. `iam` callers have no token issue time, so only Block applies to them. With `api-key`, blocking the key blocks every holder; rotating the key is usually the better tool. Administrators manage entries through `PUT`, `GET` and `DELETE /admin/revocations/{callerId}`, which records who added each one. The OIDC authorizer passes on the token's `iat` for this.

### 6. Turned on for every deployment, with no switch

The gap is rated Critical, so the checks are always on. There's no setting to turn them off, because a switch that defaults to off would stay off.

Upgrading changes behaviour: until someone is added to an administrator group, no one can change use cases, and until someone is added to a reviewer group, no one can decide reviews. Use cases without `allowedGroups` behave as before. The release notes and the deployment guide give the upgrade step (add the existing administrators and reviewers to the groups before or straight after deploying), and the system tests' setup puts the test user in both groups.

### 7. Channels and public clients

The roles and access rules above don't depend on how a caller arrives. What changes by channel is whether the platform knows who the end user is.

| How the user arrives | Who the platform sees today | Fits this design? |
|---|---|---|
| A chat channel (WhatsApp, SMS, Teams, Slack, Amazon Connect chat) through a connector | The connector | No (FR-111) |
| A mobile or web app sending the user's own token to the platform | The user, with their groups | Yes. For customers, once FR-91 keeps customer and staff sign-ins apart |
| A phone call through an IVR (for example Amazon Connect with Lex) | The contact flow's Lambda | No (FR-111) |
| A web app's own server (backend-for-frontend) forwarding the user's token | The user | Yes, as above |
| An app's or web server's backend calling with its own identity | The backend, as one caller for every user | No (FR-111) |

**The client app makes no access decisions.** Every rule in this ADR is enforced by the platform's Lambdas; hiding a use case in a UI controls nothing, because a signed-in user can call the API directly. An app that sends the user's own token must ask the identity provider for a token meant for the platform's API (its audience), not only for the app. A site with its own sign-in can pass its users through today by issuing its own short-lived tokens and being the deployment's OIDC issuer; the platform then reads the user's ID and groups from those tokens like any other. How each route works for a deployer is in [Security](../../security.md#calling-from-another-website-or-app).

**Customers and open use cases.** `["*"]` ("every signed-in caller") is safe only while everyone who can sign in is staff. Once customers can sign in, possibly by signing themselves up, every internal use case marked `["*"]` would be open to them. FR-91 is the fix: each use case names the identity sources it accepts, so an internal use case refuses a customer whatever their groups say, and `allowedGroups` then controls access within an audience (HR staff, patients, premium customers). Until FR-91 is built, customers don't belong in a deployment that serves staff; the release gates already require it before the first external use case.

**Role groups only from the staff identity source.** When FR-91 adds identity sources, `adminGroups` and `reviewerGroups` count only from the sources named for them. A customer identity provider that puts `admins` into a token, by mistake or by a loose rule, must not make that customer an administrator.

**Backends and channels (FR-111).** A backend, chat connector or IVR calls the platform as itself, so every end user is one caller: one budget, one rate limit, shared conversation history and async answers, and no per-user access. FR-111 lets a listed backend state who the end user is, how they were checked and their groups, trusted only from backends named in configuration. `caller_id()` and `caller_groups()` read that statement, so nothing in sections 1 to 6 changes.

**How sure the platform is (FR-112).** A token from an identity provider, an IVR's check of account number and date of birth, and a bare phone number are not equally strong; a phone number can be reassigned or taken over, and a caller ID can be faked. FR-112 lets a use case require a minimum assurance level, so a personal or special-category use case refuses callers identified too weakly.

**Guests.** Every call stays authenticated; there is no anonymous access. A public "ask us anything" widget gets each browser session a short-lived guest token from the deployer's own backend, and the platform treats it as a signed-in caller with no groups, so budgets, history and rate limits apply per session.

**Not for public clients:** `api-key` mode. Anything shipped in a mobile app or web page can be extracted, so the key would be public, and every user would be one caller.

### New configuration

| Field | Type | Default | Scope |
|---|---|---|---|
| `adminGroups` | list of strings | `["admins"]` | Every mode. Created as Cognito groups with `cognito` |
| `oidcGroupsClaim` | string | `"groups"` | `oidc` |
| `principalGroups` | map of caller ID to list of strings | `{}` | `iam` and `api-key` |
| `reviewerGroups` | list of strings | `["reviewers"]` | Every mode. Created as Cognito groups with `cognito` |
| `userGroups` | list of strings | `[]` (anyone signed in) | Every mode. Recommended with `iam` |

Lambdas get them as `ADMIN_GROUPS`, `REVIEWER_GROUPS`, `USER_GROUPS` and `PRINCIPAL_GROUPS` (JSON); the OIDC authorizer gets `OIDC_GROUPS_CLAIM`.

**Update (16 Nov 2026): sections 1, 2, 3 and 6, and the `userGroups` gate from section 4, are built (FR-36).** Use case access (`allowedGroups`, FR-83) and the revocation list (FR-110) aren't yet. Where the build differs from the text above:

- **`DELETE /sessions/{sessionId}` isn't behind `userGroups`.** It erases only the caller's own data, so refusing it protects nothing, and a user removed from the platform keeps their right to erasure.
- **Non-administrators also get `category`, `tags` and `active`** from the registry, alongside the ID, display name, description and runtime: they're for grouping use cases in a UI, and hold nothing an administrator set up in confidence.
- **`principalGroups` also matches the exact caller ID**, so a key may name one role session as well as a role. A role ARN with a path is refused at deploy time, because requests carry the role's name but not its path, so it could never match.
- **Lambda error responses now carry the CORS header**, as successful ones did, so a browser app can read a `403` and say why.
- **The example reviewer UI became an admin console**: a Reviews tab for reviewers and a Use cases tab for administrators, shown by the user's groups, with the API still deciding.
- **Later routes (16 Nov 2026):** `GET /sessions` and `GET /sessions/{sessionId}`, a caller's own conversations, are behind `userGroups` like asking a question; erasing one still isn't. Each session is owned by the caller who started it, and someone else's is `404` on every route (FR-117).

**Update (17 Nov 2026): use case access (section 4) is built (FR-83).** Every section is now built except the revocation list in section 5 (FR-110). Where the build differs from the text above:

- **The router checks access before pre-validation**, not only before the cache, so a refused question doesn't cost a Comprehend call either. It looks the use case up earlier to do so.
- **A pipeline step that's no longer registered isn't refused by the access check.** It's left to fail when the pipeline runs, as before, so the error names the missing step.
- **Administrators list every use case**, including those they may not ask, with its `allowedGroups`, so they can manage it; asking still needs one of its groups. Callers who aren't administrators never see a use case's `allowedGroups`.
- **The CDK use case constructs require `allowedGroups` too**, and the example use cases set `["*"]`.
- **Tools aren't limited per use case yet (FR-115).** Until they are, a tool in the shared Strands container is open to the users of every use case that runs there.

**Update (17 Nov 2026): tools per use case (FR-115).** Use case access would leak through tools: an HR-records tool in the shared Strands container could be used by anyone who can ask any agent there. So each agent in the shared container now names its tools in `allowedTools`, designed to work exactly like `allowedGroups`, so administrators learn one rule:

| Question | `allowedGroups` | `allowedTools` |
|---|---|---|
| Everything, on purpose | `["*"]` | `["*"]`: every tool, including tools added later |
| How many fields | One list | One list |
| Nothing | Not allowed | `[]`: only the knowledge base search |
| Pipelines | Checked on every step | Each step uses its own |
| Removable with `null` | No | No |
| Required on new registrations | Yes | Yes, for an agent in the shared container, including when a change moves one there |
| Use cases registered before it | Open | Every tool, until an administrator sets it |

- **Entries name a source, not a tool:** `"gateway:<target name>"` for every tool of a target of the deployment's AgentCore Gateway, `"mcp:<server name>"` for a server in `mcpServers`. That matches how tools are added, and a tool added to an allowed target is included with no registry change. Naming single tools was rejected: it breaks silently when a target renames a tool, and grows with every tool.
- **One field with prefixes**, not separate `gatewayTargets` and `mcpServers` fields. With two, a use case setting only one would leave the other's meaning unclear (every tool, as for an old record, or none), and `["*"]` would need setting twice. The prefixes are the only prefixed values in the registry; they keep a Gateway target and an MCP server of the same name apart.
- **The registry refuses a name the deployment doesn't have**, read from the Gateway's targets and the `mcpServers` names, so a typo can't silently give an agent nothing. The admin console offers the same list. If the targets can't be listed, names are accepted and a warning logged, so an outage doesn't block administrators. `mcpServers` names must now be unique.
- **The container applies it**, when it builds each agent: a Gateway names each tool `<target>___<tool>`, so it keeps a tool when its target is named. The knowledge base search is the use case's own, so it's always given.
- **Agents in their own Lambda aren't covered**: their tools are in their code. Other runtimes don't use tools, so the field is required only where it applies.

## Consequences

**Positive:**

- The two worst gaps close: a user can't approve their own escalated answer into the knowledge base, and only administrators can change a use case.
- HR, legal and finance use cases can be limited to the people they're for, and neither a cached answer nor a pipeline can carry an answer across that line.
- Access can be removed at once, not only when a token expires.
- One way of getting groups in every mode, so FR-48 (each use case's own reviewers), FR-91 (several identity providers), FR-31's internal ALB gap and FR-111 (backends and channels) build on it instead of each inventing one.

**Negative:**

- Upgrading needs a manual step, or administration and review stop working until someone is added to a group.
- Every new use case must say who may use it, even a company-wide one (`["*"]`).
- Group changes reach signed-in callers on their next token unless an administrator adds a revocation.
- `iam` and `api-key` groups live in deployment config, so changing them needs a deploy. With `api-key`, everyone holding the key shares one set of groups.
- A use case with a single reviewer can't have that reviewer's own escalations decided.
- One more DynamoDB read on every request, for the revocation list (cached briefly per Lambda).
- Behind the `private-alb-waf` internal ALB, callers have no groups until FR-31's internal ALB gap is fixed. They can still ask open use cases, but can't administer, review or ask restricted ones. That fails closed, which is the safe direction.

**Not decided here:**

- **Per-use-case reviewers (FR-48).** Here, every reviewer can see and decide every review. FR-48 adds a `reviewerGroups` field on the use case that narrows both, using the same `caller_groups()`. **Update (16 Nov 2026):** decided that administrators get no bypass there either, for the same reason as `allowedGroups` (section 4): on a use case that sets `reviewerGroups`, an administrator who needs its reviews adds themselves to one of its groups or changes the field, which is recorded. A use case without it falls back to the deployment's `reviewerGroups`, where administrators keep reviewer rights.
- **How identity sources and assurance levels are modelled (FR-91, FR-111, FR-112).** Section 7 sets the constraints they must meet; their design needs its own ADR.
- **Delegated administration (FR-97)**, where a team's own administrators manage only their use cases. It adds an owning group to each use case, checked alongside the administrator role defined here.
- **Checking that a client-supplied `sessionId` belongs to the caller** on `POST /query`. That's an ownership check, not a role, and is tracked separately.

## Alternatives considered

- **IAM policies on the caller instead of groups, for `iam` mode.** API Gateway checks `execute-api:Invoke` per method, so IAM could keep non-administrators off the registry routes. Rejected as the only mechanism: it can't express use case access (the use case is a query parameter, not a path), and it would give one mode a different model from the other three. A deployment can still add such policies on top.
- **A role table in DynamoDB managed through the API.** Changes would be immediate and the same in every mode. Rejected for now: it needs its own administration API and bootstrap, and duplicates what the identity provider already manages for `cognito` and `oidc`, which is where enterprises expect to manage access. The revocation list covers the case that needs immediacy, removing access.
- **Checking roles in a Lambda authorizer for every mode.** Rejected: `cognito` uses the native authorizer, `iam` and `api-key` have no Lambda authorizer, and the use case check needs the registry record, which only the router reads.
- **A setting to turn access control off.** Rejected (section 6).
- **Allowing self-review, but never indexing a self-approved answer.** The asker would get the answer and the knowledge base would stay clean, avoiding the single-reviewer timeout. Rejected: the reviewer would get an answer to their own question that no one else checked.
- **Allowing self-review and logging it.** Rejected: a conflict of interest would be found only after the answer was already being served to others.
- **Administrators bypassing `allowedGroups`.** Rejected (section 4).
- **`allowedGroups` optional, with no list meaning open.** Rejected: forgetting to restrict an HR use case would expose it silently. `["*"]` keeps open use cases, but only when stated.
- **`allowedGroups` required, with no way to open a use case to everyone.** Every use case would name an all-staff group, which must exist and be kept complete, and every existing use case would stop working on upgrade until given one. Rejected in favour of `["*"]`.
- **Leaving who may use the platform entirely to the identity provider**, with no `userGroups`. Rejected: in `iam` mode there's no identity provider to do it, and IAM policies that grant broad permissions let callers in that the platform can't see.
- **Checking a pipeline only on the use case the caller named, with a warning at registration.** Rejected: the warning goes stale when a step is restricted later, and any open pipeline becomes a way round a restricted step.
- **Revocations managed by a script writing to the table.** Rejected: it needs AWS credentials rather than an administrator sign-in, and leaves no record of who acted.
- **Use cases open to guests, with the platform issuing guest identities.** Rejected: it opens a route anyone on the internet can use, against the principle that every call is authenticated. Deployers issue guest tokens from their own backend instead (section 7).
