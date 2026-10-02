import * as cdk from "aws-cdk-lib";
import { partitionOf } from "./partition";

/**
 * AWS Lambda Powertools for Python (v3, Python 3.12, arm64) layer, published by
 * AWS in account 017000801446. This is the only place to change when upgrading
 * Powertools — bump the version here and redeploy all stacks.
 *
 * The account ID applies to the commercial partition. GovCloud and China
 * publish the layer from different accounts, so check the Powertools docs
 * before deploying there.
 */
export const POWERTOOLS_LAYER_VERSION = 33;

/** ARN of the Powertools layer at POWERTOOLS_LAYER_VERSION in the stack's Region and partition. */
export const POWERTOOLS_LAYER_ARN = (stack: cdk.Stack): string =>
  `arn:${partitionOf(stack)}:lambda:${stack.region}:017000801446:layer:` +
  `AWSLambdaPowertoolsPythonV3-python312-arm64:${POWERTOOLS_LAYER_VERSION}`;
