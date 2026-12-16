import * as cdk from "aws-cdk-lib";
import { partitionOf } from "../partition";
import * as apigateway from "aws-cdk-lib/aws-apigateway";
import * as cognito from "aws-cdk-lib/aws-cognito";
import * as ec2 from "aws-cdk-lib/aws-ec2";
import * as iam from "aws-cdk-lib/aws-iam";
import * as kms from "aws-cdk-lib/aws-kms";
import * as logs from "aws-cdk-lib/aws-logs";
import * as wafv2 from "aws-cdk-lib/aws-wafv2";
import { Construct } from "constructs";
import { AcceleratorConfig, accessSettings, logRetentionDays } from "../config";
import { encryptServiceLogGroup } from "../log-groups";
import { jwtAuthorizerFunction } from "../jwt-authorizer";
import { resourceNames } from "../names";
import { acknowledge } from "../nag";

/** Props for {@link AcceleratorApi}. */
export interface AcceleratorApiProps {
  config: AcceleratorConfig;
  userPool: cognito.IUserPool;
  wafAclArn: string;
  /** The execute-api VPC endpoint. Required in the private network modes, unused in `regional-waf`. */
  executeApiVpcEndpointId?: string;
  /** The deployment's key (`kmsEncryptionKey`), for the execution log group API Gateway creates; unset for AWS-managed keys. */
  dataKey?: kms.IKey;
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
    const names = resourceNames(config);

    // ── API Gateway ──────────────────────────────────────────────────────────
    // networkMode controls endpoint type and WAF placement:
    //   regional-waf    — REGIONAL + WAF on API GW, reachable from outside the VPC
    //   private         — PRIVATE + no WAF + sourceVpce resource policy
    //   private-alb-waf — PRIVATE + no WAF on API GW (WAF is on the internal ALB
    //                     provisioned in the Orchestration stack)
    const { networkMode } = config;

    const apiLogGroup = new logs.LogGroup(this, "ApiAccessLogs", {
      logGroupName: `/${names.prefix}/api-access`,
    });

    const executeApiVpcEndpointId = props.executeApiVpcEndpointId;
    if (networkMode !== "regional-waf" && !executeApiVpcEndpointId) {
      throw new Error(`networkMode ${networkMode} needs the execute-api VPC endpoint, but none was passed`);
    }

    const api = new apigateway.RestApi(this, "AcceleratorApi", {
      restApiName: names.name("api"),
      description: `GenAI Platform Accelerator API (${networkMode})`,
      endpointConfiguration: networkMode === "regional-waf"
        ? { types: [apigateway.EndpointType.REGIONAL] }
        : {
          types: [apigateway.EndpointType.PRIVATE],
          vpcEndpoints: [ec2.InterfaceVpcEndpoint.fromInterfaceVpcEndpointAttributes(
            this, "ExecuteApiEndpointRef", { vpcEndpointId: executeApiVpcEndpointId!, port: 443 },
          )],
        },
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
                "aws:sourceVpce": executeApiVpcEndpointId,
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
        allowMethods: ["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allowHeaders: ["Content-Type", "Authorization", "X-Idempotency-Key", "X-Api-Key"],
      },
    });
    acknowledge(api, {
      "AwsSolutions-APIG2": "Every handler validates its own request body and returns a 400 the client can act on",
      "AwsSolutions-IAM4[Policy::arn:<AWS::Partition>:iam::aws:policy/service-role/AmazonAPIGatewayPushToCloudWatchLogs]":
        "API Gateway's account-level role for writing access and execution logs, which CDK creates with this " +
        "AWS managed policy",
    });

    // API Gateway creates the execution log group itself and keeps its logs
    // forever. This sets how long they're kept, whether or not it exists yet
    const executionLogGroupName = `API-Gateway-Execution-Logs_${api.restApiId}/${api.deploymentStage.stageName}`;
    const executionLogRetention = new logs.LogRetention(this, "ExecutionLogRetention", {
      logGroupName: executionLogGroupName,
      retention: logRetentionDays(config),
    });
    encryptServiceLogGroup(this, "ExecutionLogKey", executionLogGroupName, props.dataKey, executionLogRetention);

