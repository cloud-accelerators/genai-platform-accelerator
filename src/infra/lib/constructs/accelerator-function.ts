import * as lambda from "aws-cdk-lib/aws-lambda";
import * as logs from "aws-cdk-lib/aws-logs";
import { Construct } from "constructs";
import {
  acknowledge, LAMBDA_BASIC_EXECUTION_REASON, LAMBDA_BASIC_EXECUTION_ROLE, LAMBDA_RUNTIME_REASON,
  LAMBDA_VPC_ACCESS_REASON, LAMBDA_VPC_ACCESS_ROLE, PLATFORM_WILDCARDS_REASON,
} from "../nag";

/** Props for {@link AcceleratorFunction}. */
export interface AcceleratorFunctionProps extends Omit<lambda.FunctionProps, "logRetention" | "logGroup"> {
  /** Required, so the log group keeps the name Lambda would give it: `/aws/lambda/<functionName>`. */
  functionName: string;
}

/**
 * A Lambda function with its own log group, created by CloudFormation at
 * `/aws/lambda/<functionName>` — the name Lambda uses by default, so log
 * queries and runbooks don't change — and active X-Ray tracing unless the
 * props set `tracing`.
 *
 * Replaces the deprecated `logRetention` prop, which set retention through a
 * custom resource outside the stack. How long its logs are kept, and
 * whether it outlives its stack, come from config (see `lib/log-groups.ts`).
 *
 * Acknowledges the cdk-nag findings every platform function shares: the
 * managed policy for its logs, the Python version, and its grants' bounded
 * wildcards (see `lib/nag.ts`).
 */
export class AcceleratorFunction extends lambda.Function {
  constructor(scope: Construct, id: string, props: AcceleratorFunctionProps) {
    const logGroup = new logs.LogGroup(scope, `${id}LogGroup`, {
      logGroupName: `/aws/lambda/${props.functionName}`,
    });
    // Active X-Ray tracing, so the Powertools tracer in every handler sends traces
    super(scope, id, { tracing: lambda.Tracing.ACTIVE, ...props, logGroup });
    acknowledge(this, {
      [LAMBDA_BASIC_EXECUTION_ROLE]: LAMBDA_BASIC_EXECUTION_REASON,
      [LAMBDA_VPC_ACCESS_ROLE]: LAMBDA_VPC_ACCESS_REASON,
      "AwsSolutions-L1": LAMBDA_RUNTIME_REASON,
      "AwsSolutions-IAM5": PLATFORM_WILDCARDS_REASON,
    });
  }
}
