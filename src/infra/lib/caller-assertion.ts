import * as cdk from "aws-cdk-lib";
import * as iam from "aws-cdk-lib/aws-iam";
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
