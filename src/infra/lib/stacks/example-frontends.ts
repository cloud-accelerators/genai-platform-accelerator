import * as cdk from "aws-cdk-lib";
import * as cognito from "aws-cdk-lib/aws-cognito";
import { Construct } from "constructs";
import { AcceleratorConfig } from "../config";
import { resourceNames } from "../names";
import { SecurityOutputs } from "./security";

interface Props extends cdk.StackProps {
  config: AcceleratorConfig;
  tags: Record<string, string>;
  securityOutputs: SecurityOutputs;
}

/**
 * Where the example UIs in `src/frontend` run: `hitl-review` on port 5173 and
 * `use-case-chat` on 5174, as their Vite settings fix them. To sign in to a
 * hosted copy, add its `https://` address here and deploy this stack.
 */
export const EXAMPLE_FRONTEND_URLS = ["http://localhost:5173/", "http://localhost:5174/"];

/**
 * The example UIs' Cognito app client, for dev and test deployments in the
 * cognito auth mode; skip this stack in production.
 *
 * Every browser UI gets an app client of its own on the platform's user pool,
 * holding the addresses Cognito may send a signed-in user back to. The platform
 * has none for browser UIs: it owns the pool and the hosted sign-in domain, and
 * whoever builds a UI creates its client, as this stack does for the examples.
 * The REST API and the WebSocket API accept an ID token from any of the pool's
 * app clients, so a new UI needs no platform change or redeploy.
 *
 * `src/scripts/frontend_config.py` reads the client ID from the
 * `ExampleFrontendsClientId` output.
 */
export class AcceleratorExampleFrontendsStack extends cdk.Stack {
  constructor(scope: Construct, id: string, props: Props) {
    super(scope, id, props);
    Object.entries(props.tags).forEach(([k, v]) => cdk.Tags.of(this).add(k, v));
    const names = resourceNames(props.config);

    const client = new cognito.UserPoolClient(this, "ExampleFrontendsClient", {
      userPool: props.securityOutputs.userPool,
      userPoolClientName: names.name("example-frontends"),
      // A single-page app can't keep a secret
      generateSecret: false,
      oAuth: {
        flows: { authorizationCodeGrant: true },
        scopes: [cognito.OAuthScope.OPENID, cognito.OAuthScope.EMAIL],
        callbackUrls: EXAMPLE_FRONTEND_URLS,
        logoutUrls: EXAMPLE_FRONTEND_URLS,
      },
      supportedIdentityProviders: [cognito.UserPoolClientIdentityProvider.COGNITO],
      idTokenValidity: cdk.Duration.hours(1),
      accessTokenValidity: cdk.Duration.hours(1),
      refreshTokenValidity: cdk.Duration.days(7),
      preventUserExistenceErrors: true,
    });

    new cdk.CfnOutput(this, "ExampleFrontendsClientId", {
      value: client.userPoolClientId,
      description: "The example UIs' app client (cognitoClientId in their config.js)",
    });
  }
}
