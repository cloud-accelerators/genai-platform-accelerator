import * as cdk from "aws-cdk-lib";
import * as agentcore from "aws-cdk-lib/aws-bedrockagentcore";
import * as ec2 from "aws-cdk-lib/aws-ec2";
import * as lambda from "aws-cdk-lib/aws-lambda";
import * as logs from "aws-cdk-lib/aws-logs";
import { Construct } from "constructs";
import { callerAssertionToolEnv, callerAssertionVerifyStatement } from "../caller-assertion";
import { exampleToolFunctionName } from "../example-gateway-tools";
import { lambdaNetwork } from "../lambda-network";
import { METRICS_NAMESPACE, METRICS_SERVICE } from "../metrics";
import { ResourceNames } from "../names";
import { serviceCode } from "../service-code";
import { AcceleratorFunction } from "./accelerator-function";

/** One argument of an example tool: a JSON Schema type and what it's for. */
export interface ExampleToolArgument {
  /** The argument's JSON Schema type, such as `"string"` or `"number"`. */
  readonly type: "string" | "number" | "integer" | "boolean";
  /** What the argument is, for the model. */
  readonly description: string;
}

/** One tool of an example Gateway target, as the model sees it. */
export interface ExampleTool {
  /** The tool's name; the Gateway offers it as `<target>___<name>`. */
  readonly name: string;
  /** What the tool does and when to use it, for the model. */
  readonly description: string;
  /** Its arguments, by name. A tool that acts for the user takes no user ID among them. */
  readonly arguments?: Record<string, ExampleToolArgument>;
  /** The arguments that must be given. */
  readonly required?: string[];
}

/** Props for {@link ExampleGatewayTool}. */
export interface ExampleGatewayToolProps {
  /** The Gateway to add the target to: the deployment's `agentcoreGatewayId`, the ExampleTools stack's Gateway. */
  readonly gatewayId: string;
  /** The target's name, which use cases name in `allowedTools` as `gateway:<target>`. */
  readonly targetName: string;
  /** What the target offers. */
  readonly description: string;
  /** The tools it offers, all handled by one Lambda. */
  readonly tools: ExampleTool[];
  /** The tool Lambda's code directory, relative to `src/infra` (`serviceCode`). */
  readonly codePath: string;
  /** Its handler. @default "src/handler.handler" */
  readonly handler?: string;
  /**
   * Whether the tools act for the signed-in user. If so, the target allows the
   * `baggage` header, and the Lambda gets what `verified_caller()` needs to check
   * the caller assertion in it (ADR-025). @default false
   */
  readonly forSignedInUser?: boolean;
  /** More environment variables for the tool Lambda, such as a table's name. */
  readonly environment?: Record<string, string>;
  /** The deployment's resource names. */
  readonly names: ResourceNames;
  /** The Powertools layer. */
  readonly powertoolsLayer: lambda.ILayerVersion;
  /** The shared utils layer (`sharedUtilsLayer(stack)`). */
  readonly sharedUtilsLayer: lambda.ILayerVersion;
  /** The VPC the platform's Lambdas run in, if any (`fo.vpc`). */
  readonly vpc?: ec2.IVpc;
  /** The Lambdas' security group, with the VPC (`fo.lambdaSg`). */
  readonly securityGroup?: ec2.ISecurityGroup;
}

/**
 * An example tool Lambda added as a target of the example Gateway, from any stack.
 *
 * The UseCases stack uses it to keep each example's tools with the example. The
 * Lambda is named `<appName>-example-tool-<target>`, which the ExampleTools
 * stack's Gateway role may invoke, so this needs no reference to that stack.
 * For dev and test only, like the examples: in production, add tools to your
 * own Gateway and give its role permission to invoke them.
 */
export class ExampleGatewayTool extends Construct {
  /** The tool Lambda. */
  public readonly lambdaFunction: lambda.Function;
  /** The Gateway target. */
  public readonly target: agentcore.CfnGatewayTarget;

  constructor(scope: Construct, id: string, props: ExampleGatewayToolProps) {
    super(scope, id);

    this.lambdaFunction = new AcceleratorFunction(this, "ToolFn", {
      functionName: exampleToolFunctionName(props.names, props.targetName),
      runtime: lambda.Runtime.PYTHON_3_12,
      architecture: lambda.Architecture.ARM_64,
      timeout: cdk.Duration.seconds(30),
      memorySize: 512,
      logGroupRetention: logs.RetentionDays.ONE_YEAR,
      ...lambdaNetwork(props.vpc, props.securityGroup),
      code: serviceCode(props.codePath),
      handler: props.handler ?? "src/handler.handler",
      layers: [props.powertoolsLayer, props.sharedUtilsLayer],
      environment: {
        POWERTOOLS_SERVICE_NAME: METRICS_SERVICE,
        POWERTOOLS_METRICS_NAMESPACE: METRICS_NAMESPACE,
        POWERTOOLS_LOG_LEVEL: "INFO",
        // A tool's result can hold personal data, so it's kept out of X-Ray traces
        POWERTOOLS_TRACER_CAPTURE_RESPONSE: "false",
        LOG_LEVEL: "INFO",
        ...(props.forSignedInUser ? callerAssertionToolEnv(props.names) : {}),
        ...props.environment,
      },
      description: `${props.description} (example Gateway target ${props.targetName})`,
    });
    if (props.forSignedInUser) {
      this.lambdaFunction.addToRolePolicy(callerAssertionVerifyStatement(this, props.names));
    }

    // The L1 target: the L2 needs the Gateway construct, which is in another stack
    this.target = new agentcore.CfnGatewayTarget(this, "Target", {
      gatewayIdentifier: props.gatewayId,
      name: props.targetName,
      description: props.description,
      credentialProviderConfigurations: [{ credentialProviderType: "GATEWAY_IAM_ROLE" }],
      targetConfiguration: { mcp: { lambda: {
        lambdaArn: this.lambdaFunction.functionArn,
        toolSchema: { inlinePayload: props.tools.map(tool => ({
          name: tool.name,
          description: tool.description,
          inputSchema: {
            type: "object",
            properties: Object.fromEntries(Object.entries(tool.arguments ?? {}).map(
              ([name, arg]) => [name, { type: arg.type, description: arg.description }])),
            ...(tool.required?.length ? { required: tool.required } : {}),
          },
        })) },
      } } },
      // The caller assertion travels in baggage; only a tool for the user sees it
      ...(props.forSignedInUser ? { metadataConfiguration: { allowedRequestHeaders: ["baggage"] } } : {}),
    });
  }
}