    // Errors API Gateway returns itself (a 401 from the authorizer, a 403 from WAF or
    // the resource policy, a 429 from throttling) need the CORS header too, or a
    // browser hides the status code from the page.
    for (const [id, type] of [
      ["Default4xx", apigateway.ResponseType.DEFAULT_4XX],
      ["Default5xx", apigateway.ResponseType.DEFAULT_5XX],
    ] as const) {
      api.addGatewayResponse(id, {
        type,
        responseHeaders: { "Access-Control-Allow-Origin": "'*'" },
      });
    }

    // WAF association — only supported on REGIONAL endpoints (AWS limitation)
    if (networkMode === "regional-waf") {
      new wafv2.CfnWebACLAssociation(this, "WafApiAssociation", {
        resourceArn: `arn:${partitionOf(stack)}:apigateway:${stack.region}::/restapis/${api.restApiId}/stages/${api.deploymentStage.stageName}`,
        webAclArn: props.wafAclArn,
      });
    } else {
      acknowledge(api, {
        "AwsSolutions-APIG3": "A private API, reachable only through the execute-api VPC endpoint its resource " +
          "policy names; with private-alb-waf, WAF is on the internal load balancer in front of it",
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
        const oidcFn = jwtAuthorizerFunction(this, "OidcAuthorizerFn", {
          functionName:    names.name("oidc-authorizer"),
          issuerUrl:       config.oidcIssuerUrl,
          audience:        config.oidcAudience,
          cacheTtlSeconds: cacheTtl,
          groupsClaim:     accessSettings(config).oidcGroupsClaim,
        });
        authorizationType = apigateway.AuthorizationType.CUSTOM;
        acknowledge(api, {
          "AwsSolutions-COG4": "authMode oidc: a Lambda authorizer checks the identity provider's tokens",
        });
        authorizer = new apigateway.TokenAuthorizer(this, "OidcAuthorizer", {
          handler: oidcFn,
          authorizerName: names.name("oidc-auth"),
          identitySource: "method.request.header.Authorization",
          resultsCacheTtl: cdk.Duration.seconds(cacheTtl),
        });
        break;
      }
      case "iam":
        authorizationType = apigateway.AuthorizationType.IAM;
        acknowledge(api, {
          "AwsSolutions-COG4": "authMode iam: callers sign each request with SigV4, and IAM decides access",
        });
        break;
      case "api-key": {
        authorizationType = apigateway.AuthorizationType.NONE;
        apiKeyRequired = true;
        acknowledge(api, {
          "AwsSolutions-APIG4": "authMode api-key: every method needs an API key, mapped to groups by principalGroups",
          "AwsSolutions-COG4": "authMode api-key: every method needs an API key, mapped to groups by principalGroups",
        });
        const usagePlan = api.addUsagePlan("UsagePlan", {
          name: names.name("usage-plan"),
          throttle: { rateLimit: 100, burstLimit: 200 },
        });
        usagePlan.addApiStage({ stage: api.deploymentStage });
        const apiKey = api.addApiKey("ApiKey", { apiKeyName: names.name("api-key") });
        usagePlan.addApiKey(apiKey);
        new cdk.CfnOutput(stack, "ApiKeyId", {
          value: apiKey.keyId,
          exportName: names.name("api-key-id"),
          description: "Retrieve value: aws apigateway get-api-key --api-key {id} --include-value",
        });
        break;
      }
      default: // "cognito"
        authorizationType = apigateway.AuthorizationType.COGNITO;
        authorizer = new apigateway.CognitoUserPoolsAuthorizer(this, "CognitoAuthorizer", {
          cognitoUserPools: [props.userPool],
          authorizerName: names.name("cognito-auth"),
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
