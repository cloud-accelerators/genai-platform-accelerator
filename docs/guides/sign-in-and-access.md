# Sign-in and Access

How callers sign in to the API, which the deployment's `authMode` decides, and what each may do once signed in: the platform's roles, and each use case's `allowedGroups`. This guide helps you choose a mode and set up access. Every field is in the configuration reference ([Auth mode](../configuration.md#auth-mode)); how to add people to groups is in [Managing users](../runbooks/managing-users.md).

---

## Which mode to choose

| Scenario | `authMode` | Why |
|---|---|---|
| An outside partner's system with no AWS credentials | `api-key` | The simplest to hand over, but everyone using a key is one caller, with one budget and shared sessions |
| Another AWS workload calling the API: a Lambda, an ECS service or a CI pipeline | `iam` | Requests are signed with the workload's IAM role, so there's no secret to store or rotate. Any principal allowed to invoke the API counts as signed in, including roles with broad permissions such as AdministratorAccess, so also set `userGroups` and list the allowed roles in `principalGroups` |
| Staff or customers signing in to a web app, with no identity provider to reuse | `cognito` | The stacks create the user pool, and the example frontends work with it |
| Staff who already sign in with Entra ID, Okta, Auth0, Ping or Keycloak, including SAML providers through their OIDC endpoint | `oidc` | Users keep one sign-in, and the identity provider stays where accounts are managed |

**SAML enterprises:** SAML is not used directly for API authentication — use `authMode=oidc` instead. Every major SAML identity provider (Okta, Entra ID, Ping, Keycloak) also exposes an OIDC endpoint; the OIDC authorizer validates those tokens without any SAML assertions reaching the Accelerator.

