import * as cdk from "aws-cdk-lib";
import { partitionOf } from "./partition";
import { ResourceNames } from "./names";

/**
 * Example tools other stacks add to the ExampleTools stack's Gateway, such as
 * the UseCases stack's, are Lambdas named with this prefix after appName. The
 * Gateway's role may invoke any function named so, which is what lets another
 * stack add a target without a reference to that role.
 */
const EXAMPLE_TOOL_PREFIX = "example-tool";

/** The function name of an example tool Lambda for a Gateway target: `<appName>-example-tool-<target>`. */
export function exampleToolFunctionName(names: ResourceNames, targetName: string): string {
  return names.name(`${EXAMPLE_TOOL_PREFIX}-${targetName}`);
}

/** The function ARNs (and their versions and aliases) the example Gateway's role may invoke. */
export function exampleToolFunctionArns(stack: cdk.Stack, names: ResourceNames): string[] {
  const arn = `arn:${partitionOf(stack)}:lambda:${stack.region}:${stack.account}:function:` +
    `${names.name(EXAMPLE_TOOL_PREFIX)}-*`;
  return [arn, `${arn}:*`];
}
