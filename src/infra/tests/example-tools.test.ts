import { Match, Template } from 'aws-cdk-lib/assertions';
import { AcceleratorExampleToolsStack } from '../lib/stacks/example-tools';
import { mockConfig } from './fixtures/mock-config';
import { buildFoundationStack, createTestApp, TEST_ENV, TEST_TAGS } from './fixtures/stack-builder';

function build(config: typeof mockConfig = mockConfig): Template {
  const app = createTestApp();
  const foundation = buildFoundationStack(app, config);
  const stack = new AcceleratorExampleToolsStack(app, 'TestExampleTools', {
    env: TEST_ENV,
    config,
    tags: TEST_TAGS,
    foundationOutputs: foundation.outputs,
  });
  return Template.fromStack(stack);
}

describe('AcceleratorExampleToolsStack', () => {
  const t = build();

  it('creates a Gateway that signs callers in with IAM', () => {
    t.hasResourceProperties('AWS::BedrockAgentCore::Gateway', {
      Name: 'accelerator-example-gateway',
      AuthorizerType: 'AWS_IAM',
      ProtocolType: 'MCP',
    });
  });

  it("keeps every tool Lambda's results out of X-Ray traces", () => {
    const variables = Object.values(t.findResources('AWS::Lambda::Function'))
      .map(fn => fn.Properties.Environment?.Variables ?? {})
      .filter(v => v.POWERTOOLS_SERVICE_NAME);
    expect(variables.length).toBeGreaterThanOrEqual(2);
    variables.forEach(v => expect(v.POWERTOOLS_TRACER_CAPTURE_RESPONSE).toBe('false'));
  });

  describe('the user-specific tool (ADR-025)', () => {
    it('is a staff-records target that allows only the baggage header the caller assertion travels in', () => {
      t.hasResourceProperties('AWS::BedrockAgentCore::GatewayTarget', {
        Name: 'staff-records',
        MetadataConfiguration: { AllowedRequestHeaders: ['baggage'] },
      });
      expect(JSON.stringify(t.findResources('AWS::BedrockAgentCore::GatewayTarget'))).toContain('get_my_staff_number');
    });

    it('leaves office-hours, which serves everyone, without the header', () => {
      const targets = t.findResources('AWS::BedrockAgentCore::GatewayTarget', { Properties: { Name: 'office-hours' } });
      expect(Object.values(targets)[0].Properties.MetadataConfiguration).toBeUndefined();
    });

    it('lets the tool Lambda check assertions only through the key\'s alias', () => {
      t.hasResourceProperties('AWS::IAM::Policy', {
        PolicyDocument: { Statement: Match.arrayWith([Match.objectLike({
          Sid: 'VerifyCallerAssertion',
          Action: 'kms:Verify',
          Condition: { StringEquals: { 'kms:RequestAlias': 'alias/accelerator-caller-assertion' } },
        })]) },
      });
      t.hasResourceProperties('AWS::Lambda::Function', {
        FunctionName: 'accelerator-example-gateway-tool',
        Environment: { Variables: Match.objectLike({
          CALLER_ASSERTION_KEY: 'alias/accelerator-caller-assertion', RESOURCE_PREFIX: 'accelerator' }) },
      });
    });
  });

  it('lets its Gateway invoke example tool Lambdas other stacks add, by name', () => {
    t.hasResourceProperties('AWS::IAM::Policy', {
      PolicyDocument: { Statement: Match.arrayWith([Match.objectLike({
        Sid: 'InvokeOtherStacksExampleTools',
        Action: 'lambda:InvokeFunction',
        Resource: Match.arrayWith([`arn:aws:lambda:${'eu-west-1'}:123456789012:function:accelerator-example-tool-*`]),
      })]) },
    });
  });

  it('registers the office hours Lambda as its office-hours target', () => {
    t.hasResourceProperties('AWS::BedrockAgentCore::GatewayTarget', { Name: 'office-hours' });
    expect(JSON.stringify(t.findResources('AWS::BedrockAgentCore::GatewayTarget'))).toContain('get_office_hours');
  });

  it('runs the tool Lambda in the VPC, publishing metrics under the platform service name', () => {
    t.hasResourceProperties('AWS::Lambda::Function', {
      FunctionName: 'accelerator-example-gateway-tool',
      VpcConfig: Match.objectLike({ SubnetIds: mockConfig.privateSubnetIds }),
      Environment: { Variables: Match.objectLike({ POWERTOOLS_SERVICE_NAME: 'accelerator' }) },
    });
  });

  it('outputs the Gateway ID for agentcoreGatewayId', () => {
    t.hasOutput('ExampleGatewayId', { Description: Match.stringLikeRegexp('agentcoreGatewayId') });
  });

  it('runs the tool Lambda outside any VPC with serviceNetwork public', () => {
    const pub = build({ ...mockConfig, serviceNetwork: 'public', vpcId: undefined, privateSubnetIds: undefined,
      availabilityZones: undefined });
    pub.hasResourceProperties('AWS::Lambda::Function', {
      FunctionName: 'accelerator-example-gateway-tool',
      VpcConfig: Match.absent(),
    });
  });

  describe('mock MCP server', () => {
    it('runs on a public function URL, checking an API key from its own secret', () => {
      t.hasResourceProperties('AWS::Lambda::Url', { AuthType: 'NONE' });
      t.hasResourceProperties('AWS::SecretsManager::Secret', {
        Name: 'accelerator-example-mcp-server-api-key',
        GenerateSecretString: Match.objectLike({ ExcludePunctuation: true }),
      });
      t.hasResourceProperties('AWS::Lambda::Function', {
        FunctionName: 'accelerator-example-mcp-server',
        Environment: { Variables: Match.objectLike({
          API_KEY_SECRET_ARN: Match.anyValue(), POWERTOOLS_SERVICE_NAME: 'accelerator' }) },
      });
      const reads = Object.values(t.findResources('AWS::IAM::Policy'))
        .flatMap((p: any) => p.Properties.PolicyDocument.Statement)
        .filter((st: any) => JSON.stringify(st.Action).includes('secretsmanager:GetSecretValue'));
      // The server's role, and the Gateway's, which reads the key it sends as a Bearer token
      expect(reads).toHaveLength(2);
    });

    it('is also the Gateway\'s MCP server target expenses-rates, sent the key as a Bearer token', () => {
      t.hasResourceProperties('AWS::BedrockAgentCore::GatewayTarget', {
        Name: 'expenses-rates',
        TargetConfiguration: { Mcp: { McpServer: { Endpoint: Match.anyValue() } } },
        CredentialProviderConfigurations: [Match.objectLike({
          CredentialProviderType: 'API_KEY',
          CredentialProvider: { ApiKeyCredentialProvider: Match.objectLike({
            CredentialLocation: 'HEADER', CredentialParameterName: 'Authorization', CredentialPrefix: 'Bearer ' }) },
        })],
      });
    });

    it('fills the Gateway\'s credential provider from the secret, so the key is never in the template', () => {
      const provider = Object.values(t.findResources('AWS::BedrockAgentCore::ApiKeyCredentialProvider'))[0] as any;
      expect(provider.Properties.Name).toBe('accelerator-example-mcp-server-key');
      expect(JSON.stringify(provider.Properties.ApiKey)).toContain('{{resolve:secretsmanager:');
    });

    it('outputs a ready-made mcpServers entry named expenses-rates, with the key as a secret header', () => {
      const output = JSON.stringify(t.findOutputs('ExampleMcpServerConfig'));
      expect(output).toContain('expenses-rates');
      expect(output).toContain('x-api-key');
      expect(output).toContain('secret');
      t.hasOutput('ExampleMcpServerUrl', {});
    });
  });
});
