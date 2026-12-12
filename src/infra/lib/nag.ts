import { Stack, Validations } from "aws-cdk-lib";
import { IConstruct } from "constructs";

/**
 * Acknowledges cdk-nag findings on a construct and everything inside it, each
 * with the reason it's deliberate. The CI synth (`npm run synth:ci`) fails on
 * any finding that isn't acknowledged, so every reason here is a security
 * trade-off someone chose: keep them true when the code changes.
 *
 * Keys are cdk-nag rule IDs, such as `AwsSolutions-S1`, or one finding of a
 * rule, such as `AwsSolutions-IAM5[Resource::*]`; a rule ID on its own covers
 * all of that rule's findings.
 */
export function acknowledge(scope: IConstruct, findings: Record<string, string>): void {
  for (const [id, reason] of Object.entries(findings)) {
    Validations.of(scope).acknowledge({ id, reason });
  }
}

/** The finding for the AWS managed policy Lambda gives every function that has no role of its own. */
export const LAMBDA_BASIC_EXECUTION_ROLE =
  "AwsSolutions-IAM4[Policy::arn:<AWS::Partition>:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole]";

/** Why {@link LAMBDA_BASIC_EXECUTION_ROLE} is acceptable. */
export const LAMBDA_BASIC_EXECUTION_REASON =
  "AWSLambdaBasicExecutionRole only lets the function write its own logs to CloudWatch Logs";

/** The finding for the AWS managed policy Lambda adds to a function in a VPC. */
export const LAMBDA_VPC_ACCESS_ROLE =
  "AwsSolutions-IAM4[Policy::arn:<AWS::Partition>:iam::aws:policy/service-role/AWSLambdaVPCAccessExecutionRole]";

/** Why {@link LAMBDA_VPC_ACCESS_ROLE} is acceptable. */
export const LAMBDA_VPC_ACCESS_REASON =
  "AWSLambdaVPCAccessExecutionRole only lets the function manage its network interfaces in the VPC " +
  "(serviceNetwork vpc) and write its logs";

/** Why every Lambda stays on the platform's Python version rather than the newest. */
export const LAMBDA_RUNTIME_REASON =
  "Every Lambda runs Python 3.12, the version the Powertools layer, the shared utils and the Strands " +
  "container are built and tested for; moving to a newer runtime is a deliberate change across all of them";

/** What the wildcards in the platform's grants are, after review. */
export const PLATFORM_WILDCARDS_REASON =
  "Each wildcard is bounded to this deployment's own resources or to what the API allows: " +
  "a table's index/*, a bucket's key prefix, CDK's grant actions such as s3:GetObject*, Bedrock models " +
  "in every Region an inference profile routes to, this account's prompt routers, guardrails and " +
  "AgentCore runtimes, and actions AWS grants only on * (X-Ray, Comprehend, Textract, Bedrock list calls, " +
  "Bedrock Rerank, whose model is granted on its own, Step Functions task tokens, tag lookups, " +
  "and CloudWatch metrics limited to a namespace by a condition)";

/**
 * CDK's own helper resources, one per stack that uses them, and what they're
 * for. Their code, runtime and permissions are CDK's, not the platform's.
 */
const CDK_HELPERS: Record<string, string> = {
  "AWS679f53fac002430cb0da5b7982bd2287": "The Lambda behind CDK's AwsCustomResource, which makes one AWS API call with the permissions its resource lists",
  "BucketNotificationsHandler": "The Lambda CDK uses to set S3 event notifications on a bucket",
  "Custom::CDKBucketDeployment": "The Lambda behind CDK's BucketDeployment, which copies files from CDK's asset bucket into a bucket",
  "LogRetention": "The Lambda behind CDK's LogRetention, which sets retention on log groups AWS services create",
};

/**
 * Acknowledges cdk-nag's findings on CDK's own helper resources in a stack:
 * their managed policies, their runtime and the wildcards CDK grants them.
 */
export function acknowledgeCdkHelpers(stack: Stack): void {
  for (const child of stack.node.children) {
    const prefix = Object.keys(CDK_HELPERS).find(p => child.node.id.startsWith(p));
    if (!prefix) continue;
    const reason = `${CDK_HELPERS[prefix]}; created and maintained by CDK, not the platform`;
    acknowledge(child, { "AwsSolutions-IAM4": reason, "AwsSolutions-IAM5": reason, "AwsSolutions-L1": reason });
  }
}
