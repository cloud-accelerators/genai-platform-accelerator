import { Match, Template } from 'aws-cdk-lib/assertions';
import { addAcceleratorStacks } from '../lib/accelerator-app';
import { createTestApp, TEST_ENV } from './fixtures/stack-builder';
import { mockConfig } from './fixtures/mock-config';
import { AcceleratorConfig } from '../lib/config';

// Names that aren't per-deployment AWS resource names: the Knowledge Base data
// source (inside one deployment's own store), the Powertools service name and
// AgentCore Memory namespaces
const NOT_RESOURCE_NAMES = [
  /"accelerator-knowledge"/g,
  /"POWERTOOLS_SERVICE_NAME":"accelerator"/g,
  /\/accelerator\/(summaries|preferences|knowledge)\/\{sessionId\}/g,
];

function templates(appName: string, overrides = {}): Record<string, string> {
  const app = createTestApp();
  const stacks = addAcceleratorStacks(app, { ...mockConfig, ...overrides, appName }, 'test', TEST_ENV);
  return Object.fromEntries(Object.entries(stacks).map(
    ([key, stack]) => [key, JSON.stringify(Template.fromStack(stack).toJSON())]));
}

describe('resource names follow appName', () => {
  // Both vector store backends and the private network mode add their own named resources
  it.each([
    ['s3vectors with a Knowledge Base', { vectorStoreBackend: 's3vectors', enableBedrockKnowledgeBase: true }],
    ['opensearch', { vectorStoreBackend: 'opensearch' }],
  ])('no stack names anything accelerator-* with another appName (%s)', (_label, overrides) => {
    for (const [stack, json] of Object.entries(templates('genai-sandbox', overrides))) {
      const rest = NOT_RESOURCE_NAMES.reduce((text, pattern) => text.replace(pattern, ''), json);
      const found = rest.match(/[^"]{0,40}accelerator[-_][^"]{0,40}/g) ?? [];
      expect({ stack, found }).toEqual({ stack, found: [] });
    }
  });

  it('names resources after appName', () => {
    const all = Object.values(templates('genai-sandbox')).join('\n');
    expect(all).toContain('"TableName":"genai-sandbox-metrics"');
    expect(all).toContain('"FunctionName":"genai-sandbox-runtime-router"');
    expect(all).toContain('genai-sandbox-knowledge-123456789012-eu-west-1');
    // AgentCore names allow no hyphens
    expect(all).toContain('"AgentRuntimeName":"genai_sandbox_strands_agent"');
  });
});

describe('the semantic cache', () => {
  it('lets its Lambda query the table\'s index', () => {
    const { orchestration } = addAcceleratorStacks(createTestApp(), mockConfig, 'test', TEST_ENV);
    const policies = Object.values(Template.fromStack(orchestration).findResources('AWS::IAM::Policy'))
      .filter(p => JSON.stringify(p.Properties.Roles).includes('SemanticCacheFn'));
    const statements = policies.flatMap(p => p.Properties.PolicyDocument.Statement)
      .filter((s: { Action: unknown }) => JSON.stringify(s.Action).includes('dynamodb:Query'))
      .map((s: unknown) => JSON.stringify(s));
    expect(statements.some(s => /SemanticCacheTable[^}]*\}[^}]*\/index\/\*/.test(s))).toBe(true);
  });
});

