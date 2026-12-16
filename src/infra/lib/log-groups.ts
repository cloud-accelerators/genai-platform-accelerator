import * as cdk from "aws-cdk-lib";
import * as iam from "aws-cdk-lib/aws-iam";
import * as kms from "aws-cdk-lib/aws-kms";
import * as logs from "aws-cdk-lib/aws-logs";
import * as cr from "aws-cdk-lib/custom-resources";
import { Construct, IConstruct } from "constructs";
import { partitionOf } from "./partition";

/**
 * Sets how long every CloudWatch log group in the stacks keeps its logs
 * (`logRetentionDays` in config), and whether it's kept when its stack is
 * deleted (`retainLogsOnDelete`).
 *
 * Applied once to the whole app in `accelerator-app.ts`, so individual log
 * groups set neither, and a new one can't be left without a retention period.
 * Deleting by default means a failed first deploy, or a destroy and redeploy,
 * doesn't fail on a fixed-name log group that already exists.
 *
 * Log groups that AWS services create themselves aren't in the stacks:
 * `logs.LogRetention` sets how long those keep their logs.
 */
export class LogGroupSettings implements cdk.IAspect {
  private readonly removalPolicy: cdk.RemovalPolicy;

  constructor(private readonly retentionDays: logs.RetentionDays, retainOnDelete: boolean) {
    this.removalPolicy = retainOnDelete ? cdk.RemovalPolicy.RETAIN : cdk.RemovalPolicy.DESTROY;
  }

  /** Applies the settings to log groups and ignores everything else. */
  public visit(node: IConstruct): void {
    if (node instanceof logs.CfnLogGroup) {
      node.retentionInDays = this.retentionDays;
      node.applyRemovalPolicy(this.removalPolicy);
    }
  }
}

const HELPER_LOG_GROUP_ID = "CdkHelperLogGroup";

/**
 * The stack's log group for the Lambdas CDK adds to run its custom resources,
 * which would otherwise write to log groups Lambda creates with no retention
 * period. CDK shares one Lambda between a stack's custom resources, so every
 * one of them must be given this same log group. Its name is generated, so it
 * can't clash with a log group Lambda already made.
 */
export function cdkHelperLogGroup(scope: IConstruct): logs.LogGroup {
  const stack = cdk.Stack.of(scope);
  return (stack.node.tryFindChild(HELPER_LOG_GROUP_ID) as logs.LogGroup | undefined)
    ?? new logs.LogGroup(stack, HELPER_LOG_GROUP_ID);
}

/**
 * Encrypts every CloudWatch log group in the stacks with the deployment's key
 * (`kmsEncryptionKey`), applied once to the whole app in `accelerator-app.ts`
 * like `LogGroupSettings`. Log groups AWS services create themselves get it
 * from `encryptServiceLogGroup`.
 */
export class LogGroupEncryption implements cdk.IAspect {
  constructor(private readonly key: kms.IKey) {}

  /** Sets the key on log groups and ignores everything else. */
  public visit(node: IConstruct): void {
    if (node instanceof logs.CfnLogGroup && node.kmsKeyId === undefined) {
      node.kmsKeyId = this.key.keyArn;
    }
  }
}

/**
 * Encrypts a log group an AWS service creates itself, such as API Gateway's
 * execution logs, with the deployment's key, once `after` (the
 * `logs.LogRetention` that makes sure it exists) has run. Removing it, or the
 * key, takes the key off the log group again.
 */
export function encryptServiceLogGroup(
  scope: Construct, id: string, logGroupName: string, key: kms.IKey | undefined, after: IConstruct,
): void {
  if (!key) return;
  const stack = cdk.Stack.of(scope);
  const call = (action: string, parameters: Record<string, string>): cr.AwsSdkCall => ({
    service: "CloudWatchLogs", action, parameters, physicalResourceId: cr.PhysicalResourceId.of(logGroupName),
  });
  const association = new cr.AwsCustomResource(scope, id, {
    onCreate: call("associateKmsKey", { logGroupName, kmsKeyId: key.keyArn }),
    onUpdate: call("associateKmsKey", { logGroupName, kmsKeyId: key.keyArn }),
    onDelete: { ...call("disassociateKmsKey", { logGroupName }), ignoreErrorCodesMatching: "ResourceNotFoundException" },
    policy: cr.AwsCustomResourcePolicy.fromStatements([
      new iam.PolicyStatement({
        actions: ["logs:AssociateKmsKey", "logs:DisassociateKmsKey"],
        resources: [`arn:${partitionOf(stack)}:logs:${stack.region}:${stack.account}:log-group:${logGroupName}`],
      }),
      // CloudWatch Logs checks that the caller can see the key
      new iam.PolicyStatement({
        actions: ["kms:DescribeKey"],
        resources: [key.keyArn],
        conditions: { StringEquals: { "kms:ViaService": `logs.${stack.region}.amazonaws.com` } },
      }),
    ]),
    logGroup: cdkHelperLogGroup(scope),
    installLatestAwsSdk: false,
  });
  association.node.addDependency(after);
}
