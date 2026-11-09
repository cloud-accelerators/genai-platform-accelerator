import * as cdk from 'aws-cdk-lib';
import { Template } from 'aws-cdk-lib/assertions';
import { addAcceleratorStacks } from '../lib/accelerator-app';
import { createTestApp, TEST_ENV } from './fixtures/stack-builder';
import { mockConfig } from './fixtures/mock-config';

// Names that aren't per-deployment AWS resource names: the S3 Vectors default
// index and the Knowledge Base data source (both inside one deployment's own
// store), the Powertools service name and AgentCore Memory namespaces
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

describe('stack names follow appName', () => {
  it.each([
    ['genai-accelerator',  'GenaiAccelerator'],
    ['gen-ai-accelerator', 'GenAiAccelerator'],
    // The names stacks had before appName existed
    ['accelerator',        'Accelerator'],
  ])('%s gives %sFoundation-test and the rest', (appName, pascal) => {
    const stacks = addAcceleratorStacks(createTestApp(), { ...mockConfig, appName }, 'test', TEST_ENV);
    expect(Object.values(stacks).map(s => s.stackName)).toEqual(
      ['Foundation', 'Security', 'Knowledge', 'Orchestration', 'Observability', 'UseCases']
        .map(kind => `${pascal}${kind}-test`));
  });
});

describe('serviceNetwork public (ADR-021)', () => {
  // No VPC lookup context: a public deployment must synthesise without one
  const app = new cdk.App();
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
