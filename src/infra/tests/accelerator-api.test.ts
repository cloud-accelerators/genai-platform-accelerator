import * as cdk from 'aws-cdk-lib';
import * as apigateway from 'aws-cdk-lib/aws-apigateway';
import * as cognito from 'aws-cdk-lib/aws-cognito';
import { Template, Match } from 'aws-cdk-lib/assertions';
import { AcceleratorApi } from '../lib/constructs/accelerator-api';
import { AcceleratorConfig } from '../lib/config';
import { mockConfig } from './fixtures/mock-config';
import { TEST_ENV, createTestApp } from './fixtures/stack-builder';

function build(
  overrides: Partial<AcceleratorConfig> = {},
  executeApiVpcEndpointId: string | null = 'vpce-mock',
): { template: Template; construct: AcceleratorApi } {
  const app = createTestApp();
  const stack = new cdk.Stack(app, 'TestApi', { env: TEST_ENV });
  const userPool = new cognito.UserPool(stack, 'Pool');
  const construct = new AcceleratorApi(stack, 'Api', {
    config: { ...mockConfig, ...overrides },
    userPool,
    wafAclArn: 'arn:aws:wafv2:eu-west-1:123456789012:regional/webacl/accelerator-waf/abc',
    executeApiVpcEndpointId: executeApiVpcEndpointId ?? undefined,
  });
  // Orchestration normally adds the routes; one route satisfies CDK's
  // "authorizer must be attached" and "API must have a method" checks.
  construct.api.root.addMethod('GET', new apigateway.MockIntegration(), construct.methodOptions);
  return { template: Template.fromStack(stack), construct };
}

describe('AcceleratorApi', () => {
  describe('cognito + regional-waf (default)', () => {
    const { template, construct } = build();

    it('creates a REST API with access logging enabled', () => {
      template.hasResourceProperties('AWS::ApiGateway::Stage', {
        StageName: 'v1',
        AccessLogSetting: Match.objectLike({ DestinationArn: Match.anyValue() }),
      });
    });

    it('has an access log group, and sets how long its execution logs are kept', () => {
      template.hasResourceProperties('AWS::Logs::LogGroup', { LogGroupName: '/accelerator/api-access' });
      // API Gateway makes this group, so it isn't in the stack
      const [retention] = Object.values(template.findResources('Custom::LogRetention'));
      expect(retention.Properties.RetentionInDays).toBe(90);
      expect(JSON.stringify(retention.Properties.LogGroupName)).toMatch(/API-Gateway-Execution-Logs_.*AcceleratorApi/);
    });

    it('has no VPC-only resource policy, so callers outside the VPC can reach it', () => {
      const [api] = Object.values(template.findResources('AWS::ApiGateway::RestApi'));
      expect(api.Properties.Policy).toBeUndefined();
      expect(api.Properties.EndpointConfiguration).toEqual({ Types: ['REGIONAL'] });
    });

    it('associates the WAF ACL with the API stage', () => {
      template.resourceCountIs('AWS::WAFv2::WebACLAssociation', 1);
    });

    it('allows browser preflight for every method the routes use', () => {
      template.hasResourceProperties('AWS::ApiGateway::Method', {
        HttpMethod: 'OPTIONS',
        AuthorizationType: 'NONE',
        Integration: Match.objectLike({
          IntegrationResponses: [Match.objectLike({
            ResponseParameters: Match.objectLike({
              'method.response.header.Access-Control-Allow-Methods': "'GET,POST,PUT,DELETE,OPTIONS'",
            }),
          })],
        }),
      });
    });

    it("adds the CORS header to API Gateway's own 4xx and 5xx responses", () => {
      for (const type of ['DEFAULT_4XX', 'DEFAULT_5XX']) {
        template.hasResourceProperties('AWS::ApiGateway::GatewayResponse', {
          ResponseType: type,
          ResponseParameters: { 'gatewayresponse.header.Access-Control-Allow-Origin': "'*'" },
        });
      }
    });

    it('creates a Cognito authorizer and exposes it via methodOptions', () => {
      template.hasResourceProperties('AWS::ApiGateway::Authorizer', {
        Type: 'COGNITO_USER_POOLS',
        Name: 'accelerator-cognito-auth',
      });
      expect(construct.methodOptions.authorizationType).toBe(apigateway.AuthorizationType.COGNITO);
      expect(construct.methodOptions.authorizer).toBeDefined();
    });
  });

  it('private mode skips the WAF association', () => {
    const { template } = build({ networkMode: 'private' });
    template.resourceCountIs('AWS::WAFv2::WebACLAssociation', 0);
  });

  it('private mode denies requests that do not come through the VPC endpoint', () => {
    const { template } = build({ networkMode: 'private' });
    template.hasResourceProperties('AWS::ApiGateway::RestApi', {
      Policy: Match.objectLike({
        Statement: Match.arrayWith([Match.objectLike({
          Effect: 'Deny',
          Condition: { StringNotEquals: { 'aws:sourceVpce': Match.anyValue() } },
        })]),
      }),
    });
  });

  it('regional-waf needs no execute-api VPC endpoint (Foundation creates none)', () => {
    expect(() => build({}, null)).not.toThrow();
  });

  it('private mode refuses to build without the execute-api VPC endpoint', () => {
    expect(() => build({ networkMode: 'private' }, null)).toThrow(/execute-api VPC endpoint/);
  });

  it('iam mode uses SigV4 with no authorizer', () => {
    const { template, construct } = build({ authMode: 'iam' });
    expect(construct.methodOptions.authorizationType).toBe(apigateway.AuthorizationType.IAM);
    expect(construct.methodOptions.authorizer).toBeUndefined();
    template.resourceCountIs('AWS::ApiGateway::Authorizer', 0);
  });

  it('api-key mode requires an API key and creates a usage plan', () => {
    const { template, construct } = build({ authMode: 'api-key' });
    expect(construct.methodOptions.apiKeyRequired).toBe(true);
    template.resourceCountIs('AWS::ApiGateway::UsagePlan', 1);
    template.hasOutput('ApiKeyId', { Export: { Name: 'accelerator-api-key-id' } });
  });
});

describe('AcceleratorApi oidc authorizer groups (ADR-023)', () => {
  const oidc = { authMode: 'oidc' as const, oidcIssuerUrl: 'https://login.example.com/t/v2.0', oidcAudience: 'api' };

  it('reads the groups claim, by default "groups"', () => {
    build(oidc).template.hasResourceProperties('AWS::Lambda::Function', {
      FunctionName: 'accelerator-oidc-authorizer',
      Environment: { Variables: Match.objectLike({ OIDC_GROUPS_CLAIM: 'groups' }) },
    });
  });

  it('reads the configured oidcGroupsClaim', () => {
    build({ ...oidc, oidcGroupsClaim: 'roles' }).template.hasResourceProperties('AWS::Lambda::Function', {
      FunctionName: 'accelerator-oidc-authorizer',
      Environment: { Variables: Match.objectLike({ OIDC_GROUPS_CLAIM: 'roles' }) },
    });
  });
});
