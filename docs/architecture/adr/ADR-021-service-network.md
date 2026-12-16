# ADR-021: Conditional VPC Endpoints and a Public Service Network

**Date:** 06 Nov 2026  
**Status:** Accepted  
**Deciders:** Platform Engineering  
**Requirement:** FR-40 in the [requirements](../../requirements.md)

---

## Context

Foundation looks up an existing VPC and creates, whatever the configuration, gateway endpoints for S3 and DynamoDB and five interface endpoints: Bedrock Runtime, API Gateway (`execute-api`), Rekognition, Comprehend and Textract, plus OpenSearch Serverless when it's the backend. Each interface endpoint costs about $15/month in two Availability Zones, so the five cost about $73/month before any traffic. That's the largest fixed cost of a dev deployment.

Several are often unused:

- Rekognition is called only by pre-validation's image check, which no request can reach yet: `POST /query` has no image field (FR-81). Comprehend is called only by pre-validation and PII scrubbing, which can both be off.
- `execute-api` is needed only when the REST API is private (`private`, `private-alb-waf`); in `regional-waf` it's unused.

The Orchestration Lambdas, and the agent Lambdas of `strands` use cases, run in the VPC's private subnets with a shared security group. That has two further costs:

- Lambda creates network interfaces in the subnets, and releasing them makes a failed Orchestration deploy or a stack deletion wait 10–40 minutes.
- The private subnets need a NAT or other egress, because many services the Lambdas call have no endpoint here: AppConfig, SNS, Step Functions, S3 Vectors, AgentCore, and the Knowledge Base and Prompt Management APIs.

For a `regional-waf` deployment, the VPC buys little: the API is public behind AWS WAF, and most service calls already leave through the NAT. The Knowledge and Observability Lambdas, and the AgentCore Runtime, already run outside the VPC.

## Decision

### Part A — create interface endpoints only when they're used

| Endpoint | Created when |
|---|---|
| Bedrock Runtime | Always, while the Lambdas are in the VPC |
| Comprehend | `enablePreValidation` or `enablePiiScrubbing` is on |
| `execute-api` | `networkMode` is `private` or `private-alb-waf` |
| OpenSearch Serverless | Unchanged: when it's the backend |
| Rekognition | Image input is on (FR-81); until it's built, never |
| Textract | Always, while the Lambdas are in the VPC (ingestion extracts text from PDFs) |

The S3 and DynamoDB gateway endpoints stay, since they're free.

### Part B — a `serviceNetwork` setting

A new setting, `serviceNetwork: "vpc" | "public"`, defaults to `"vpc"`, today's behaviour.

With `"public"`:

- the Lambdas run outside any VPC, with no security group and no network interfaces
- no VPC is looked up and no endpoints are created, so `vpcId` and the subnet settings become optional
- the VPC Lambda defaults become the plain Lambda defaults.

`"public"` is outbound only: it changes how the Lambdas reach AWS services, not how clients reach the API. The API keeps AWS WAF and its auth mode, exactly as in `regional-waf`.

Synth refuses `"public"` with combinations that need a VPC:

- `networkMode` `private` or `private-alb-waf`, whose API is reachable only inside the VPC
- the `opensearch` backend, whose collection is reachable only through its VPC endpoint.

### Switching an existing deployment

Moving a live deployment from `"vpc"` to `"public"` removes the security group that Foundation exports to Orchestration. A CloudFormation export can't be removed while it's imported, so deploy Orchestration (and UseCases) first, which stops importing it, then Foundation. The configuration docs and the deploy-failures runbook will say so.

## Consequences

**Positive:**

- Every `regional-waf` deployment saves about $30/month from Part A alone (Rekognition and `execute-api`), and one with pre-validation and PII scrubbing off about $45/month (Comprehend too), and with `"public"`, all about $73/month of endpoints and the NAT.
- With `"public"`, deploys and deletions no longer wait for Lambda to release network interfaces.
- Production keeps today's network design by default.

**Negative:**

