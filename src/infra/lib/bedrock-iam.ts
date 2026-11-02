import * as cdk from "aws-cdk-lib";
import * as iam from "aws-cdk-lib/aws-iam";
import { partitionOf } from "./partition";

/**
 * IAM resources for bedrock:InvokeModel* on foundation models, whether invoked
 * directly by model ID, through a cross-Region inference profile, or through an
 * Intelligent Prompt Routing router.
 *
 * Current Anthropic models on Bedrock must be called through an inference
 * profile (e.g. eu.anthropic.claude-sonnet-4-6). A profile call is authorised
 * against the profile ARN in this Region *and* the foundation model in whichever
 * destination Region serves it, so the model ARN cannot be scoped to one Region:
 *   - arn:aws:bedrock:*::foundation-model/*   direct calls + geo (eu./us.) profiles
 *   - arn:aws:bedrock:::foundation-model/*    global. profiles (Region-less ARN)
 *   - inference-profile/* in this account     the profile itself
 *   - prompt-router/*, default-prompt-router/* when bedrockModelId is a router ARN
 *     (see docs/guides/intelligent-prompt-routing.md)
 */
export function bedrockModelResources(stack: cdk.Stack): string[] {
  return [
    `arn:${partitionOf(stack)}:bedrock:*::foundation-model/*`,
    `arn:${partitionOf(stack)}:bedrock:::foundation-model/*`,
    `arn:${partitionOf(stack)}:bedrock:${stack.region}:${stack.account}:inference-profile/*`,
    `arn:${partitionOf(stack)}:bedrock:${stack.region}:${stack.account}:prompt-router/*`,
    `arn:${partitionOf(stack)}:bedrock:${stack.region}:${stack.account}:default-prompt-router/*`,
  ];
}

/**
 * Lets a role apply the platform's Bedrock guardrail. `invoke_model` passes
 * `guardrailConfig` on every Converse call when `GUARDRAIL_ID` is set, and Bedrock
 * then authorises `bedrock:ApplyGuardrail` on the guardrail as well as the model,
 * so any role that calls Bedrock with that variable set needs this statement.
 */
export function guardrailAccessStatement(stack: cdk.Stack, guardrailId: string): iam.PolicyStatement {
  return new iam.PolicyStatement({
    sid: "BedrockApplyGuardrail",
    actions: ["bedrock:ApplyGuardrail"],
    resources: [`arn:${partitionOf(stack)}:bedrock:${stack.region}:${stack.account}:guardrail/${guardrailId}`],
  });
}
