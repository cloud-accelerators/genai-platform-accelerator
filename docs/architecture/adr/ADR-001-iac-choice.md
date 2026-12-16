# ADR-001: Infrastructure as Code — AWS CDK (TypeScript)

**Date:** 15 Sep 2026  
**Status:** Accepted  
**Deciders:** Platform Engineering

---

## Context

We needed to choose an IaC tool for the Accelerator. The main candidates were:
- AWS CDK (TypeScript or Python)
- AWS SAM
- Terraform

## Decision

Use **AWS CDK in TypeScript**.

## Reasons

1. **Type safety across the stack boundary.** CDK's TypeScript types let us pass
   construct outputs (bucket ARNs, table names, IAM roles) between stacks with
   compile-time checking. A typo in a cross-stack reference fails at `cdk synth`,
   not at 3am during deployment.

2. **L2 constructs reduce boilerplate.** Most security defaults (encryption,
   public access blocks, least-privilege IAM) are baked into L2 constructs.
   A secure S3 bucket is 5 lines, not 40.

3. **Same language as the test suite.** CDK integration tests (using
   `aws-cdk-lib/assertions`) run in the same Jest test environment as the rest
   of the infra code. No context switching.

4. **SAM** is excellent for Lambda-only workloads but lacks first-class support
   for OpenSearch Serverless, AppConfig, and Bedrock Guardrails. We'd end up
   with SAM + raw CloudFormation for those services.

5. **Terraform** is the better choice if the team is managing multi-cloud
   infrastructure or already has a Terraform estate. For an AWS-native stack,
   CDK's native constructs for every service we use is faster to iterate on.

## Trade-offs

- TypeScript CDK requires Node.js in CI and on developer machines.
- CDK version upgrades can introduce construct breaking changes — pin versions
  in `package.json` and upgrade deliberately.
- CDK generates verbose CloudFormation. Use `cdk diff` before every deploy.

## Alternatives Considered

| Option | Why not chosen |
|--------|---------------|
| CDK (Python) | TypeScript provides better IDE support and type inference for CDK constructs |
| SAM | Too narrow for a full multi-service platform |
| Terraform | No native Bedrock Guardrail or AppConfig L1 providers at time of writing |
