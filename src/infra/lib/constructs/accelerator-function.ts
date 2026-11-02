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
 * queries and runbooks don't change — and active X-Ray tracing unless the
 * props set `tracing`.
 *
 * Replaces the deprecated `logRetention` prop, which set retention through a
 * custom resource outside the stack. Whether the log group is kept when the
 * stack is deleted comes from `retainLogsOnDelete` (see `lib/log-group-removal.ts`).
 */
export class AcceleratorFunction extends lambda.Function {
  constructor(scope: Construct, id: string, props: AcceleratorFunctionProps) {
    const { logGroupRetention, ...functionProps } = props;
    const logGroup = new logs.LogGroup(scope, `${id}LogGroup`, {
      logGroupName: `/aws/lambda/${props.functionName}`,
      retention: logGroupRetention,
    });
    // Active X-Ray tracing, so the Powertools tracer in every handler sends traces
    super(scope, id, { tracing: lambda.Tracing.ACTIVE, ...functionProps, logGroup });
  }
}