Which caller each mode identifies, and the details that matter, such as session names in `iam` mode, are in [Who counts as one caller](../security.md#who-counts-as-one-caller). See [ADR-009](../architecture/adr/ADR-009-pluggable-auth.md) for full rationale.

## One mode for the whole deployment

Every route on the API uses the same sign-in method, and the `oidc` authorizer trusts one issuer, so one deployment can't take browser users through Cognito and AWS workloads through IAM signing at the same time. The internal ALB of `private-alb-waf` is the only exception (below). If you need two kinds of caller:

- **Use `oidc` for both**, if your identity provider can issue tokens to services as well as people (client credentials, supported by Entra ID, Okta, Auth0 and Keycloak). Each service is then its own caller, and can be given groups like a person.
- **Have one backend call for the others**: for example a web server that signs requests with its IAM role. Every user of that backend then counts as one caller (see [Who counts as one caller](../security.md#who-counts-as-one-caller)).
- **Run two deployments**, each with its own `appName` and `authMode`. They share nothing: not the use cases, documents, budgets or review queue.

## What each mode supports

| `authMode` value | How callers sign in | WebSocket `$connect` | When to use |
|---|---|---|---|
| `api-key` | API Gateway API keys, with usage plans | No WebSocket API: an API key identifies no individual user, so clients poll | Partner systems calling the API with no AWS credentials |
| `cognito` | A Cognito ID token, checked by API Gateway's Cognito authorizer | The same Cognito ID token, in the `token` query parameter | People signing in, where there's no identity provider to reuse |
| `iam` | Requests signed with AWS credentials (SigV4) | A signed connection request | Other AWS workloads: Lambdas, ECS services, CI pipelines |
| `oidc` | A token from your identity provider, checked by a Lambda authorizer against the provider's signing keys | The same token, in the `token` query parameter | An identity provider you already have: Okta, Entra ID, Auth0, Ping, Keycloak. **Requires Docker at deploy time.** |

The Lambdas use the caller's identity for per-user token budgets, conversation sessions, session deletion and WebSocket connection ownership, and the caller's groups for [roles and access](#roles-and-access), so what a mode can identify decides what works:

| | `api-key` | `cognito` | `iam` | `oidc` |
|---|---|---|---|---|
| Browser UIs on the Cognito hosted sign-in page | No | Yes | No | No |
| Each caller identified (own budget, own sessions) | No: everyone holding the key is one caller | Yes, per user | Yes, per IAM user or role session: callers on one role with different session names are different callers | Yes, per user |
| WebSocket push (with `regional-waf`) | No: clients poll `GET /query/{requestId}` | Yes | Yes | Yes |
| Where the caller's groups come from | `principalGroups` in the config, one set for everyone holding the key | Cognito user pool groups | `principalGroups` in the config | The token claim named by `oidcGroupsClaim` |

**With `networkMode: "private-alb-waf"`**, browser users sign in with Cognito at the internal ALB, whatever `authMode` is, and the ALB calls the Lambdas directly. They aren't yet identified individually: every user who comes through the ALB counts as one caller, sharing sessions and budgets. `authMode` still applies to callers that reach the private API Gateway through its VPC endpoint.

## Browser UIs in `cognito` mode

Browser UIs sign users in on the Cognito hosted sign-in page, at the Security stack's `CognitoHostedUiDomain`. Each UI has its own app client on the user pool, holding the addresses Cognito may send a signed-in user back to. The platform doesn't list them: whoever builds a UI creates its app client, in their own stack or the console, and the REST API and WebSocket `$connect` accept an ID token from any app client of the pool. Adding a UI needs no platform setting or redeploy. The example frontends' app client is in the optional ExampleFrontends stack ([Example frontends](example-frontends.md)). The platform's own app client, the `UserPoolClientId` output, is for programs that sign in with a password (SRP), such as the system tests, and has no sign-in page.

---

## Roles and access

Who may change use cases and decide reviews, who may ask each use case, and optionally who may use the platform at all ([ADR-023](../architecture/adr/ADR-023-roles-and-use-case-access.md)). The checks are always on; there's no setting to turn them off.

Access works at two levels. The platform has three roles, given by the groups in `adminGroups`, `reviewerGroups` and `userGroups` ([the settings](../configuration.md#roles-and-access)):

| Role | Who | Allowed to |
|---|---|---|
| Administrator | Members of `adminGroups` | Register, change and deregister use cases, and see every use case with its full settings. Everything a reviewer can do |
| Reviewer | Members of `reviewerGroups` | List, read and decide human reviews, but never a review of their own question; administrators can't either |
| User | Any caller, person, service or backend, that asks use cases: every signed-in caller, or only members of `userGroups` when it's set | Ask the use cases open to them, list those use cases (without their prompts, models or index names), fetch their own async answers, and list, reopen and erase their own conversations |

Each use case then says who may ask it, in its `allowedGroups`: `["*"]` for every user, or the groups whose members may ask it, such as `["hr-staff"]`. It's set when the use case is registered, and required, so a use case is open only when an administrator says so ([use case fields](../api-reference.md#use-case-registry)). A user outside those groups doesn't see the use case listed, gets `404` fetching it and `403` asking it, before any work is done on the question, so not even a cached answer reaches them. A pipeline also needs the caller to be allowed on every step.

Roles don't stack, except that an administrator can do everything a reviewer can. In particular, **an administrator isn't let into every use case**: to ask one limited to `hr-staff`, they add themselves to `hr-staff`, which leaves a record, or change its `allowedGroups`. Groups for use cases are made like the role groups: in Cognito by hand ([managing users](../runbooks/managing-users.md#groups-for-use-case-access)), or in your identity provider.

No group name may be `*`, which is kept for use cases open to every signed-in caller.

**Groups must come from something users can't change.** Cognito groups can only be changed by an administrator. With `oidc`, check that your identity provider fills the groups claim from groups or app roles that administrators assign, not from a profile field users can edit.

**With `oidc`, limit who can sign in to the app in your identity provider**, for example Entra ID's "Assignment required" setting. Every signed-in caller is a user and can ask every use case open to `["*"]`, so anyone your identity provider lets in can use them; if you can't change that setting, set `userGroups`.

**Group changes take effect on the user's next token**, within an hour with Cognito: sign out and in again to pick one up at once. `principalGroups` changes take effect when the Orchestration stack is deployed.

[Managing users](../runbooks/managing-users.md#roles-administrators-and-reviewers) shows how to add someone to a group.

---

**Next:** set `authMode` and the group fields in `env.<env>.json` ([configuration reference](../configuration.md#auth-mode)), deploy ([deployment guide](deployment.md)), then add your users ([your users](deployment.md#your-users)).
