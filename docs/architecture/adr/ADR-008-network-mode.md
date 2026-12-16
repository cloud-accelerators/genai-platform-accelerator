# ADR-008: Configurable Network Topology (`networkMode`)

**Date:** 15 Sep 2026  
**Status:** Accepted  
**Deciders:** Platform Engineering  
**Requirement:** FR-31 in the [requirements](../../requirements.md)

---

## Context

The Accelerator deploys an API Gateway endpoint that must be reachable only from within the corporate network (Landing Zone VPC). Enterprise deployments vary in how they enforce this:

- Some allow a REGIONAL API Gateway (publicly resolvable, but restricted by resource policy and WAF).
- Some require a fully PRIVATE endpoint (no public DNS entry; only reachable inside the VPC via a VPC endpoint).
- Some require WAF coverage on private endpoints — which AWS does not support directly on private API Gateway.

A single hardcoded topology cannot satisfy all three patterns.

---

## Decision

Introduce a `networkMode` configuration parameter with three values:

| Value | Topology |
|---|---|
| `private` | PRIVATE API Gateway + no WAF + `sourceVpce` resource policy |
| `private-alb-waf` | PRIVATE API Gateway + internal ALB + WAF on ALB + Cognito OIDC at ALB listener |
| `regional-waf` | REGIONAL API Gateway + WAF WebACL on the API stage (no `sourceVpce` resource policy; see the 02 Nov 2026 update under Consequences) |

The two private modes enforce a `StringNotEquals aws:sourceVpce` DENY on the API Gateway resource policy, so those APIs are reachable only through the VPC endpoint. `regional-waf` is reachable from outside the VPC and relies on WAF and the authorizer; deployments that must not be reachable from the internet use a private mode.

```mermaid
flowchart LR
    subgraph rw ["regional-waf (default)"]
        direction TB
        C1["Client (internet or VPC)"]
        W1["AWS WAF\nWebACL on API stage"]
        A1["REGIONAL API Gateway\nCognito / IAM / API key auth"]
        L1["Lambda"]
        C1 --> W1 --> A1 --> L1
    end

    subgraph pv ["private"]
        direction TB
        C2["Client (VPC)"]
        V2["execute-api VPC Endpoint"]
        A2["PRIVATE API Gateway\nsourceVpce resource policy"]
        L2["Lambda"]
        C2 --> V2 --> A2 --> L2
    end

    subgraph pw ["private-alb-waf"]
        direction TB
        C3["Client (VPC)"]
        W3["AWS WAF\non ALB"]
        B3["Internal ALB\nCognito OIDC auth"]
        V3["execute-api VPC Endpoint"]
        A3["PRIVATE API Gateway"]
        L3["Lambda"]
        C3 --> W3 --> B3 --> V3 --> A3 --> L3
    end
```

### Why a three-way enum rather than separate boolean flags

Booleans like `enableWaf: true` and `privateEndpoint: true` produce four combinations, one of which (PRIVATE + WAF directly on API GW) is impossible on AWS. An enum prevents that invalid state from being expressed.

### `private-alb-waf` architecture

AWS does not allow WAF to be associated with private API Gateway endpoints. To achieve WAF coverage on a fully private deployment, an internal Application Load Balancer is placed in front of the API:

```
Client (in VPC)
  → Internal ALB  [WAF enforced here]
      → Cognito OIDC authentication (AuthenticateCognitoAction)
          → Lambda target groups (router / registry / hitl)
              → Private API Gateway (via VPC endpoint)
```

Benefits of this pattern over attaching WAF to API GW directly:
- WAF is supported on ALB in all endpoint types.
- Cognito authentication is offloaded to the ALB listener — tokens are validated before Lambda is invoked.
- A single WAF WebACL protects all three API paths without per-resource configuration.

Costs:
- Additional ALB hourly charge (~$16–25/month depending on region and traffic).
- ACM certificate required (`albCertificateArn` in config).
- Cognito hosted domain required (auto-created for new pools; supply `cognitoUserPoolDomainPrefix` for existing pools).
- ALB DNS name is the client entry point, not the API Gateway URL.

### `regional-waf` as the default

`regional-waf` is the default because it requires no ALB and no certificate, making it the lowest-friction starting point. Landing Zone security teams that require a fully private endpoint can switch to `private` or `private-alb-waf` by changing one line in `env.<env>.json`.

---

## Consequences

- `security.ts` conditionally sets `EndpointType.REGIONAL` or `EndpointType.PRIVATE` and conditionally creates a `CfnWebACLAssociation` only for `regional-waf`.
- **Update (30 Sep 2026):** the REST API, its WAF association and the authorizer moved from `security.ts` into the `AcceleratorApi` construct (`src/infra/lib/constructs/accelerator-api.ts`), which `orchestration.ts` creates. API routes integrate with Orchestration's Lambdas, so keeping the API in Security made the two stacks depend on each other and `cdk synth` failed. Security still owns Cognito, the WAF ACL and the Cognito domain. The endpoint-type and WAF-association logic described above is unchanged.
- `security.ts` conditionally creates a Cognito hosted domain (or references an existing one via `cognitoUserPoolDomainPrefix`) for `private-alb-waf`, and exports it as `cognitoDomain` on `SecurityOutputs`.
- `orchestration.ts` conditionally creates the internal ALB, WAF association, ALB Cognito client, Lambda target groups, and HTTPS listener only when `networkMode === "private-alb-waf"`.
- The API Gateway resource policy (DENY non-VPC + ALLOW all) applies to the two private modes only.
- **Update (02 Nov 2026):** `regional-waf` no longer has the `sourceVpce` resource policy. The first dev deploy showed that it made the default mode unreachable: requests from outside the VPC were denied by the policy, and a REGIONAL API can't be called through an execute-api VPC endpoint, so requests from inside the VPC couldn't satisfy it either. `regional-waf` is now a public endpoint protected by the WAF WebACL and the authorizer (Cognito with MFA by default), which matches its description as the lowest-friction mode. The Context's requirement that the API be reachable only from the corporate network is met by `private` and `private-alb-waf`.
- **Update (03 Nov 2026):** the WebSocket API (async result push, ADR-014) is only created with `regional-waf`. API Gateway can't make a WebSocket API private and AWS WAF can't be attached to one, so in `private` and `private-alb-waf` it would have been the one internet-facing endpoint of an otherwise private deployment, with no WAF. Clients of private deployments poll `GET /query/{requestId}` through the private REST API instead.
- **Update (03 Nov 2026):** the execute-api VPC endpoint has private DNS only in the private modes. Private DNS makes every `*.execute-api` address in the VPC resolve to the endpoint, which only serves private APIs, so in `regional-waf` the Lambdas' calls to the public WebSocket API's `@connections` endpoint were refused with `403` and no result was ever pushed. `regional-waf` doesn't use the endpoint for its REST API, so private DNS is off there and those calls go out through the NAT.
- **Update (09 Nov 2026):** `regional-waf` no longer creates the execute-api VPC endpoint at all, since nothing there uses it ([ADR-021](ADR-021-service-network.md)). The private modes still create it, with private DNS.
- **Update (09 Nov 2026):** the internal ALB forwards to the Lambdas directly, and they read the caller only from API Gateway requests, so every user signed in at the ALB counts as one caller. Tracked as a gap in FR-31 in the [requirements](../../requirements.md), which is Partial until it's fixed.
- Switching `networkMode` is a destructive CDK change (API Gateway endpoint type cannot be updated in-place). Plan for stack replacement or blue/green if changing mode on a live deployment.
