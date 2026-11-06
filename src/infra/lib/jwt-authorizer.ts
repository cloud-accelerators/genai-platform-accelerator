import * as cdk from "aws-cdk-lib";
import * as lambda from "aws-cdk-lib/aws-lambda";
import * as logs from "aws-cdk-lib/aws-logs";
import { Construct } from "constructs";
import { AcceleratorFunction } from "./constructs/accelerator-function";
import { POWERTOOLS_LAYER_ARN } from "./powertools-layer";
import { serviceCode } from "./service-code";
import { METRICS_SERVICE } from "./metrics";

/** Settings for {@link jwtAuthorizerFunction}. */
export interface JwtAuthorizerProps {
  /** Function name, e.g. accelerator-oidc-authorizer. */
  functionName: string;
  /** Token issuer URL; the JWKS is read from `${issuerUrl}/.well-known/jwks.json`. */
  issuerUrl: string;
  /** Expected `aud` claim: the app client or registration ID. */
  audience: string;
  /** How long API Gateway caches an authorizer result, in seconds. */
  cacheTtlSeconds: number;
}

/**
 * A Lambda that validates JWTs against an issuer's JWKS, built from
 * `src/services/oidc-authorizer`. Used as the REST API's token authorizer in
 * the oidc auth mode, and as the WebSocket API's $connect authorizer in the
 * cognito and oidc modes, which reads the token from a query parameter.
 */
export function jwtAuthorizerFunction(scope: Construct, id: string, props: JwtAuthorizerProps): AcceleratorFunction {
  const stack = cdk.Stack.of(scope);
  return new AcceleratorFunction(scope, id, {
    functionName: props.functionName,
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
      lambda.LayerVersion.fromLayerVersionArn(scope, `${id}PowertoolsLayer`, POWERTOOLS_LAYER_ARN(stack)),
    ],
    environment: {
      POWERTOOLS_SERVICE_NAME: METRICS_SERVICE,
      POWERTOOLS_LOG_LEVEL:    "INFO",
      OIDC_ISSUER_URL:         props.issuerUrl,
      OIDC_AUDIENCE:           props.audience,
      JWKS_CACHE_TTL_SECONDS:  String(props.cacheTtlSeconds),
    },
  });
}
