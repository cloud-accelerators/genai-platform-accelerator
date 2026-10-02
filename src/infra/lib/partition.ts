import * as cdk from "aws-cdk-lib";
import { RegionInfo } from "aws-cdk-lib/region-info";

/**
 * ARN partition for a stack: "aws", "aws-us-gov" or "aws-cn".
 *
 * Use this instead of a literal "arn:aws:" so the stacks also deploy to
 * GovCloud and China. When the stack's Region is known at synth time (always
 * true here — bin/app.ts sets env), the partition is resolved from CDK's
 * Region facts, so ARNs stay plain strings in the template. Only a
 * Region-agnostic stack falls back to the AWS::Partition token.
 */
export function partitionOf(stack: cdk.Stack): string {
  if (!cdk.Token.isUnresolved(stack.region)) {
    const partition = RegionInfo.get(stack.region).partition;
    if (partition) return partition;
  }
  return stack.partition;
}
