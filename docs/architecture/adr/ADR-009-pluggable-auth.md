# ADR-009: Pluggable API Authentication (`authMode`)

**Date:** 15 Sep 2026  
**Status:** Accepted  
**Deciders:** Platform Engineering  
**Requirement:** FR-30 in the [requirements](../../requirements.md)

---

## Context

The original Accelerator hardcoded Cognito JWT as the only authentication mechanism for the API Gateway. Enterprise Landing Zone deployments often already have an identity provider (Okta, Azure Entra ID, Ping Identity, Keycloak) and do not want to operate a separate Cognito User Pool alongside it. Machine-to-machine integrations (CI/CD pipelines, downstream services) also require different auth patterns to user-facing flows.

---

## Decision

Introduce an `authMode` configuration parameter that selects the API Gateway authorizer at deploy time:

| `authMode` | Authorizer type | Best for |
|---|---|---|
| `api-key` | API Gateway usage plans + API keys | Partner integrations, simple M2M without AWS credentials |
| `cognito` (default) | Native `CognitoUserPoolsAuthorizer` | New deployments with no existing IdP |
| `iam` | API Gateway IAM auth (SigV4) | AWS-native M2M — other Lambdas, ECS, Step Functions, CI pipelines |
| `oidc` | Lambda `TokenAuthorizer` validating any OIDC-compliant JWT | Enterprises with Okta / Entra ID / Auth0 / Ping already in place |

All four modes are wired at the API Gateway method level. The application Lambda handlers are unaffected — they remain identical regardless of auth mode.

```mermaid
flowchart TB
    Config{authMode}

    subgraph cog ["cognito (default)"]
        CogAuth["CognitoUserPoolsAuthorizer\nCognito User Pool JWT"]
    end

    subgraph oidc ["oidc"]
        OIDCAuth["Lambda TokenAuthorizer\noidc-authorizer\nRS256/ES256 · any OIDC-compliant IdP\nJWKS cached 300 s"]
    end

    subgraph iam ["iam"]
        IAMAuth["API Gateway IAM auth\nSigV4 signed requests"]
    end

    subgraph apikey ["api-key"]
        KeyAuth["Usage plans + API keys\nexported as CloudFormation output"]
    end

    Config -->|"new deployment\nno existing IdP"| cog
    Config -->|"Okta · Entra ID\nAuth0 · Ping"| oidc
    Config -->|"Lambda · ECS\nStep Functions · CI pipelines"| iam
    Config -->|"partner integrations\nsimple M2M"| apikey

    Lambda["Lambda handlers\nunchanged regardless of authMode\nclaims forwarded via requestContext.authorizer"]
    cog & oidc & iam & apikey --> Lambda
```

---

## OIDC Lambda Authorizer

The `oidc` mode deploys `services/oidc-authorizer` as a Lambda `TokenAuthorizer`. Key properties:

- Uses **PyJWT** with the `cryptography` extra for RS256/ES256 JWT signature verification
- Fetches the issuer's JWKS endpoint (`{oidcIssuerUrl}/.well-known/jwks.json`) to obtain public keys
- JWKS keys are cached in Lambda memory across warm invocations — the JWKS endpoint is called only on cold starts or cache expiry (`oidcJwksCacheTtlSeconds`, default 300s)
- API Gateway caches the authorizer result for the same TTL, so the Lambda is not invoked on every request
- On invalid/expired tokens, the authorizer raises `Exception("Unauthorized")` — API GW returns 401
- Forwards `sub`, `email`, and `name` claims to downstream Lambdas via `event.requestContext.authorizer`

**Docker required:** PyJWT is not in the Lambda Python 3.12 runtime. CDK bundles it at deploy time using the Python 3.12 bundling image. `docker` must be available during `cdk deploy` when `authMode=oidc`.

**The authorizer Lambda is not placed in the VPC** — it is invoked by API Gateway infrastructure and needs outbound internet access to reach the OIDC issuer's JWKS endpoint. The Landing Zone's NAT gateway is not involved.

**Update (12 Nov 2026):** the authorizer no longer assumes the keys are at `{oidcIssuerUrl}/.well-known/jwks.json`. Only Cognito and Auth0 publish them there; Entra ID (`…/discovery/v2.0/keys`), Okta (`…/v1/keys`) and Google (`googleapis.com/oauth2/v3/certs`) don't, so `oidc` mode refused every token from them. It also stripped the trailing slash from the issuer, which Auth0's tokens carry, so their issuer check failed. On a cold start it now reads the issuer's discovery document (`{oidcIssuerUrl}/.well-known/openid-configuration`), takes the key location from its `jwks_uri` and checks tokens against its `issuer` exactly; a discovery document whose issuer differs from `oidcIssuerUrl` by more than a trailing slash refuses every token and logs why. The keys are now cached for `oidcJwksCacheTtlSeconds`, which until now set only API Gateway's cache.

