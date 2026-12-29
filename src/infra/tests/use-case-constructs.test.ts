import * as cdk from 'aws-cdk-lib';
import * as dynamodb from 'aws-cdk-lib/aws-dynamodb';
import * as lambda from 'aws-cdk-lib/aws-lambda';
import * as s3 from 'aws-cdk-lib/aws-s3';
import { Template } from 'aws-cdk-lib/assertions';
import { ExampleGatewayTool, ManagedAgentUseCase, MultiAgentPipeline, SimpleRagUseCase, StrandsUseCase } from '../lib/constructs';
import { resourceNames } from '../lib/names';
import { accessAttributes, listingAttributes } from '../lib/constructs/use-case-registry-entry';
import { TEST_ENV, createTestApp } from './fixtures/stack-builder';

// Each use case construct writes its human review setting to the registry,
// on unless the construct turns it off
function build(enableHitlEscalation?: boolean): Template {
  const app = createTestApp();
  const stack = new cdk.Stack(app, 'TestUseCases', { env: TEST_ENV });
  const registryTable = new dynamodb.Table(stack, 'Registry', {
    partitionKey: { name: 'useCaseId', type: dynamodb.AttributeType.STRING },
  });
  const knowledgeBucket = new s3.Bucket(stack, 'Knowledge');

  new SimpleRagUseCase(stack, 'Rag', {
    useCaseId: 'rag-test', displayName: 'Rag', description: 'd', allowedGroups: ['*'],
    registryTable, knowledgeBucket, enableHitlEscalation,
  });
  new StrandsUseCase(stack, 'Agent', {
    useCaseId: 'agent-test', displayName: 'Agent', description: 'd', allowedGroups: ['*'],
    systemPrompt: 'p', allowedTools: ['*'], registryTable, enableHitlEscalation,
    sharedEnv: { RESOURCE_PREFIX: 'accelerator', INBOUND_RAG_FN: 'accelerator-inbound-rag' },
  });
  new MultiAgentPipeline(stack, 'Pipeline', {
    useCaseId: 'pipeline-test', displayName: 'Pipeline', description: 'd', allowedGroups: ['*'],
    pipeline: [{ stepId: 's', useCaseId: 'rag-test', description: 'd' }],
    registryTable, enableHitlEscalation,
  });
  return Template.fromStack(stack);
}

const layer = (stack: cdk.Stack, id: string): lambda.ILayerVersion =>
  lambda.LayerVersion.fromLayerVersionArn(stack, id, `arn:aws:lambda:${TEST_ENV.region}:${TEST_ENV.account}:layer:${id}:1`);

describe('use case constructs: an agent Lambda may call only the allowed models', () => {
  function agentPolicy(sharedEnv: Record<string, string>): string {
    const app = createTestApp();
    const stack = new cdk.Stack(app, 'Agents', { env: TEST_ENV });
    const registryTable = new dynamodb.Table(stack, 'Registry', {
      partitionKey: { name: 'useCaseId', type: dynamodb.AttributeType.STRING },
    });
    new StrandsUseCase(stack, 'Agent', {
      useCaseId: 'agent-test', displayName: 'Agent', description: 'd', allowedGroups: ['*'],
      handlerPath: '../services/use-cases/research-assistant', registryTable,
      powertoolsLayer: layer(stack, 'Powertools'), sharedUtilsLayer: layer(stack, 'Utils'),
      sharedEnv: { RESOURCE_PREFIX: 'accelerator', INBOUND_RAG_FN: 'accelerator-inbound-rag', ...sharedEnv },
    });
    return JSON.stringify(Template.fromStack(stack).findResources('AWS::IAM::Policy'));
  }

  it('any model without an allowed list', () => {
    expect(agentPolicy({})).toContain('foundation-model/*');
  });

  it('only the allowed models and the embedding model with one', () => {
    const policy = agentPolicy({
      ALLOWED_MODEL_IDS: JSON.stringify(['eu.anthropic.claude-sonnet-4-6']),
      EMBEDDING_MODEL_ID: 'amazon.titan-embed-text-v2:0',
    });
    expect(policy).not.toContain('foundation-model/*');
    expect(policy).toContain('foundation-model/anthropic.claude-sonnet-4-6');
    expect(policy).toContain('foundation-model/amazon.titan-embed-text-v2:0');
  });
});

