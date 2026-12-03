import * as cdk from "aws-cdk-lib";
import * as agentcore from "aws-cdk-lib/aws-bedrockagentcore";
import * as iam from "aws-cdk-lib/aws-iam";
import * as lambda from "aws-cdk-lib/aws-lambda";
import * as secretsmanager from "aws-cdk-lib/aws-secretsmanager";
import { Construct } from "constructs";
import { AcceleratorConfig } from "../config";
import { AcceleratorFunction } from "../constructs/accelerator-function";
import { callerAssertionToolEnv, callerAssertionVerifyStatement } from "../caller-assertion";
import { exampleToolFunctionArns } from "../example-gateway-tools";
import { lambdaNetwork } from "../lambda-network";
import { METRICS_NAMESPACE, METRICS_SERVICE } from "../metrics";
import { resourceNames } from "../names";
import { POWERTOOLS_LAYER_ARN } from "../powertools-layer";
import { serviceCode } from "../service-code";
import { sharedUtilsLayer } from "../shared-utils-layer";
import { FoundationOutputs } from "./foundation";
import { acknowledge } from "../nag";

interface Props extends cdk.StackProps {
  config: AcceleratorConfig;
  tags: Record<string, string>;
  foundationOutputs: FoundationOutputs;
}

/** The name the example MCP server is given in `mcpServers`, which the `expenses-assistant` example looks for. */
export const EXAMPLE_MCP_SERVER_NAME = "expenses-rates";

