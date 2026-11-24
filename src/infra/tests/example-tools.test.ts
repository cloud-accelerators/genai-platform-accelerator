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
});