describe('use case constructs: the content check', () => {
  function checked(enableContentCheck?: boolean): string[] {
    const stack = new cdk.Stack(createTestApp(), 'Checked', { env: TEST_ENV });
    const registryTable = new dynamodb.Table(stack, 'Registry', {
      partitionKey: { name: 'useCaseId', type: dynamodb.AttributeType.STRING },
    });
    const common = { displayName: 'd', description: 'd', allowedGroups: ['*'], registryTable, enableContentCheck };
    new SimpleRagUseCase(stack, 'Rag', { ...common, useCaseId: 'rag', knowledgeBucket: new s3.Bucket(stack, 'Bucket') });
    new StrandsUseCase(stack, 'Agent', { ...common, useCaseId: 'agent', systemPrompt: 'p', allowedTools: [],
      sharedEnv: { RESOURCE_PREFIX: 'accelerator', INBOUND_RAG_FN: 'accelerator-inbound-rag' } });
    new ManagedAgentUseCase(stack, 'Managed', { ...common, useCaseId: 'managed', systemPrompt: 'p' });
    return records(Template.fromStack(stack));
  }

  it('goes into every record when given', () => {
    const all = checked(true);
    expect(all).toHaveLength(3);
    all.forEach((record) => expect(record).toMatch(/enableContentCheck\\?":\{\\?"BOOL\\?":true/));
  });

  it('is left out otherwise, so it stays off', () => {
    checked().forEach((record) => expect(record).not.toContain('enableContentCheck'));
  });
});

const records = (template: Template): string[] =>
  Object.values(template.findResources('Custom::AcceleratorUseCaseRegistry'))
    .map((r) => JSON.stringify(r.Properties.Create));

describe('use case constructs: human review', () => {
  it('turn human review on by default', () => {
    const all = records(build());
    expect(all).toHaveLength(3);
    for (const record of all) {
      expect(record).toMatch(/enableHitlEscalation\\?":\{\\?"BOOL\\?":true/);
    }
  });

  it('turn it off when enableHitlEscalation is false', () => {
    for (const record of records(build(false))) {
      expect(record).toMatch(/enableHitlEscalation\\?":\{\\?"BOOL\\?":false/);
    }
  });
});

describe('SimpleRagUseCase: streaming and maximums', () => {
  const record = (props: { enableStreaming?: boolean; ragTopK?: number }): string => {
    const stack = new cdk.Stack(createTestApp(), 'TestStreaming', { env: TEST_ENV });
    new SimpleRagUseCase(stack, 'Rag', {
      useCaseId: 'rag-test', displayName: 'Rag', description: 'd', allowedGroups: ['*'],
      registryTable: new dynamodb.Table(stack, 'Registry', {
        partitionKey: { name: 'useCaseId', type: dynamodb.AttributeType.STRING },
      }),
      knowledgeBucket: new s3.Bucket(stack, 'Knowledge'), ...props,
    });
    return records(Template.fromStack(stack))[0];
  };

  it('refuses a ragTopK above the maximum', () => {
    expect(record({ ragTopK: 50 })).toContain('50');
    expect(() => record({ ragTopK: 51 })).toThrow('ragTopK must be a whole number from 1 to 50. Got 51');
  });

  it('leaves the record as it was when enableStreaming is not set', () => {
    expect(record({})).not.toContain('enableStreaming');
  });

  it.each([true, false])('puts enableStreaming: %s in the record', (enableStreaming) => {
    expect(record({ enableStreaming })).toMatch(
      new RegExp(`enableStreaming\\\\?":\\{\\\\?"BOOL\\\\?":${enableStreaming}`));
  });
});

describe('MultiAgentPipeline: semantic cache', () => {
  const pipelineRecord = (enableSemanticCache?: boolean): string => {
    const app = createTestApp();
    const stack = new cdk.Stack(app, 'TestPipeline', { env: TEST_ENV });
    const registryTable = new dynamodb.Table(stack, 'Registry', {
      partitionKey: { name: 'useCaseId', type: dynamodb.AttributeType.STRING },
    });
    new MultiAgentPipeline(stack, 'Pipeline', {
      useCaseId: 'pipeline-test', displayName: 'Pipeline', description: 'd', allowedGroups: ['*'],
      pipeline: [{ stepId: 's', useCaseId: 'rag-test', description: 'd' }],
      registryTable, enableSemanticCache,
    });
    return records(Template.fromStack(stack))[0];
  };

  it('turns the cache on by default', () => {
    expect(pipelineRecord()).toMatch(/enableSemanticCache\\?":\{\\?"BOOL\\?":true/);
  });

  it('turns it off when enableSemanticCache is false', () => {
    expect(pipelineRecord(false)).toMatch(/enableSemanticCache\\?":\{\\?"BOOL\\?":false/);
  });
});

describe('use case constructs: use case ID', () => {
  const register = (useCaseId: string) => {
    const app = createTestApp();
    const stack = new cdk.Stack(app, 'TestId', { env: TEST_ENV });
    const registryTable = new dynamodb.Table(stack, 'Registry', {
      partitionKey: { name: 'useCaseId', type: dynamodb.AttributeType.STRING },
    });
    new MultiAgentPipeline(stack, 'Pipeline', {
      useCaseId, displayName: 'P', description: 'd', allowedGroups: ['*'],
      pipeline: [{ stepId: 's', useCaseId: 'rag-test', description: 'd' }],
      registryTable,
    });
  };

  it('accepts lowercase letters, numbers and hyphens', () => {
    expect(() => register('hr-policy-with-summary')).not.toThrow();
  });

  it.each(['HR_Assistant', 'hr assistant', 'hr', '-hr-assistant'])('rejects %s at synth', (useCaseId) => {
    expect(() => register(useCaseId)).toThrow(/must be 3-63 lowercase letters/);
  });
});

describe('use case constructs: who may ask them', () => {
  it('write allowedGroups into the registry record', () => {
    expect(accessAttributes('hr', { allowedGroups: ['hr-staff', 'hr-managers'] })).toEqual({
      allowedGroups: { L: [{ S: 'hr-staff' }, { S: 'hr-managers' }] },
    });
    expect(accessAttributes('faq', { allowedGroups: ['*'] })).toEqual({ allowedGroups: { L: [{ S: '*' }] } });
  });

  it('refuse allowedGroups the registry API would refuse', () => {
    expect(() => accessAttributes('hr', { allowedGroups: [] })).toThrow(/hr: allowedGroups must be a non-empty list/);
    expect(() => accessAttributes('hr', { allowedGroups: [' '] })).toThrow(/allowedGroups/);
    expect(() => accessAttributes('hr', { allowedGroups: ['x'.repeat(257)] })).toThrow(/allowedGroups/);
    expect(() => accessAttributes('hr', { allowedGroups: ['*', 'hr-staff'] })).toThrow(/can't mix "\*" with groups/);
  });

  it('pass them through every construct into the registry record', () => {
    const written = records(build(true));
    expect(written).toHaveLength(3);
    for (const record of written) expect(record).toMatch(/allowedGroups/);
  });
});

describe('use case constructs: knowledge index rules', () => {
  type RagProps = { knowledgeIndexName?: string; vectorStoreBackend?: 's3vectors' | 'bedrock-kb' };
  // Each use case in its own stack, as the rules apply across the whole app
  const app = () => createTestApp();
  const rag = (scope: cdk.App, useCaseId: string, allowedGroups: string[], props: RagProps = {}) => {
    const stack = new cdk.Stack(scope, `Stack-${useCaseId}`, { env: TEST_ENV });
    new SimpleRagUseCase(stack, 'Rag', {
      useCaseId, displayName: 'R', description: 'd', allowedGroups, ...props,
      registryTable: new dynamodb.Table(stack, 'Registry', {
        partitionKey: { name: 'useCaseId', type: dynamodb.AttributeType.STRING },
      }),
      knowledgeBucket: new s3.Bucket(stack, 'Knowledge'),
    });
  };

  it('reserve no index name', () => {
    expect(() => rag(app(), 'hr-main', ['*'], { knowledgeIndexName: 'accelerator-knowledge' })).not.toThrow();
    expect(() => rag(app(), 'default', ['*'])).not.toThrow();
  });

  it('refuse sharing an index with a use case other groups may ask, in any stack of the app', () => {
    const scope = app();
    rag(scope, 'hr-main', ['hr-staff'], { knowledgeIndexName: 'hr-docs' });
    expect(() => rag(scope, 'hr-open', ['*'], { knowledgeIndexName: 'hr-docs' }))
      .toThrow(/hr-open: the index hr-docs is also used by hr-main, which different groups may ask/);
    expect(() => rag(scope, 'hr-other', ['finance'], { knowledgeIndexName: 'hr-docs' })).toThrow(/also used by hr-main/);
  });

  it('let use cases with the same groups, in any order, share an index', () => {
    const scope = app();
    rag(scope, 'hr-main', ['hr-staff', 'hr-managers'], { knowledgeIndexName: 'hr-docs' });
    expect(() => rag(scope, 'hr-staging', ['hr-managers', 'hr-staff'], { knowledgeIndexName: 'hr-docs' }))
      .not.toThrow();
    rag(scope, 'faq', ['*']);
    expect(() => rag(scope, 'faq-staging', ['*'], { knowledgeIndexName: 'faq' })).not.toThrow();
  });

  it('compare only use cases on the same backend, counting an unset one as possibly the same', () => {
    const scope = app();
    rag(scope, 'hr-main', ['hr-staff'], { knowledgeIndexName: 'hr-docs', vectorStoreBackend: 's3vectors' });
    expect(() => rag(scope, 'hr-kb', ['*'], { knowledgeIndexName: 'hr-docs', vectorStoreBackend: 'bedrock-kb' }))
      .not.toThrow();
    expect(() => rag(scope, 'hr-default', ['finance'], { knowledgeIndexName: 'hr-docs' })).toThrow(/also used by hr-kb, hr-main/);
  });

  it('keep each app separate', () => {
    rag(app(), 'hr-main', ['hr-staff'], { knowledgeIndexName: 'hr-docs' });
    expect(() => rag(app(), 'hr-open', ['*'], { knowledgeIndexName: 'hr-docs' })).not.toThrow();
  });
});

describe('use case constructs: how chat UIs list them', () => {
  it('write suggested questions and userFacing when given, and leave them out otherwise', () => {
    expect(listingAttributes('hr', { suggestedQuestions: ['How much leave?'], userFacing: false })).toEqual({
      suggestedQuestions: { L: [{ S: 'How much leave?' }] }, userFacing: { BOOL: false },
    });
    expect(listingAttributes('hr', {})).toEqual({});
  });

  it('refuse suggested questions the registry API would refuse', () => {
    expect(() => listingAttributes('hr', { suggestedQuestions: ['a', 'b', 'c', 'd', 'e'] }))
      .toThrow(/hr: suggestedQuestions must be up to 4 questions/);
    expect(() => listingAttributes('hr', { suggestedQuestions: [' '] })).toThrow(/suggestedQuestions/);
    expect(() => listingAttributes('hr', { suggestedQuestions: ['x'.repeat(201)] })).toThrow(/suggestedQuestions/);
  });

  it('pass them through every construct into the registry record', () => {
    const app = createTestApp();
    const stack = new cdk.Stack(app, 'TestListing', { env: TEST_ENV });
    const registryTable = new dynamodb.Table(stack, 'Registry', {
      partitionKey: { name: 'useCaseId', type: dynamodb.AttributeType.STRING },
    });
    new SimpleRagUseCase(stack, 'Rag', {
      useCaseId: 'rag-test', displayName: 'Rag', description: 'd', allowedGroups: ['*'], registryTable,
      knowledgeBucket: new s3.Bucket(stack, 'Knowledge'), userFacing: false,
    });
    new MultiAgentPipeline(stack, 'Pipeline', {
      useCaseId: 'pipeline-test', displayName: 'Pipeline', description: 'd', allowedGroups: ['*'], registryTable,
      pipeline: [{ stepId: 's', useCaseId: 'rag-test', description: 'd' }],
      suggestedQuestions: ['How much leave?'],
    });
    const [rag, pipeline] = records(Template.fromStack(stack));
    expect(rag).toMatch(/userFacing\\?":\{\\?"BOOL\\?":false/);
    expect(pipeline).toContain('How much leave?');
  });
});


describe('StrandsUseCase: tools per use case', () => {
  const agent = (props: { allowedTools?: string[]; handlerPath?: string }) => {
    const app = createTestApp();
    const stack = new cdk.Stack(app, 'TestAgent', { env: TEST_ENV });
    const registryTable = new dynamodb.Table(stack, 'Registry', {
      partitionKey: { name: 'useCaseId', type: dynamodb.AttributeType.STRING },
    });
    new StrandsUseCase(stack, 'Agent', {
      useCaseId: 'agent-test', displayName: 'Agent', description: 'd', allowedGroups: ['*'],
      systemPrompt: 'p', registryTable, ...props,
      sharedEnv: { RESOURCE_PREFIX: 'accelerator', INBOUND_RAG_FN: 'accelerator-inbound-rag' },
    });
    return records(Template.fromStack(stack))[0];
  };

  it('records the tools a container agent may use', () => {
    expect(agent({ allowedTools: ['gateway:office-hours', 'mcp:jira'] }))
      .toMatch(/allowedTools\\?":\{\\?"L\\?":\[\{\\?"S\\?":\\?"gateway:office-hours/);
  });

  it('requires allowedTools for an agent in the shared container', () => {
    expect(() => agent({})).toThrow(/allowedTools is required/);
  });

  it.each([
    [['office-hours'], /must be a list/],
    [['*', 'mcp:jira'], /can't mix/],
    [['mcp:jira', 'mcp:jira'], /more than once/],
  ])('refuses allowedTools %j', (allowedTools, message) => {
    expect(() => agent({ allowedTools })).toThrow(message);
  });
});

describe('ManagedAgentUseCase', () => {
  const managed = (allowedTools?: string[]) => {
    const app = createTestApp();
    const stack = new cdk.Stack(app, 'TestManagedAgent', { env: TEST_ENV });
    const registryTable = new dynamodb.Table(stack, 'Registry', {
      partitionKey: { name: 'useCaseId', type: dynamodb.AttributeType.STRING },
    });
    new ManagedAgentUseCase(stack, 'Agent', {
      useCaseId: 'policy-agent', displayName: 'Policy', description: 'd', allowedGroups: ['*'],
      systemPrompt: 'p', knowledgeIndexName: 'hr-assistant', registryTable, allowedTools,
    });
    return Template.fromStack(stack);
  };

  it('registers a managed-agent use case with no tools, judge or human review, and no resources of its own', () => {
    const t = managed();
    const record = records(t)[0];
    expect(record).toMatch(/runtime\\?":\{\\?"S\\?":\\?"managed-agent/);
    expect(record).toMatch(/allowedTools\\?":\{\\?"L\\?":\[\]/);
    expect(record).toMatch(/enableLlmJudge\\?":\{\\?"BOOL\\?":false/);
    expect(record).toMatch(/enableHitlEscalation\\?":\{\\?"BOOL\\?":false/);
    expect(record).toMatch(/knowledgeIndexName\\?":\{\\?"S\\?":\\?"hr-assistant/);
    t.resourceCountIs('AWS::Lambda::Function', 1);   // only the registry custom resource's provider
  });

  it('registers the Gateway targets it may use', () => {
    expect(records(managed(['gateway:office-hours']))[0])
      .toMatch(/allowedTools\\?":\{\\?"L\\?":\[\{\\?"S\\?":\\?"gateway:office-hours/);
  });

  it.each([
    [['mcp:jira'], /can't name MCP servers \(mcp:\) directly/],
    [['shell'], /allowedTools must be a list/],
  ])('refuses allowedTools %j', (allowedTools, message) => {
    expect(() => managed(allowedTools)).toThrow(message);
  });
});


describe('ExampleGatewayTool', () => {
  const tool = (forSignedInUser?: boolean) => {
    const stack = new cdk.Stack(createTestApp(), 'ToolTest', { env: TEST_ENV });
    new ExampleGatewayTool(stack, 'Tool', {
      gatewayId: 'accelerator-example-gateway-abcde12345', targetName: 'my-bookings', description: 'Bookings',
      tools: [{ name: 'get_my_bookings', description: 'The user\'s bookings',
        arguments: { status: { type: 'string', description: 'upcoming or past' } } }],
      codePath: '../services/use-cases/airline-tools', names: resourceNames({ appName: 'accelerator' }),
      powertoolsLayer: layer(stack, 'Powertools'), sharedUtilsLayer: layer(stack, 'SharedUtils'),
      forSignedInUser,
    });
    return Template.fromStack(stack);
  };

  it('describes each tool\'s arguments to the Gateway', () => {
    tool().hasResourceProperties('AWS::BedrockAgentCore::GatewayTarget', {
      TargetConfiguration: { Mcp: { Lambda: { ToolSchema: { InlinePayload: [{
        Name: 'get_my_bookings',
        Description: 'The user\'s bookings',
        InputSchema: { Type: 'object', Properties: { status: { Type: 'string', Description: 'upcoming or past' } } },
      }] } } } },
    });
  });

  it('keeps tool results out of X-Ray traces', () => {
    tool().hasResourceProperties('AWS::Lambda::Function', { FunctionName: 'accelerator-example-tool-my-bookings',
      Environment: { Variables: { POWERTOOLS_TRACER_CAPTURE_RESPONSE: 'false' } } });
  });

  it('for the signed-in user, allows the baggage header and lets the Lambda check the caller assertion', () => {
    const t = tool(true);
    t.hasResourceProperties('AWS::BedrockAgentCore::GatewayTarget', {
      MetadataConfiguration: { AllowedRequestHeaders: ['baggage'] } });
    t.hasResourceProperties('AWS::Lambda::Function', { FunctionName: 'accelerator-example-tool-my-bookings',
      Environment: { Variables: { CALLER_ASSERTION_KEY: 'alias/accelerator-caller-assertion', RESOURCE_PREFIX: 'accelerator',
        POWERTOOLS_SERVICE_NAME: 'accelerator', POWERTOOLS_METRICS_NAMESPACE: 'GenAIAccelerator',
        POWERTOOLS_LOG_LEVEL: 'INFO', LOG_LEVEL: 'INFO' } } });
    expect(JSON.stringify(t.findResources('AWS::IAM::Policy'))).toContain('VerifyCallerAssertion');
  });

  it('otherwise, passes it nothing about the caller', () => {
    const t = tool();
    expect(JSON.stringify(t.findResources('AWS::BedrockAgentCore::GatewayTarget'))).not.toContain('MetadataConfiguration');
    expect(JSON.stringify(t.findResources('AWS::IAM::Policy'))).not.toContain('VerifyCallerAssertion');
  });
});
