import * as cdk from 'aws-cdk-lib';
import { Template, Match } from 'aws-cdk-lib/assertions';
import { AcceleratorSecurityStack } from '../lib/stacks/security';
import { FoundationOutputs } from '../lib/stacks/foundation';
import { AcceleratorConfig } from '../lib/config';
import { mockConfig } from './fixtures/mock-config';

function buildStack(configOverrides: Partial<AcceleratorConfig> = {}): Template {
  const app = new cdk.App();
  const stack = new AcceleratorSecurityStack(app, 'TestSecurity', {
    config: { ...mockConfig, ...configOverrides },
    tags: { Environment: 'test', Owner: 'test' },
    foundationOutputs: {} as unknown as FoundationOutputs,
  });
  return Template.fromStack(stack);
}

describe('AcceleratorSecurityStack', () => {
  let template: Template;

  beforeAll(() => {
    template = buildStack();
  });

  describe('Caller assertion key (ADR-025)', () => {
    it('creates an asymmetric signing key, named by its alias', () => {
      template.hasResourceProperties('AWS::KMS::Key', {
        KeySpec: 'ECC_NIST_P256',
        KeyUsage: 'SIGN_VERIFY',
        PendingWindowInDays: 7,
      });
      template.hasResourceProperties('AWS::KMS::Alias', { AliasName: 'alias/accelerator-caller-assertion' });
    });

    it('schedules the key for deletion with the stack, since it protects no stored data', () => {
      const keys = template.findResources('AWS::KMS::Key', { Properties: { KeySpec: 'ECC_NIST_P256' } });
      expect(Object.values(keys)[0].DeletionPolicy).toBe('Delete');
    });
  });

  describe('Cognito User Pool', () => {
    it('creates a user pool with MFA required', () => {
      template.hasResourceProperties('AWS::Cognito::UserPool', {
        UserPoolName: 'accelerator-users',
        MfaConfiguration: 'ON',
        AdminCreateUserConfig: { AllowAdminCreateUserOnly: true },
      });
    });

    it('enforces a strong password policy', () => {
      template.hasResourceProperties('AWS::Cognito::UserPool', {
        Policies: {
          PasswordPolicy: Match.objectLike({
            MinimumLength: 12,
            RequireLowercase: true,
            RequireUppercase: true,
            RequireNumbers: true,
            RequireSymbols: true,
          }),
        },
      });
    });

    it('creates a user pool client with SRP auth only', () => {
      template.hasResourceProperties('AWS::Cognito::UserPoolClient', {
        ExplicitAuthFlows: Match.arrayWith(['ALLOW_USER_SRP_AUTH']),
        PreventUserExistenceErrors: 'ENABLED',
      });
    });

    it('user pool client does not enable plain password auth', () => {
      const clients = template.findResources('AWS::Cognito::UserPoolClient');
      for (const [, resource] of Object.entries(clients)) {
        const flows: string[] = (resource as any).Properties?.ExplicitAuthFlows ?? [];
        expect(flows).not.toContain('ALLOW_USER_PASSWORD_AUTH');
      }
    });
  });

  describe('Hosted sign-in for browser UIs (frontendUrls)', () => {
    const urls = ['http://localhost:5173/', 'http://localhost:5174/'];

    it("has no Cognito domain by default, and keeps CDK's placeholder callback", () => {
      template.resourceCountIs('AWS::Cognito::UserPoolDomain', 0);
      template.hasResourceProperties('AWS::Cognito::UserPoolClient', {
        CallbackURLs: ['https://example.com'],
      });
    });

    it('creates the domain and lists the URLs as callback and sign-out URLs', () => {
      const t = buildStack({ frontendUrls: urls });
      t.resourceCountIs('AWS::Cognito::UserPoolDomain', 1);
      t.hasResourceProperties('AWS::Cognito::UserPoolClient', {
        AllowedOAuthFlows: ['code'],
        AllowedOAuthScopes: ['openid', 'email'],
        CallbackURLs: urls,
        LogoutURLs: urls,
        SupportedIdentityProviders: ['COGNITO'],
      });
      t.hasOutput('CognitoHostedUiDomain', {});
    });

    it('refuses frontendUrls without cognito auth', () => {
      expect(() => buildStack({ frontendUrls: urls, authMode: 'iam' })).toThrow(/authMode 'cognito'/);
    });

    it('needs the domain prefix with an existing user pool', () => {
      expect(() => buildStack({ frontendUrls: urls, cognitoUserPoolId: 'eu-west-2_abc' }))
        .toThrow(/cognitoUserPoolDomainPrefix/);
    });
  });

  describe('WAF Web ACL', () => {
    it('creates a regional WAF ACL with default allow', () => {
      template.hasResourceProperties('AWS::WAFv2::WebACL', {
        Name: 'accelerator-waf',
        Scope: 'REGIONAL',
        DefaultAction: { Allow: {} },
      });
    });

    it('includes the common rule set but not Bot Control by default', () => {
      const [acl] = Object.values(template.findResources('AWS::WAFv2::WebACL'));
      const names = acl.Properties.Rules.map((r: { Name: string }) => r.Name);
      expect(names).toContain('AWSManagedRulesCommonRuleSet');
      expect(names).not.toContain('AWSManagedRulesBotControlRuleSet');
    });

    it('enableBotControl adds Bot Control with HTTP libraries counted, not blocked', () => {
      const botTemplate = buildStack({ enableBotControl: true });
      botTemplate.hasResourceProperties('AWS::WAFv2::WebACL', {
        Rules: Match.arrayWith([Match.objectLike({
          Name: 'AWSManagedRulesBotControlRuleSet',
          Statement: { ManagedRuleGroupStatement: Match.objectLike({
            RuleActionOverrides: [{ Name: 'CategoryHttpLibrary', ActionToUse: { Count: {} } }],
          }) },
        })]),
      });
    });

    it('common rule set is a managed AWS rule group', () => {
      template.hasResourceProperties('AWS::WAFv2::WebACL', {
        Rules: Match.arrayWith([
          Match.objectLike({
            Name: 'AWSManagedRulesCommonRuleSet',
            Statement: {
              ManagedRuleGroupStatement: {
                VendorName: 'AWS',
                Name: 'AWSManagedRulesCommonRuleSet',
              },
            },
          }),
        ]),
      });
    });

    it('counts the common rule set\'s 8 KB body limit instead of blocking, so handlers set the limits', () => {
      template.hasResourceProperties('AWS::WAFv2::WebACL', {
        Rules: Match.arrayWith([
          Match.objectLike({
            Name: 'AWSManagedRulesCommonRuleSet',
            Statement: {
              ManagedRuleGroupStatement: Match.objectLike({
                RuleActionOverrides: [{ Name: 'SizeRestrictions_BODY', ActionToUse: { Count: {} } }],
              }),
            },
          }),
        ]),
      });
    });

    it('includes a rate-limit rule set to block at 1000 requests per IP', () => {
      template.hasResourceProperties('AWS::WAFv2::WebACL', {
        Rules: Match.arrayWith([
          Match.objectLike({
            Name: 'RateLimitPerIp',
            Action: { Block: {} },
            Statement: {
              RateBasedStatement: {
                Limit: 1000,
                AggregateKeyType: 'IP',
              },
            },
          }),
        ]),
      });
    });
  });

  describe('API Gateway', () => {
    it('does not own the REST API (it lives in Orchestration — see accelerator-api.test.ts)', () => {
      template.resourceCountIs('AWS::ApiGateway::RestApi', 0);
    });
  });

  describe('Bedrock Guardrail', () => {
    it('creates a Bedrock guardrail with content policy', () => {
      template.hasResourceProperties('AWS::Bedrock::Guardrail', {
        Name: 'accelerator-guardrail',
        ContentPolicyConfig: Match.objectLike({
          FiltersConfig: Match.arrayWith([
            Match.objectLike({ Type: 'SEXUAL',  OutputStrength: 'HIGH' }),
            Match.objectLike({ Type: 'HATE',    OutputStrength: 'HIGH' }),
          ]),
        }),
      });
    });

    it('PII block config reflects mock config settings', () => {
      template.hasResourceProperties('AWS::Bedrock::Guardrail', {
        SensitiveInformationPolicyConfig: Match.objectLike({
          PiiEntitiesConfig: Match.arrayWith([
            Match.objectLike({ Type: 'US_SOCIAL_SECURITY_NUMBER', Action: 'BLOCK' }),
          ]),
        }),
      });
    });

    it('anonymises PII in questions only, never in answers', () => {
      template.hasResourceProperties('AWS::Bedrock::Guardrail', {
        SensitiveInformationPolicyConfig: Match.objectLike({
          PiiEntitiesConfig: Match.arrayWith([
            Match.objectLike({ Action: 'ANONYMIZE', InputAction: 'ANONYMIZE', InputEnabled: true,
                               OutputAction: 'NONE', OutputEnabled: false }),
          ]),
        }),
      });
    });

    it('grounding checks use the CloudFormation ContextualGroundingPolicyConfig property', () => {
      template.hasResourceProperties('AWS::Bedrock::Guardrail', {
        ContextualGroundingPolicyConfig: {
          FiltersConfig: Match.arrayWith([
            Match.objectLike({ Type: 'GROUNDING' }),
            Match.objectLike({ Type: 'RELEVANCE' }),
          ]),
        },
      });
    });
  });
});

describe('Cognito role groups (ADR-023)', () => {
  const groupNames = (template: Template) =>
    Object.values(template.findResources('AWS::Cognito::UserPoolGroup'))
      .map((g: any) => g.Properties.GroupName).sort();

  it('creates the default administrator and reviewer groups in a new user pool', () => {
    expect(groupNames(buildStack())).toEqual(['admins', 'reviewers']);
  });

  it('creates the configured groups, once each', () => {
    expect(groupNames(buildStack({ adminGroups: ['platform-admins', 'ops'], reviewerGroups: ['hr-reviewers', 'ops'] })))
      .toEqual(['hr-reviewers', 'ops', 'platform-admins']);
  });

  it('leaves an existing user pool\'s groups to its owner', () => {
    expect(groupNames(buildStack({ cognitoUserPoolId: 'eu-west-2_abc' }))).toEqual([]);
  });
});
