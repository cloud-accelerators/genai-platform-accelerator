import * as cdk from "aws-cdk-lib";
import * as iam from "aws-cdk-lib/aws-iam";
import * as lambda from "aws-cdk-lib/aws-lambda";
import { Construct } from "constructs";
import { partitionOf } from "./partition";
import { ResourceNames } from "./names";

/**
 * The alias of the KMS key that signs the caller assertion (ADR-025), which
 * the Security stack creates. Lambdas name the key by it, in CALLER_ASSERTION_KEY,
 * so a tool in another stack needs nothing exported from Security.
 */
export function callerAssertionKeyAlias(names: ResourceNames): string {
  return `alias/${names.name("caller-assertion")}`;
}

/**
 * The environment a Lambda tool needs to check the caller assertion with
 * `verified_caller()`: the key's alias and the issuer (the app name).
 */
export function callerAssertionToolEnv(names: ResourceNames): Record<string, string> {
  return {
    CALLER_ASSERTION_KEY: callerAssertionKeyAlias(names),
    RESOURCE_PREFIX:      names.prefix,
  };
}

/**
 * Lets a Lambda tool check caller assertions: `kms:Verify` on any key in the
 * account, but only when it's called through the caller assertion key's alias,
 * so the tool can't use another key and needs no reference to this one.
 */
export function callerAssertionVerifyStatement(scope: Construct, names: ResourceNames): iam.PolicyStatement {
  const stack = cdk.Stack.of(scope);
  return new iam.PolicyStatement({
    sid: "VerifyCallerAssertion",
    actions: ["kms:Verify"],
    resources: [`arn:${partitionOf(stack)}:kms:${stack.region}:${stack.account}:key/*`],
    conditions: { StringEquals: { "kms:RequestAlias": callerAssertionKeyAlias(names) } },
  });
}

/** The name, after the app name, of agent-dispatcher's role, which signs the caller assertion. */
export const AGENT_DISPATCHER_SIGNER = "agent-dispatcher-signer";
/** The name, after the app name, of the pipeline executor's role, which signs the caller assertion. */
export const PIPELINE_EXECUTOR_SIGNER = "pipeline-executor-signer";

/**
 * Gives a signer Lambda's role a fixed name, so the key's policy, in the
 * Security stack, can name it without depending on the Orchestration stack.
 */
export function nameSignerRole(fn: lambda.Function, names: ResourceNames, signer: string): void {
  (fn.role!.node.defaultChild as iam.CfnRole).roleName = names.name(signer);
}

/**
 * Denies signing a caller assertion to everyone but the two signer roles,
 * whatever their own permissions allow, an administrator's included. It denies
 * only `kms:Sign`, so administrators can still manage the key, and could
 * change this policy.
 */
export function onlySignersCanSignStatement(scope: Construct, names: ResourceNames): iam.PolicyStatement {
  const stack = cdk.Stack.of(scope);
  return new iam.PolicyStatement({
    sid: "OnlySignersCanSign",
    effect: iam.Effect.DENY,
    principals: [new iam.AnyPrincipal()],
    actions: ["kms:Sign"],
    resources: ["*"],
    conditions: { ArnNotEquals: { "aws:PrincipalArn": [AGENT_DISPATCHER_SIGNER, PIPELINE_EXECUTOR_SIGNER].map(
      signer => `arn:${partitionOf(stack)}:iam::${stack.account}:role/${names.name(signer)}`) } },
  });
}
