import * as cdk from "aws-cdk-lib";
import { partitionOf } from "../partition";
import * as apigateway from "aws-cdk-lib/aws-apigateway";
import * as cognito from "aws-cdk-lib/aws-cognito";
import * as ec2 from "aws-cdk-lib/aws-ec2";
import * as iam from "aws-cdk-lib/aws-iam";
import * as lambda from "aws-cdk-lib/aws-lambda";
import * as logs from "aws-cdk-lib/aws-logs";
import * as wafv2 from "aws-cdk-lib/aws-wafv2";
import { Construct } from "constructs";
import { AcceleratorFunction } from "./accelerator-function";
import { AcceleratorConfig } from "../config";
import { POWERTOOLS_LAYER_ARN } from "../powertools-layer";
import { serviceCode } from "../service-code";

/** Props for {@link AcceleratorApi}. */
export interface AcceleratorApiProps {
  config: AcceleratorConfig;
  userPool: cognito.IUserPool;
  wafAclArn: string;
  executeApiVpcEndpointId: string;
}

/**
 * The Accelerator REST API: endpoint, access logging, WAF association and the
 * authorizer selected by `authMode`.
 *
 * Instantiated in the Orchestration stack, which also adds the routes. Keeping the
 * API in the same stack as the Lambdas it integrates with avoids a Security ↔
 * Orchestration dependency cycle (API methods reference the Lambda ARNs, and
 * Orchestration already depends on Security for Cognito and the WAF ACL).
 */
export class AcceleratorApi extends Construct {
  public readonly api: apigateway.RestApi;
  /** Pass to every `addMethod` call so each route uses the configured auth. */
  public readonly methodOptions: apigateway.MethodOptions;