- With `"public"`, Lambda traffic to AWS services goes over AWS's public endpoints instead of through the VPC. It's still TLS and IAM-signed, but an organisation whose policy requires traffic to stay in its VPC must keep `"vpc"`.
- Two network shapes to test. CDK tests cover both, and the smoke test runs against whichever is deployed.
- Part A ties endpoint creation to feature flags: turning on pre-validation later creates its endpoints in the same deploy, which is what's wanted, but makes that deploy slower.

**Not decided here:**

- A deployment with no internet egress at all, with endpoints for every service used, is FR-75. It's the opposite trade-off to this ADR, and would be a separate option.

## Updates

- **Update (09 Nov 2026):** Part A is built. Comprehend's endpoint follows the CDK settings at deploy time: if pre-validation is off then and later turned on through AppConfig, its Comprehend calls leave through the NAT until a deploy with it on. Part B isn't built yet, so the status stays Proposed.
- **Update (09 Nov 2026):** Part B is built, so the status is Accepted. The checks run at synth, in `serviceNetwork()` in `config.ts`. With `"vpc"` the templates are unchanged. The steps for switching a live deployment are in [Choosing a Network Setup](../../guides/choosing-a-network.md#switching-an-existing-deployment).
- **Amendment (09 Nov 2026):** `"vpc"` now covers every Lambda in every stack and the AgentCore Runtime, not just the Orchestration and UseCases Lambdas (FR-101). The Knowledge Lambdas read document chunks, questions and answers, and the private modes are chosen to keep that traffic off public endpoints, so leaving them out undercut the setting. The authorizers stay outside the VPC: they handle only tokens and fetch the identity provider's signing keys from the internet (ADR-009). The Knowledge and Observability stacks now import the security group too, so switching from `"vpc"` to `"public"` deploys four stacks before Foundation. It also lets `inbound-rag` and `feedback-loop` reach an OpenSearch Serverless collection, which accepts traffic only through its VPC endpoint.
- **Amendment (09 Nov 2026):** a new setting, `agentcoreInVpc` (default `true`), can keep the AgentCore Runtime on the public network while the Lambdas stay in the VPC (FR-102). It's an exception to this ADR's choice not to give each resource its own network setting, made because the Runtime has constraints the Lambdas don't: AgentCore accepts only some Availability Zones in each Region, it can hold the security group for up to 8 hours after a teardown, and an agent whose tools are on the internet gains little from the VPC. It applies to the whole deployment, since there's one shared Runtime; letting each use case choose is FR-103, not built.
- **Amendment (10 Nov 2026):** the AgentCore Runtime now has its own security group instead of sharing the Lambdas'. AgentCore can hold its network interfaces for up to 8 hours after the runtime is deleted or leaves the VPC, so sharing made a teardown, or a switch to `"public"`, wait for them, and a group left behind blocked the next `"vpc"` deploy with the same `appName`. Foundation creates the new group with `"vpc"` whatever `agentcoreInVpc` says, so changing that setting still deploys only Orchestration. CloudFormation names it, and the stack keeps it when it's deleted, so it blocks neither. The teardown script deletes it once AgentCore releases it, and the network system tests flag one left behind. The interface endpoints keep the Lambdas' group, with a rule that admits the AgentCore group on port 443.
- **Amendment (02 Dec 2026):** the default is now `"public"`. It's the cheapest choice, needs no VPC for a first deployment, and is the network dev runs and the system tests check; `"vpc"` is set explicitly where it's needed. Synth tells a deployment with a private network mode or OpenSearch Serverless, and no `serviceNetwork`, to set `"vpc"`.

## Alternatives considered

- **Remove the VPC entirely.** Rejected: organisations that require private networking, and the private network modes and OpenSearch Serverless, need it.
- **Make every endpoint optional with its own setting.** Rejected: more settings to get wrong, when each endpoint's need already follows from settings that exist.
- **Name the setting `lambdaNetwork`, `useVpc`, `egressMode` or `serviceAccess`.** Considered and rejected on 04 Nov 2026 in favour of `serviceNetwork`, which says what it controls: the network the platform's services run in.
