import * as cdk from "aws-cdk-lib";
import * as logs from "aws-cdk-lib/aws-logs";
import { IConstruct } from "constructs";

/**
 * Sets what happens to every CloudWatch log group when its stack is deleted,
 * from `retainLogsOnDelete` in config: kept when true, deleted otherwise.
 *
 * Applied once to the whole app in `bin/app.ts`, so individual log groups
 * don't set a removal policy. Deleting by default means a failed first deploy,
 * or a destroy and redeploy, doesn't fail on a fixed-name log group that
 * already exists.
 */
export class LogGroupRemovalPolicy implements cdk.IAspect {
  private readonly policy: cdk.RemovalPolicy;

  constructor(retain: boolean) {
    this.policy = retain ? cdk.RemovalPolicy.RETAIN : cdk.RemovalPolicy.DESTROY;
  }

  /** Applies the removal policy to log groups and ignores everything else. */
  public visit(node: IConstruct): void {
    if (node instanceof logs.CfnLogGroup) {
      node.applyRemovalPolicy(this.policy);
    }
  }
}