describe('the production rules (deploymentType)', () => {
  const rules = (env: string, overrides: Partial<AcceleratorConfig>) => {
    const stacks = addAcceleratorStacks(
      createTestApp(), { ...mockConfig, deploymentType: undefined, ...overrides }, env, TEST_ENV);
    const [acl] = Object.values(Template.fromStack(stacks.security).findResources('AWS::WAFv2::WebACL'));
    const names = acl.Properties.Rules.map((r: { Name: string }) => r.Name);
    return {
      knownBadInputs: names.includes('AWSManagedRulesKnownBadInputsRuleSet'),
      ipReputation: names.includes('AWSManagedRulesAmazonIpReputationList'),
    };
  };
  const DEV = { knownBadInputs: false, ipReputation: false };
  const PROD = { knownBadInputs: true, ipReputation: true };

  it.each<[string, AcceleratorConfig['deploymentType'], typeof DEV]>([
    ['live', 'dev', DEV],
    ['prod', 'dev', DEV],
    ['dev', 'prod', PROD],
    // A test environment that mirrors production
    ['test', 'prod', PROD],
    // Left out: the production rules, even in an environment named dev
    ['dev', undefined, PROD],
  ])('an environment named %s with deploymentType %s', (env, deploymentType, expected) => {
    expect(rules(env, { deploymentType })).toEqual(expected);
  });

  it('refuses any other value', () => {
    expect(() => rules('dev', { deploymentType: 'production' as 'prod' })).toThrow(/deploymentType must be "dev" or "prod"/);
  });

  it('refuses to turn the WAF rule groups off when deploymentType is missing, even in dev', () => {
    expect(() => rules('dev', { enableWafThreatRules: false })).toThrow(/unless deploymentType is "dev"/);
  });
});

describe('log retention (logRetentionDays)', () => {
  const routers = { routed: { arn: 'arn:aws:bedrock:eu-west-1:123456789012:default-prompt-router/x' } };
  it.each<[string, Partial<AcceleratorConfig>, number]>([
    ['the default', {}, 90],
    ['another period, with invocation logging and a prompt router',
      { logRetentionDays: 30, enableInvocationLogging: true, promptRouters: routers }, 30],
    ['opensearch, with no managed agents', { vectorStoreBackend: 'opensearch', managedAgentRuntime: false }, 90],
  ])('every log group, and every Lambda, has it (%s)', (_label, overrides, days) => {
    const stacks = addAcceleratorStacks(createTestApp(), { ...mockConfig, ...overrides }, 'test', TEST_ENV);
    for (const [stack, built] of Object.entries(stacks)) {
      const template = Template.fromStack(built);
      const groups = template.findResources('AWS::Logs::LogGroup');
      for (const [id, group] of Object.entries(groups)) {
        expect({ stack, id, days: group.Properties?.RetentionInDays }).toEqual({ stack, id, days });
      }
      for (const [id, retention] of Object.entries(template.findResources('Custom::LogRetention'))) {
        expect({ stack, id, days: retention.Properties.RetentionInDays }).toEqual({ stack, id, days });
      }
      for (const [id, fn] of Object.entries(template.findResources('AWS::Lambda::Function'))) {
        // CDK's log retention Lambda sets a period on its own log group when it runs
        if (id.startsWith('LogRetention')) continue;
        const group = fn.Properties.LoggingConfig?.LogGroup?.Ref;
        expect({ stack, id, inStack: group in groups }).toEqual({ stack, id, inStack: true });
      }
    }
  });
});

describe('stack names follow appName', () => {
  it.each([
    ['genai-accelerator',  'GenaiAccelerator'],
    ['gen-ai-accelerator', 'GenAiAccelerator'],
    // The names stacks had before appName existed
    ['accelerator',        'Accelerator'],
  ])('%s gives %sFoundation-test and the rest', (appName, pascal) => {
    const stacks = addAcceleratorStacks(createTestApp(), { ...mockConfig, appName }, 'test', TEST_ENV);
    expect(Object.values(stacks).map(s => s.stackName)).toEqual(
      ['Foundation', 'ExampleTools', 'Security', 'ExampleFrontends', 'Knowledge', 'Orchestration', 'Observability', 'UseCases']
        .map(kind => `${pascal}${kind}-test`));
  });
});

