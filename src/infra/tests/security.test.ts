import { Template, Match } from 'aws-cdk-lib/assertions';
import { AcceleratorSecurityStack } from '../lib/stacks/security';
import { FoundationOutputs } from '../lib/stacks/foundation';
import { AcceleratorConfig } from '../lib/config';
import { mockConfig } from './fixtures/mock-config';
import { createTestApp } from './fixtures/stack-builder';

function buildStack(configOverrides: Partial<AcceleratorConfig> = {}, wafThreatRules = false): Template {
  const app = createTestApp();
  const stack = new AcceleratorSecurityStack(app, 'TestSecurity', {
    config: { ...mockConfig, ...configOverrides },
    tags: { Environment: 'test', Owner: 'test' },
    foundationOutputs: {} as unknown as FoundationOutputs,
    wafThreatRules,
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

    it('denies signing to everyone but the two signer roles, and denies nothing else', () => {
      const keys = template.findResources('AWS::KMS::Key', { Properties: { KeySpec: 'ECC_NIST_P256' } });
      const statements = Object.values(keys)[0].Properties.KeyPolicy.Statement as {
        Effect: string; Action: string; Principal: unknown; Condition?: Record<string, Record<string, unknown[]>> }[];
      const denies = statements.filter(st => st.Effect === 'Deny');
      expect(denies).toHaveLength(1);
      expect(denies[0]).toMatchObject({ Action: 'kms:Sign', Principal: { AWS: '*' } });
      const roles = denies[0].Condition!.ArnNotEquals['aws:PrincipalArn'];
      expect(roles).toHaveLength(2);
      expect(JSON.stringify(roles)).toContain('role/accelerator-agent-dispatcher-signer');
      expect(JSON.stringify(roles)).toContain('role/accelerator-pipeline-executor-signer');
      // The account still manages the key
      expect(statements.some(st => st.Effect === 'Allow' && st.Action === 'kms:*')).toBe(true);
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

  describe('Hosted sign-in for browser UIs', () => {
    it('creates the Cognito domain in cognito mode, for any browser UI', () => {
      template.resourceCountIs('AWS::Cognito::UserPoolDomain', 1);
      template.hasOutput('CognitoHostedUiDomain', {});
    });

    it('gives its own app client no sign-in page or callback URLs: each UI brings its own client', () => {
      const clients = Object.values(template.findResources('AWS::Cognito::UserPoolClient'));
      expect(clients).toHaveLength(1);
      const props = (clients[0] as any).Properties;
      expect(props.CallbackURLs).toBeUndefined();
      expect(props.AllowedOAuthFlows).toBeUndefined();
      expect(props.AllowedOAuthFlowsUserPoolClient).toBe(false);
    });

    it('has no domain in another auth mode', () => {
      buildStack({ authMode: 'iam' }).resourceCountIs('AWS::Cognito::UserPoolDomain', 0);
    });

    it("uses an existing pool's domain when its prefix is set, and has none without it", () => {
      const withPrefix = buildStack({ cognitoUserPoolId: 'eu-west-2_abc', cognitoUserPoolDomainPrefix: 'theirs' });
      withPrefix.resourceCountIs('AWS::Cognito::UserPoolDomain', 0);
      withPrefix.hasOutput('CognitoHostedUiDomain', { Value: { 'Fn::Join': ['', ['https://theirs.auth.', { Ref: 'AWS::Region' }, '.amazoncognito.com']] } });
      expect(Object.keys(buildStack({ cognitoUserPoolId: 'eu-west-2_abc' }).findOutputs('CognitoHostedUiDomain'))).toEqual([]);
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

    it('adds the known bad inputs and IP reputation groups only when asked, with AWS\'s own actions', () => {
      const rules = (t: Template) =>
        Object.values(t.findResources('AWS::WAFv2::WebACL'))[0].Properties.Rules as any[];
      const groups = ['AWSManagedRulesKnownBadInputsRuleSet', 'AWSManagedRulesAmazonIpReputationList'];
      expect(rules(template).filter(r => groups.includes(r.Name))).toEqual([]);

      // With Bot Control too: every rule's priority must be different
      const all = rules(buildStack({ enableBotControl: true }, true));
      const added = all.filter(r => groups.includes(r.Name));
      expect(added.map(r => r.Name)).toEqual(groups);
      for (const rule of added) {
        expect(rule.OverrideAction).toEqual({ None: {} });
        expect(rule.Statement).toEqual({ ManagedRuleGroupStatement: { VendorName: 'AWS', Name: rule.Name } });
      }
      expect(new Set(all.map(r => r.Priority)).size).toBe(all.length);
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

    it('has no grounding check (ADR-026), and keeps every other policy', () => {
      const [guardrail] = Object.values(template.findResources('AWS::Bedrock::Guardrail'))
        .filter(g => g.Properties.Name === 'accelerator-guardrail');
      expect(Object.keys(guardrail.Properties).filter(key => key.endsWith('PolicyConfig')).sort())
        .toEqual(['ContentPolicyConfig', 'SensitiveInformationPolicyConfig', 'TopicPolicyConfig']);
    });

    it("gives the judge a guardrail that only looks for prompt attacks, so it's charged for nothing else", () => {
      const [guardrail] = Object.values(template.findResources('AWS::Bedrock::Guardrail'))
        .filter(g => g.Properties.Name === 'accelerator-judge-guardrail');
      expect(Object.keys(guardrail.Properties).filter(key => key.endsWith('PolicyConfig'))).toEqual(['ContentPolicyConfig']);
      expect(guardrail.Properties.ContentPolicyConfig.FiltersConfig)
        .toEqual([{ Type: 'PROMPT_ATTACK', InputStrength: 'MEDIUM', OutputStrength: 'NONE' }]);
    });

    // No other policy, or personal details in documents would be masked and every check would cost more
    it('checks passages and tool results with a guardrail that only looks for prompt attacks, at its strictest', () => {
      const [guardrail] = Object.values(template.findResources('AWS::Bedrock::Guardrail'))
        .filter(g => g.Properties.Name === 'accelerator-content-guardrail');
      expect(Object.keys(guardrail.Properties).filter(key => key.endsWith('PolicyConfig'))).toEqual(['ContentPolicyConfig']);
      expect(guardrail.Properties.ContentPolicyConfig.FiltersConfig)
        .toEqual([{ Type: 'PROMPT_ATTACK', InputStrength: 'HIGH', OutputStrength: 'NONE' }]);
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