/**
 * Example tools for dev and test deployments; skip this stack in production:
 *
 * - An AgentCore Gateway with two Lambda tools: `get_office_hours`, the same
 *   for everyone, and `get_my_staff_number`, for the signed-in user alone,
 *   which checks the caller assertion (ADR-025). The platform
 *   never creates a Gateway itself: every deployment uses one through
 *   `agentcoreGatewayId`. Set it to the `ExampleGatewayId` output and agents get
 *   its tools exactly as they'd get them from your own Gateway. The
 *   `it-service-desk` example use case and the system tests use it.
 * - A mock MCP server with travel and expenses rates, on a Lambda function URL
 *   with an API key from Secrets Manager, standing in for a server another team or
 *   a supplier runs. Add the `ExampleMcpServerConfig` output to `mcpServers` and
 *   agents get its tools exactly as they'd get another server's. The
 *   `expenses-assistant` example use case and the system tests use it. The
 *   example Gateway also has it as its MCP server target `expenses-rates`, which
 *   is how managed-agent use cases get an MCP server's tools.
 *
 * Other stacks may add example targets to the Gateway with the
 * `ExampleGatewayTool` construct, as the UseCases stack does: its role may
 * invoke any Lambda named `<appName>-example-tool-*`.
 *
 * Deploy it before Orchestration, which reads both through config.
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
        // A tool's result can hold personal data, so it's kept out of X-Ray traces
        POWERTOOLS_TRACER_CAPTURE_RESPONSE: "false",
        LOG_LEVEL: "INFO",
        // get_my_staff_number checks the caller assertion (ADR-025)
        ...callerAssertionToolEnv(names),
      },
      description: "get_office_hours and get_my_staff_number tools behind the example AgentCore Gateway",
    });
    officeHoursFn.addToRolePolicy(callerAssertionVerifyStatement(this, names));

    // IAM inbound authorization: agents sign in with their own role, which the
    // Orchestration stack grants on the Gateway set in agentcoreGatewayId
    const gateway = new agentcore.Gateway(this, "ExampleGateway", {
      gatewayName: names.name("example-gateway"),
      description: "Example Gateway with a Lambda tool and an MCP server, for dev and test",
      authorizerConfiguration: agentcore.GatewayAuthorizer.usingAwsIam(),
    });
    acknowledge(gateway, {
      "AwsSolutions-IAM5": "Example only: invokes the example tool Lambdas (named example-tool-*, any version) " +
        "and reads the example MCP server's key through AgentCore Identity",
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

    // A tool for the signed-in user alone: the same Lambda, as a second target
    // that allows the baggage header the caller assertion travels in (ADR-025).
    // The L2 target options have no metadataConfiguration for Lambda targets,
    // so it's set on the L1 resource. office-hours doesn't need the user, so it
    // doesn't allow the header and never sees the assertion.
    const staffRecordsTarget = gateway.addLambdaTarget("StaffRecordsTarget", {
      gatewayTargetName: "staff-records",
      description: "The signed-in user's own staff record",
      lambdaFunction: officeHoursFn,
      toolSchema: agentcore.ToolSchema.fromInline([{
        name: "get_my_staff_number",
        description: "Get the staff number of the user asking. Takes no arguments: the platform says who the user is",
        inputSchema: { type: agentcore.SchemaDefinitionType.OBJECT, properties: {} },
      }]),
    });
    (staffRecordsTarget.node.defaultChild as agentcore.CfnGatewayTarget).addPropertyOverride(
      "MetadataConfiguration", { AllowedRequestHeaders: ["baggage"] });

    // Other stacks add their own example tools to this Gateway, such as the
    // UseCases stack's airline tools: Lambdas named <appName>-example-tool-<target>.
    // Allowing the role to invoke those by name lets them add a target with no
    // reference to this stack, whichever stack is deployed first.
    gateway.role.addToPrincipalPolicy(new iam.PolicyStatement({
      sid: "InvokeOtherStacksExampleTools",
      actions: ["lambda:InvokeFunction"],
      resources: exampleToolFunctionArns(this, names),
    }));

    this.gatewayId = gateway.gatewayId;

    // ── Mock MCP server ──────────────────────────────────────────────────────
    // A public function URL, as an MCP server outside your AWS account would be,
    // so it's checked with an API key rather than IAM. The key is generated here
    // and never leaves Secrets Manager: the container reads it by name.
    const mcpApiKeyName = names.name("example-mcp-server-api-key");
    const mcpApiKey = new secretsmanager.Secret(this, "ExampleMcpServerApiKey", {
      secretName: mcpApiKeyName,
      description: "API key for the example MCP server (x-api-key header)",
      generateSecretString: { passwordLength: 40, excludePunctuation: true },
      removalPolicy: cdk.RemovalPolicy.DESTROY,
    });
    acknowledge(mcpApiKey, {
      "AwsSolutions-SMG4": "Example only: the mock MCP server's key, which nothing outside dev and test uses",
    });

    const mcpServerFn = new AcceleratorFunction(this, "ExampleMcpServerFn", {
      functionName: names.name("example-mcp-server"),
      runtime: lambda.Runtime.PYTHON_3_12,
      architecture: lambda.Architecture.ARM_64,
      timeout: cdk.Duration.seconds(15),
      memorySize: 256,
      ...lambdaNetwork(fo.vpc, fo.lambdaSg),
      code: serviceCode("../services/example-mcp-server"),
      handler: "src/handler.handler",
      layers: [
        lambda.LayerVersion.fromLayerVersionArn(this, "PowertoolsLayerMcp", POWERTOOLS_LAYER_ARN(this)),
        sharedUtilsLayer(this),
      ],
      environment: {
        POWERTOOLS_SERVICE_NAME: METRICS_SERVICE,
        POWERTOOLS_METRICS_NAMESPACE: METRICS_NAMESPACE,
        POWERTOOLS_LOG_LEVEL: "INFO",
        // A tool's result can hold personal data, so it's kept out of X-Ray traces
        POWERTOOLS_TRACER_CAPTURE_RESPONSE: "false",
        LOG_LEVEL: "INFO",
        API_KEY_SECRET_ARN: mcpApiKey.secretArn,
      },
      description: "Mock travel and expenses rates MCP server (streamable HTTP), for dev and test",
    });
    mcpApiKey.grantRead(mcpServerFn);
    const mcpServerUrl = mcpServerFn.addFunctionUrl({ authType: lambda.FunctionUrlAuthType.NONE });

    // The same server behind the example Gateway, as the MCP server target
    // expenses-rates: the way to give its tools to managed-agent use cases, and to
    // keep its key out of the agents' container. The Gateway holds the key in an
    // AgentCore Identity credential provider, filled from the same secret (a
    // dynamic reference, so the key isn't in the template), and sends it as a
    // Bearer token. Creating the target makes the Gateway list the server's tools.
    const mcpKeyProvider = new agentcore.ApiKeyCredentialProvider(this, "ExampleMcpServerKeyProvider", {
      apiKeyCredentialProviderName: names.name("example-mcp-server-key"),
      apiKey: mcpApiKey.secretValue,
    });
    gateway.addMcpServerTarget("ExpensesRatesTarget", {
      gatewayTargetName: EXAMPLE_MCP_SERVER_NAME,
      description: "The example MCP server's travel and expenses rates",
      endpoint: mcpServerUrl.url,
      credentialProviderConfigurations: [agentcore.GatewayCredentialProvider.fromApiKeyIdentity(mcpKeyProvider)],
    });

    new cdk.CfnOutput(this, "ExampleMcpServerUrl", {
      value: mcpServerUrl.url,
      description: "The example MCP server's endpoint (streamable HTTP)",
    });
    new cdk.CfnOutput(this, "ExampleMcpServerConfig", {
      value: this.toJsonString({
        name: EXAMPLE_MCP_SERVER_NAME,
        url: mcpServerUrl.url,
        headers: { "x-api-key": { secret: mcpApiKeyName } },
      }),
      description: "Add this entry to mcpServers in env.<env>.json, then deploy Orchestration and UseCases",
    });
    new cdk.CfnOutput(this, "ExampleGatewayId", {
      value: gateway.gatewayId,
      description: "Set agentcoreGatewayId in env.<env>.json to this, then deploy Orchestration",
    });
  }
}
