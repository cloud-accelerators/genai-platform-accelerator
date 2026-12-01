import * as cdk from "aws-cdk-lib";
import * as logs from "aws-cdk-lib/aws-logs";
import { IConstruct } from "constructs";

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