describe('serviceNetwork public (ADR-021)', () => {
  // No VPC lookup context: a public deployment must synthesise without one
  const app = createTestApp();
  const stacks = addAcceleratorStacks(
    app, { ...mockConfig, serviceNetwork: 'public', vpcId: undefined, privateSubnetIds: undefined,
      availabilityZones: undefined }, 'test', TEST_ENV);

  it('builds every stack with no Lambda in a VPC and no security group', () => {
    for (const stack of Object.values(stacks)) {
      const template = Template.fromStack(stack);
      const inVpc = Object.values(template.findResources('AWS::Lambda::Function'))
        .filter((fn: any) => fn.Properties.VpcConfig);
      expect({ stack: stack.stackName, inVpc }).toEqual({ stack: stack.stackName, inVpc: [] });
      template.resourceCountIs('AWS::EC2::SecurityGroup', 0);
    }
  });

  it('runs the AgentCore Runtime on the public network', () => {
    Template.fromStack(stacks.orchestration).hasResourceProperties('AWS::BedrockAgentCore::Runtime', {
      NetworkConfiguration: { NetworkMode: 'PUBLIC' },
    });
  });
});

describe('serviceNetwork vpc (ADR-021)', () => {
  // Every platform Lambda in every stack runs in the VPC, except the authorizers,
  // which handle only tokens and fetch signing keys from the internet (ADR-009).
  // CDK's own custom resource handlers have no function name and are left out.
  const AUTHORIZERS = ['accelerator-ws-authorizer', 'accelerator-oidc-authorizer'];

  it.each([
    ['cognito', {}],
    ['oidc', { authMode: 'oidc', oidcIssuerUrl: 'https://login.example.com/v2.0', oidcAudience: 'api' }],
  ] as [string, Partial<AcceleratorConfig>][])('puts every platform Lambda but the authorizers in the VPC (%s)', (_label, overrides) => {
    const stacks = addAcceleratorStacks(createTestApp(), { ...mockConfig, ...overrides }, 'test', TEST_ENV);
    const outside: string[] = [];
    let inside = 0;
    for (const stack of Object.values(stacks)) {
      for (const fn of Object.values(Template.fromStack(stack).findResources('AWS::Lambda::Function')) as any[]) {
        const name = fn.Properties.FunctionName;
        if (!name || AUTHORIZERS.includes(name)) continue;
        if (fn.Properties.VpcConfig?.SubnetIds?.length === 2) inside++; else outside.push(name);
      }
    }
    expect(outside).toEqual([]);
    expect(inside).toBeGreaterThan(20);
  });

  it('runs the AgentCore Runtime on the public network with agentcoreInVpc false, keeping the Lambdas in the VPC', () => {
    const stacks = addAcceleratorStacks(createTestApp(), { ...mockConfig, agentcoreInVpc: false }, 'test', TEST_ENV);
    const orchestration = Template.fromStack(stacks.orchestration);
    orchestration.hasResourceProperties('AWS::BedrockAgentCore::Runtime', {
      NetworkConfiguration: { NetworkMode: 'PUBLIC' },
    });
    orchestration.hasResourceProperties('AWS::Lambda::Function', {
      FunctionName: 'accelerator-runtime-router', VpcConfig: Match.objectLike({ SubnetIds: mockConfig.privateSubnetIds }),
    });
  });

  it('runs the AgentCore Runtime in the VPC with its own security group, not the Lambdas\'', () => {
    const stacks = addAcceleratorStacks(createTestApp(), mockConfig, 'test', TEST_ENV);
    const runtime = Object.values(Template.fromStack(stacks.orchestration)
      .findResources('AWS::BedrockAgentCore::Runtime'))[0] as any;
    const config = runtime.Properties.NetworkConfiguration;
    expect(config.NetworkMode).toBe('VPC');
    expect(config.NetworkModeConfig.Subnets).toEqual(mockConfig.privateSubnetIds);
    const groups = JSON.stringify(config.NetworkModeConfig.SecurityGroups);
    expect(groups).toContain('AgentCoreSecurityGroup');
    expect(groups).not.toContain('LambdaSecurityGroup');
  });

  it('runs the managed-agent harness on the same network as the AgentCore Runtime', () => {
    const stacks = addAcceleratorStacks(createTestApp(), mockConfig, 'test', TEST_ENV);
    const harness = Object.values(Template.fromStack(stacks.orchestration)
      .findResources('AWS::BedrockAgentCore::Harness'))[0] as any;
    const config = harness.Properties.Environment.AgentCoreRuntimeEnvironment.NetworkConfiguration;
    expect(config.NetworkMode).toBe('VPC');
    expect(config.NetworkModeConfig.Subnets).toEqual(mockConfig.privateSubnetIds);
    const groups = JSON.stringify(config.NetworkModeConfig.SecurityGroups);
    expect(groups).toContain('AgentCoreSecurityGroup');
    expect(groups).not.toContain('LambdaSecurityGroup');
  });

  it('lets the harness pull its managed image from private ECR when it runs in the VPC', () => {
    const pulls = (cfg: typeof mockConfig) => {
      const stacks = addAcceleratorStacks(createTestApp(), cfg, 'test', TEST_ENV);
      return JSON.stringify(Object.values(Template.fromStack(stacks.orchestration).findResources('AWS::IAM::Policy'))
        .filter(p => JSON.stringify(p.Properties.Roles).includes('ManagedAgentHarnessRole')));
    };
    const inVpc = pulls(mockConfig);
    expect(inVpc).toContain('ecr:BatchGetImage');
    expect(inVpc).toContain('ecr:GetAuthorizationToken');
    expect(inVpc).toContain(':*:repository/harness-*');
    expect(pulls({ ...mockConfig, agentcoreInVpc: false })).not.toContain('ecr:');
  });
});