  constructor(scope: Construct, id: string, props: AcceleratorApiProps) {
    super(scope, id);
    const stack = cdk.Stack.of(this);
    const { config } = props;

    // ── API Gateway ──────────────────────────────────────────────────────────
    // networkMode controls endpoint type and WAF placement:
    //   regional-waf    — REGIONAL + WAF on API GW, reachable from outside the VPC
    //   private         — PRIVATE + no WAF + sourceVpce resource policy
    //   private-alb-waf — PRIVATE + no WAF on API GW (WAF is on the internal ALB
    //                     provisioned in the Orchestration stack)
    const { networkMode } = config;

    const apiLogGroup = new logs.LogGroup(this, "ApiAccessLogs", {
      logGroupName: "/accelerator/api-access",
      retention: logs.RetentionDays.ONE_YEAR,
    });

    const executeApiEndpoint = ec2.InterfaceVpcEndpoint.fromInterfaceVpcEndpointAttributes(
      this, "ExecuteApiEndpointRef", {
        vpcEndpointId: props.executeApiVpcEndpointId,
        port: 443,
      }
    );

    const api = new apigateway.RestApi(this, "AcceleratorApi", {
      restApiName: "accelerator-api",
      description: `GenAI Accelerator API (${networkMode})`,
      endpointConfiguration: networkMode === "regional-waf"
        ? { types: [apigateway.EndpointType.REGIONAL] }
        : { types: [apigateway.EndpointType.PRIVATE], vpcEndpoints: [executeApiEndpoint] },
      // Private modes: deny requests not via the execute-api VPC endpoint. The ALLOW
      // statement is required; private APIs need both DENY and ALLOW evaluated.
      // regional-waf has no resource policy: a REGIONAL API can't be reached through
      // an execute-api VPC endpoint, so a sourceVpce DENY would block every caller.
      // It's protected by WAF and the authorizer instead (ADR-008).
      policy: networkMode === "regional-waf" ? undefined : new iam.PolicyDocument({
        statements: [
          new iam.PolicyStatement({
            effect: iam.Effect.DENY,
            principals: [new iam.AnyPrincipal()],
            actions: ["execute-api:Invoke"],
            resources: ["execute-api:/*"],
            conditions: {
              StringNotEquals: {
                "aws:sourceVpce": props.executeApiVpcEndpointId,
              },
            },
          }),
          new iam.PolicyStatement({
            effect: iam.Effect.ALLOW,
            principals: [new iam.AnyPrincipal()],
            actions: ["execute-api:Invoke"],
            resources: ["execute-api:/*"],
          }),
        ],
      }),
      deployOptions: {
        stageName: "v1",
        accessLogDestination: new apigateway.LogGroupLogDestination(apiLogGroup),
        accessLogFormat: apigateway.AccessLogFormat.jsonWithStandardFields(),
        loggingLevel: apigateway.MethodLoggingLevel.INFO,
        dataTraceEnabled: false,
        tracingEnabled: true,
        throttlingRateLimit: 100,
        throttlingBurstLimit: 200,
      },
      defaultCorsPreflightOptions: {
        allowOrigins: apigateway.Cors.ALL_ORIGINS,
        allowMethods: ["POST", "GET", "OPTIONS"],
        allowHeaders: ["Content-Type", "Authorization"],
      },
    });

    // WAF association — only supported on REGIONAL endpoints (AWS limitation)
    if (networkMode === "regional-waf") {
      new wafv2.CfnWebACLAssociation(this, "WafApiAssociation", {
        resourceArn: `arn:${partitionOf(stack)}:apigateway:${stack.region}::/restapis/${api.restApiId}/stages/${api.deploymentStage.stageName}`,
        webAclArn: props.wafAclArn,
      });
    }

    // ── API Authorizer ────────────────────────────────────────────────────────
    // authMode controls how callers authenticate:
    //   cognito  — Cognito JWT (default — native CognitoUserPoolsAuthorizer)
    //   oidc     — Any OIDC-compliant JWT (Okta, Entra ID, Auth0, Ping, Keycloak)
    //   iam      — SigV4-signed requests (Lambda, ECS, Step Functions, CI pipelines)
    //   api-key  — API Gateway usage plans + API keys (partner/M2M integrations)
    const { authMode } = config;
    let authorizationType: apigateway.AuthorizationType;
    let authorizer: apigateway.IAuthorizer | undefined;
    let apiKeyRequired = false;

    switch (authMode) {
      case "oidc": {
        if (!config.oidcIssuerUrl || !config.oidcAudience) {
          throw new Error(
            "oidcIssuerUrl and oidcAudience must be set in config when authMode is 'oidc'"
          );
        }
        const cacheTtl = config.oidcJwksCacheTtlSeconds ?? 300;
        const oidcFn = new AcceleratorFunction(this, "OidcAuthorizerFn", {
          functionName: "accelerator-oidc-authorizer",
          runtime: lambda.Runtime.PYTHON_3_12,
          architecture: lambda.Architecture.ARM_64,
          timeout: cdk.Duration.seconds(10),
          memorySize: 256,
          logGroupRetention: logs.RetentionDays.ONE_YEAR,
          handler: "src/handler.handler",
          // PyJWT[crypto] is not in the base Lambda runtime — bundle via Docker
          code: serviceCode("../services/oidc-authorizer", {
            bundling: {
              image: lambda.Runtime.PYTHON_3_12.bundlingImage,
              command: [
                "bash", "-c",
                "pip install -r requirements.txt -t /asset-output --quiet && cp -au . /asset-output",
              ],
            },
          }),
          layers: [
            lambda.LayerVersion.fromLayerVersionArn(
              this, "OidcPowertoolsLayer",
              POWERTOOLS_LAYER_ARN(stack)
            ),
          ],
          environment: {
            POWERTOOLS_SERVICE_NAME: "accelerator",
            POWERTOOLS_LOG_LEVEL:    "INFO",
            OIDC_ISSUER_URL:         config.oidcIssuerUrl,
            OIDC_AUDIENCE:           config.oidcAudience,
            JWKS_CACHE_TTL_SECONDS:  String(cacheTtl),
          },
        });
        authorizationType = apigateway.AuthorizationType.CUSTOM;
        authorizer = new apigateway.TokenAuthorizer(this, "OidcAuthorizer", {
          handler: oidcFn,
          authorizerName: "accelerator-oidc-auth",
          identitySource: "method.request.header.Authorization",
          resultsCacheTtl: cdk.Duration.seconds(cacheTtl),
        });
        break;
      }
      case "iam":
        authorizationType = apigateway.AuthorizationType.IAM;
        break;
      case "api-key": {
        authorizationType = apigateway.AuthorizationType.NONE;
        apiKeyRequired = true;
        const usagePlan = api.addUsagePlan("UsagePlan", {
          name: "accelerator-usage-plan",
          throttle: { rateLimit: 100, burstLimit: 200 },
        });
        usagePlan.addApiStage({ stage: api.deploymentStage });
        const apiKey = api.addApiKey("ApiKey", { apiKeyName: "accelerator-api-key" });
        usagePlan.addApiKey(apiKey);
        new cdk.CfnOutput(stack, "ApiKeyId", {
          value: apiKey.keyId,
          exportName: "accelerator-api-key-id",
          description: "Retrieve value: aws apigateway get-api-key --api-key-id {id} --include-value",
        });
        break;
      }
      default: // "cognito"
        authorizationType = apigateway.AuthorizationType.COGNITO;
        authorizer = new apigateway.CognitoUserPoolsAuthorizer(this, "CognitoAuthorizer", {
          cognitoUserPools: [props.userPool],
          authorizerName: "accelerator-cognito-auth",
          identitySource: "method.request.header.Authorization",
        });
    }

    this.api = api;
    this.methodOptions = {
      authorizationType,
      ...(authorizer     ? { authorizer }            : {}),
      ...(apiKeyRequired ? { apiKeyRequired: true }  : {}),
    };
  }
}
