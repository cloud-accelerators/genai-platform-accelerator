import * as cdk from "aws-cdk-lib";
import * as agentcore from "aws-cdk-lib/aws-bedrockagentcore";
import * as lambda from "aws-cdk-lib/aws-lambda";
import * as logs from "aws-cdk-lib/aws-logs";
import { Construct } from "constructs";
import { AcceleratorConfig } from "../config";
import { AcceleratorFunction } from "../constructs/accelerator-function";
import { lambdaNetwork } from "../lambda-network";
import { METRICS_NAMESPACE, METRICS_SERVICE } from "../metrics";
import { resourceNames } from "../names";
import { POWERTOOLS_LAYER_ARN } from "../powertools-layer";
import { serviceCode } from "../service-code";
import { sharedUtilsLayer } from "../shared-utils-layer";
import { FoundationOutputs } from "./foundation";

interface Props extends cdk.StackProps {
  config: AcceleratorConfig;
  tags: Record<string, string>;
  foundationOutputs: FoundationOutputs;
}

/**
 * An example AgentCore Gateway with one Lambda tool, `get_office_hours`, for dev
 * and test deployments. Skip it in production.
 *
 * The platform never creates a Gateway itself: every deployment uses one through
 * `agentcoreGatewayId`. Deploy this stack before Orchestration and set
 * `agentcoreGatewayId` to its `ExampleGatewayId` output, and agents get the tool
 * exactly as they'd get one from your own Gateway. The `it-service-desk` example
 * use case and the system tests use it.
 */
export class AcceleratorExampleToolsStack extends cdk.Stack {
  /** The example Gateway's ID, for `agentcoreGatewayId`. */
  public readonly gatewayId: string;

  constructor(scope: Construct, id: string, props: Props) {
    super(scope, id, props);
    Object.entries(props.tags).forEach(([k, v]) => cdk.Tags.of(this).add(k, v));

    const fo = props.foundationOutputs;
    const names = resourceNames(props.config);

    const officeHoursFn = new AcceleratorFunction(this, "ExampleGatewayToolFn", {
      functionName: names.name("example-gateway-tool"),
      runtime: lambda.Runtime.PYTHON_3_12,
      architecture: lambda.Architecture.ARM_64,
      timeout: cdk.Duration.seconds(30),
      memorySize: 512,
      logGroupRetention: logs.RetentionDays.ONE_YEAR,
      ...lambdaNetwork(fo.vpc, fo.lambdaSg),
      code: serviceCode("../services/example-gateway-tool"),
      handler: "src/handler.handler",
      layers: [
        lambda.LayerVersion.fromLayerVersionArn(this, "PowertoolsLayer", POWERTOOLS_LAYER_ARN(this)),
        sharedUtilsLayer(this),
      ],
      environment: {
        POWERTOOLS_SERVICE_NAME: METRICS_SERVICE,
        POWERTOOLS_METRICS_NAMESPACE: METRICS_NAMESPACE,
        POWERTOOLS_LOG_LEVEL: "INFO",
        LOG_LEVEL: "INFO",
      },
      description: "get_office_hours tool behind the example AgentCore Gateway",
    });

    // IAM inbound authorization: agents sign in with their own role, which the
    // Orchestration stack grants on the Gateway set in agentcoreGatewayId
    const gateway = new agentcore.Gateway(this, "ExampleGateway", {
      gatewayName: names.name("example-gateway"),
      description: "Example Gateway with one Lambda tool, for dev and test",
      authorizerConfiguration: agentcore.GatewayAuthorizer.usingAwsIam(),
    });
    gateway.addLambdaTarget("OfficeHoursTarget", {
      gatewayTargetName: "office-hours",
      description: "Opening hours of the HR helpdesk and the IT service desk",
      lambdaFunction: officeHoursFn,
      toolSchema: agentcore.ToolSchema.fromInline([{
        name: "get_office_hours",
        description: "Get the opening hours of a staff help desk: hr-helpdesk (the default) or it-service-desk",
        inputSchema: {
          type: agentcore.SchemaDefinitionType.OBJECT,
          properties: {
            office: {
              type: agentcore.SchemaDefinitionType.STRING,
              description: "hr-helpdesk or it-service-desk",
            },
          },
        },
      }]),
    });

    this.gatewayId = gateway.gatewayId;
    new cdk.CfnOutput(this, "ExampleGatewayId", {
      value: gateway.gatewayId,
      description: "Set agentcoreGatewayId in env.<env>.json to this, then deploy Orchestration",
    });
  }
}
