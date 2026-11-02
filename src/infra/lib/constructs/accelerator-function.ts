import * as cdk from "aws-cdk-lib";
import * as lambda from "aws-cdk-lib/aws-lambda";
import * as logs from "aws-cdk-lib/aws-logs";
import { Construct } from "constructs";

/** Props for {@link AcceleratorFunction}. */
export interface AcceleratorFunctionProps extends Omit<lambda.FunctionProps, "logRetention" | "logGroup"> {
  /** Required, so the log group keeps the name Lambda would give it: `/aws/lambda/<functionName>`. */
  functionName: string;
  /** How long CloudWatch keeps the function's logs. */
  logGroupRetention: logs.RetentionDays;
}

/**
 * A Lambda function with its own log group, created by CloudFormation at
 * `/aws/lambda/<functionName>` — the name Lambda uses by default, so log
 * queries and runbooks don't change.
 *
 * Replaces the deprecated `logRetention` prop, which set retention through a
 * custom resource outside the stack. The log group is deleted with the stack,
 * like the Step Functions log groups, so a destroyed stack can be redeployed
 * without a name clash. The audit trail lives in DynamoDB, not in these logs.
 */
export class AcceleratorFunction extends lambda.Function {
  constructor(scope: Construct, id: string, props: AcceleratorFunctionProps) {
    const { logGroupRetention, ...functionProps } = props;
    const logGroup = new logs.LogGroup(scope, `${id}LogGroup`, {
      logGroupName: `/aws/lambda/${props.functionName}`,
      retention: logGroupRetention,
      removalPolicy: cdk.RemovalPolicy.DESTROY,
    });
    super(scope, id, { ...functionProps, logGroup });
  }
}