describe('metrics service name', () => {
  // The alarms select on the service dimension, so a function with another
  // POWERTOOLS_SERVICE_NAME would be invisible to them
  it('every Lambda and the AgentCore Runtime publish as service "accelerator"', () => {
    const all = Object.values(templates('genai-sandbox')).join('\n');
    const values = [...all.matchAll(/"POWERTOOLS_SERVICE_NAME":("[^"]*"|\{[^}]*\})/g)].map(m => m[1]);
    expect(values.length).toBeGreaterThan(20);
    expect(new Set(values)).toEqual(new Set(['"accelerator"']));

    const runtime = JSON.stringify(Template.fromStack(addAcceleratorStacks(
      createTestApp(), mockConfig, 'test', TEST_ENV).orchestration)
      .findResources('AWS::BedrockAgentCore::Runtime'));
    expect(runtime).toContain('"POWERTOOLS_SERVICE_NAME":"accelerator"');
  });
});

describe('template text is ASCII', () => {
  // CloudFormation stores non-ASCII characters in a template as "?", so an em dash
  // in a description shows as "?" in the console and as a change in every cdk diff.
  // The one exception is kept because changing it would replace the published
  // prompt version, which the hr-assistant registry entry points to.
  const ALLOWED = new Set(['v1 — initial release']);

  it.each([
    ['default settings', {}],
    ['every optional feature', {
      networkMode: 'private-alb-waf', albCertificateArn: 'arn:aws:acm:eu-west-1:123456789012:certificate/x',
      vectorStoreBackend: 'opensearch', enableBedrockKnowledgeBase: true, enableInvocationLogging: true,
    }],
  ] as [string, Partial<AcceleratorConfig>][])('has no non-ASCII strings outside the allowed list (%s)', (_label, overrides) => {
    const stacks = addAcceleratorStacks(createTestApp(), { ...mockConfig, ...overrides }, 'test', TEST_ENV);
    const found: string[] = [];
    const walk = (value: unknown, path: string): void => {
      if (typeof value === 'string') {
        if ([...value].some(c => c.charCodeAt(0) > 127) && !ALLOWED.has(value)) found.push(`${path}: ${value.slice(0, 60)}`);
      } else if (value && typeof value === 'object') {
        for (const [key, child] of Object.entries(value)) walk(child, `${path}.${key}`);
      }
    };
    for (const [name, stack] of Object.entries(stacks)) walk(Template.fromStack(stack).toJSON(), name);
    expect(found).toEqual([]);
  });
});

describe('kmsEncryptionKey create', () => {
  const stacks = addAcceleratorStacks(createTestApp(), { ...mockConfig, kmsEncryptionKey: 'create' }, 'test', TEST_ENV);
  // The KMS actions in the policies of the roles whose logical IDs contain `role`
  const kmsActions = (stack: keyof typeof stacks, role: string): string[] =>
    Object.values(Template.fromStack(stacks[stack]!).findResources('AWS::IAM::Policy'))
      .filter(p => JSON.stringify(p.Properties.Roles).includes(role))
      .flatMap(p => p.Properties.PolicyDocument.Statement)
      .flatMap((s: { Action: string | string[] }) => [s.Action].flat())
      .filter(action => action.startsWith('kms:'));

  it('lets the Lambdas use the key for the stores they read and write', () => {
    expect(kmsActions('orchestration', 'IngestionFn')).toEqual(expect.arrayContaining(['kms:Decrypt']));
    expect(kmsActions('orchestration', 'RuntimeRouter')).toEqual(expect.arrayContaining(['kms:Decrypt', 'kms:GenerateDataKey*']));
  });

  it('lets the review workflow save a correction to the encrypted feedback bucket', () => {
    expect(kmsActions('orchestration', 'HitlStateMachine')).toEqual(expect.arrayContaining(['kms:GenerateDataKey*']));
  });

  // The policy documents of the roles whose logical IDs contain `role`, as one string
  const policiesOf = (stack: keyof typeof stacks, role: string): string => JSON.stringify(
    Object.values(Template.fromStack(stacks[stack]!).findResources('AWS::IAM::Policy'))
      .filter(p => JSON.stringify(p.Properties.Roles).includes(role))
      .map(p => p.Properties.PolicyDocument));

  it('lets the Lambdas that search or write vectors use the key, only through S3 Vectors', () => {
    for (const [stack, role] of [['knowledge', 'InboundRag'], ['orchestration', 'IngestionFn']] as const) {
      expect(policiesOf(stack, role)).toContain(`"kms:ViaService":"s3vectors.${TEST_ENV.region}.amazonaws.com"`);
    }
  });

  it('lets the Lambdas and the agent runtime that use AgentCore Memory use the key, only through AgentCore', () => {
    for (const role of ['RuntimeRouter', 'AgentCoreExecutionRole', 'Sessions']) {
      expect({ role, uses: policiesOf('orchestration', role).includes(
        `"kms:ViaService":"bedrock-agentcore.${TEST_ENV.region}.amazonaws.com"`) }).toEqual({ role, uses: true });
    }
  });

  it('lets the use cases stack write registry entries to the encrypted table', () => {
    expect(kmsActions('useCases', 'AWS679f53fac002430cb0da5b7982bd2287')).toEqual(
      expect.arrayContaining(['kms:Encrypt', 'kms:Decrypt']));
  });
});

describe('kmsEncryptionKey aws-managed', () => {
  it('gives no role KMS permissions for the stores', () => {
    const stacks = addAcceleratorStacks(createTestApp(), mockConfig, 'test', TEST_ENV);
    for (const [stack, role] of [['orchestration', 'HitlStateMachine'], ['orchestration', 'IngestionFn'],
      ['useCases', 'AWS679f53fac002430cb0da5b7982bd2287']] as const) {
      const actions = Object.values(Template.fromStack(stacks[stack]!).findResources('AWS::IAM::Policy'))
        .filter(p => JSON.stringify(p.Properties.Roles).includes(role))
        .flatMap(p => JSON.stringify(p.Properties.PolicyDocument).match(/kms:[A-Za-z*]+/g) ?? []);
      expect({ role, actions }).toEqual({ role, actions: [] });
    }
  });
});
