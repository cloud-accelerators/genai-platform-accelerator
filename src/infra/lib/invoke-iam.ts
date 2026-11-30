import * as cdk from "aws-cdk-lib";
import * as iam from "aws-cdk-lib/aws-iam";
import { Construct } from "constructs";
import { partitionOf } from "./partition";
import { ResourceNames } from "./names";

/**
 * What the names of agents' own Lambdas start with, after the app name. No
 * platform Lambda's name starts with it, so a role that can invoke them can't
 * invoke one. `agent-` wouldn't do: agent-dispatcher starts with it. The
 * registry refuses an agent Lambda without it (`AGENT_FUNCTION_INFIX`).
 */
export const AGENT_FUNCTION_INFIX = "strands-";

/**
 * Lets a role invoke only the platform Lambdas its code calls, named without
 * the app name, such as `inbound-rag`. Never every Lambda of the deployment:
 * they trust what calls them, and some delete data.
 */
export function invokeLambdasStatement(
  scope: Construct, names: ResourceNames, functions: string[],
): iam.PolicyStatement {
  const stack = cdk.Stack.of(scope);
  return new iam.PolicyStatement({
    sid: "InvokeLambdas",
    actions: ["lambda:InvokeFunction"],
    resources: functions.map(fn =>
      `arn:${partitionOf(stack)}:lambda:${stack.region}:${stack.account}:function:${names.name(fn)}`),
  });
}

/** Lets the Strands adapter invoke agents' own Lambdas, with or without an alias, and nothing else. */
export function invokeAgentLambdasStatement(scope: Construct, names: ResourceNames): iam.PolicyStatement {
  return invokeLambdasStatement(scope, names, [`${AGENT_FUNCTION_INFIX}*`]);
}
