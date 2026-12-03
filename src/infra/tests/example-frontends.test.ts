import * as cdk from 'aws-cdk-lib';
import * as cognito from 'aws-cdk-lib/aws-cognito';
import { Template } from 'aws-cdk-lib/assertions';
import { addAcceleratorStacks } from '../lib/accelerator-app';
import { AcceleratorExampleFrontendsStack, EXAMPLE_FRONTEND_URLS } from '../lib/stacks/example-frontends';
import { SecurityOutputs } from '../lib/stacks/security';
import { mockConfig } from './fixtures/mock-config';
import { createTestApp } from './fixtures/stack-builder';

function build(): Template {
  const app = createTestApp();
  const security = new cdk.Stack(app, 'Security');
  // A template must have a resource, or synth warns; the stack only holds the user pool's stand-in
  new cdk.CfnWaitConditionHandle(security, 'Placeholder');
  const stack = new AcceleratorExampleFrontendsStack(app, 'TestExampleFrontends', {
    config: mockConfig,
    tags: { Environment: 'test' },
    securityOutputs: {
      userPool: cognito.UserPool.fromUserPoolId(security, 'UserPool', 'eu-west-1_mockpool'),
    } as unknown as SecurityOutputs,
  });
  return Template.fromStack(stack);
}

describe('AcceleratorExampleFrontendsStack', () => {
  const template = build();

  it("gives the example UIs an app client of their own on the platform's pool, for the hosted sign-in page", () => {
    template.resourceCountIs('AWS::Cognito::UserPoolClient', 1);
    template.hasResourceProperties('AWS::Cognito::UserPoolClient', {
      UserPoolId: 'eu-west-1_mockpool',
      ClientName: 'accelerator-example-frontends',
      GenerateSecret: false,
      AllowedOAuthFlows: ['code'],
      AllowedOAuthScopes: ['openid', 'email'],
      CallbackURLs: EXAMPLE_FRONTEND_URLS,
      LogoutURLs: EXAMPLE_FRONTEND_URLS,
      SupportedIdentityProviders: ['COGNITO'],
    });
    template.hasOutput('ExampleFrontendsClientId', {});
  });

  it('lists the ports the example UIs run on', () => {
    expect(EXAMPLE_FRONTEND_URLS).toEqual(['http://localhost:5173/', 'http://localhost:5174/']);
  });

  it('is only part of a deployment in the cognito auth mode', () => {
    const env = { account: '123456789012', region: 'eu-west-1' };
    const names = (authMode: string, extra = {}) => Object.keys(addAcceleratorStacks(
      createTestApp(), { ...mockConfig, authMode, ...extra } as any, 'test', env));
    expect(names('cognito')).toContain('exampleFrontends');
    expect(names('iam')).not.toContain('exampleFrontends');
  });
});