---

## SAML enterprises

SAML as a protocol is not used directly for API authentication — SAML assertions are browser-redirect flows designed for web SSO, not for securing REST APIs. The correct path for a SAML enterprise is `authMode=oidc`: Okta, Entra ID, Ping, Keycloak, and Auth0 all expose an OIDC/OAuth2 endpoint alongside their SAML SP functionality. The Accelerator's OIDC authorizer validates those JWTs; SAML assertions never reach it.

Cognito SAML federation (Cognito as a SAML SP, Cognito then issues a JWT) would also work with `authMode=cognito`, but the Accelerator's CDK does not wire this up. Use `oidc` mode instead — it is simpler and has no Cognito dependency.

---

## Why a single enum rather than separate feature flags

Separate booleans (`enableWaf`, `privateEndpoint`, `useOidc`) produce combinations that are invalid on AWS (e.g. PRIVATE endpoint + WAF directly, or IAM auth + Cognito authorizer). An enum encodes only the valid deployment topologies, making misconfiguration impossible.

---

## Consequences

- `security.ts` conditionally creates the authorizer based on `authMode` and exports `authorizationType`, `authorizer?`, and `apiKeyRequired` on `SecurityOutputs`
- `orchestration.ts` applies these exported values uniformly to all protected API Gateway routes via a single `authOpts` object — no per-route auth logic
- **Update (30 Sep 2026):** the REST API, its WAF association and the authorizer moved from `security.ts` into the `AcceleratorApi` construct (`src/infra/lib/constructs/accelerator-api.ts`), which `orchestration.ts` creates. API routes integrate with Orchestration's Lambdas, so keeping the API in Security made the two stacks depend on each other and `cdk synth` failed. Security still owns Cognito, the WAF ACL and the Cognito domain. The construct exposes the auth settings as `methodOptions`, which replaces `authorizationType` / `authorizer` / `apiKeyRequired` on `SecurityOutputs`; every route uses it.
- The `cognito` Cognito User Pool is always created regardless of `authMode` (it may be needed for ALB OIDC auth in `private-alb-waf` mode)
- For `api-key` mode, the API key ID is exported as a CloudFormation output. The key value is retrieved post-deploy via `aws apigateway get-api-key --api-key {id} --include-value`
- **Update (03 Nov 2026):** each mode puts the caller's identity in a different place in `requestContext` (`authorizer.claims.sub` for `cognito`, `authorizer.sub` for the `oidc` Lambda authorizer, `identity.userArn` for `iam`, `identity.apiKeyId` for `api-key`), but the Lambdas read only the Cognito one, so in `oidc` and `iam` modes every caller was `anonymous`: one shared token budget, shared conversation history and shared sessions. `caller_id()` in `utils.py` now reads whichever is present and every handler uses it. The WebSocket API's `$connect` uses the same sign-in as the REST API (ADR-014).
- **Update (03 Nov 2026):** browser UIs sign in through the Cognito hosted sign-in page. With `frontendUrls` set (`cognito` mode only), the Security stack creates the Cognito domain and gives the app client the authorization code flow with those addresses as callback and sign-out URLs; without it the client keeps CDK's defaults. The REST API's CORS settings allow `PUT` and `DELETE` and cover API Gateway's own error responses, so a browser can call every route. See [Example frontends](../../guides/example-frontends.md).
- **Update (25 Nov 2026):** the platform no longer lists browser UIs, and `frontendUrls` is removed. It put the example frontends' addresses in the platform's configuration and on its own app client, so every UI another team built would have needed a platform setting and a Security deploy, as the `exampleGateway` setting once mixed an example into the platform. Each browser UI now has an app client of its own on the user pool, created by whoever builds it; the example frontends' is in a new optional ExampleFrontends stack (dev and test, `cognito` mode only). The Security stack creates the Cognito domain whenever `authMode` is `cognito`, since a pool has one domain and every browser UI needs it (with an existing pool, `cognitoUserPoolDomainPrefix` names its domain). The platform's own app client has no sign-in page or callback URLs: it's for programs that sign in with SRP, such as the system tests. The WebSocket `$connect` authorizer, which in `cognito` mode accepted only that client's tokens, now accepts an ID token from any of the pool's app clients (`token_use` `id`, the pool as issuer), as the REST API's Cognito authorizer already did. `oidc` mode is unchanged: a UI's registration lives in the customer's identity provider, and `oidcAudience` still names the one audience accepted.
- Switching `authMode` on a live deployment is non-destructive to the API Gateway itself but will break existing clients until they adopt the new auth mechanism — plan a migration window
