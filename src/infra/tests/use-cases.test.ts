import { Template, Match } from 'aws-cdk-lib/assertions';
import { AcceleratorUseCasesStack } from '../lib/stacks/use-cases';
import { OrchestrationOutputs } from '../lib/stacks/orchestration';
import { mockConfig } from './fixtures/mock-config';
import {
  createTestApp, buildFoundationStack,
  ACCOUNT, REGION, TEST_ENV, TEST_TAGS,
} from './fixtures/stack-builder';

// The use-cases stack uses:
//   fo.useCaseRegistryTable, fo.knowledgeBucket, fo.openSearchCollectionArn  (from foundation)
//   fo.vpc, fo.lambdaSg                                                      (for StrandsUseCase Lambda)
//   oo.sharedEnv                                                              (env vars injected into Strands Lambda)
//
// The rest of OrchestrationOutputs is not accessed by use-cases.ts.

function build(config: typeof mockConfig = mockConfig): Template {
  const app = createTestApp();

  const foundation = buildFoundationStack(app, config);

  const oo: OrchestrationOutputs = {
    sharedEnv: {
      RESOURCE_PREFIX:             'accelerator',
      INBOUND_RAG_FN:              'accelerator-inbound-rag',
      BEDROCK_MODEL_ID:            mockConfig.bedrockModelId,
      JUDGE_MODEL_ID:              mockConfig.judgeModelId,
      EMBEDDING_MODEL_ID:          mockConfig.embeddingModelId,
      FALLBACK_MODEL_ID:           mockConfig.judgeModelId,
      MODEL_FAILOVER_THRESHOLD:    '5',
      KNOWLEDGE_BUCKET:            'accelerator-knowledge-test',
      FEEDBACK_BUCKET:             'accelerator-feedback-test',
      OPENSEARCH_ENDPOINT:         'https://mock.aoss.amazonaws.com',
      CACHE_TABLE:                 'accelerator-semantic-cache',
      METRICS_TABLE:               'accelerator-metrics',
      HITL_TABLE:                  'accelerator-hitl-queue',
      USE_CASE_REGISTRY_TABLE:     'accelerator-use-case-registry',
      SIMILARITY_THRESHOLD:        '0.92',
      JUDGE_CONFIDENCE_THRESHOLD:  '3',
      RAG_TOP_K:                   '5',
      MAX_TOKENS:                  '2048',
      GUARDRAIL_ID:                'mock-guardrail',
      CONVERSATION_TABLE:          'accelerator-conversations',
      COST_BUDGET_TABLE:           'accelerator-cost-budgets',
      INGESTION_TABLE:             'accelerator-ingestion',
      GLOBAL_DAILY_TOKEN_BUDGET:   '1000000',
      PER_USER_DAILY_TOKEN_BUDGET: '50000',
      MAX_CONVERSATION_TURNS:      '20',
      CHUNK_SIZE:                  '512',
      CHUNK_OVERLAP:               '50',
      DEFAULT_CHUNK_STRATEGY:      'semantic',
      ENVIRONMENT:                 'test',
      VECTOR_STORE_BACKEND:        's3vectors',
      ENABLE_PRE_VALIDATION:       'true',
      BEDROCK_KB_ID:               '',
      BEDROCK_KB_DATA_SOURCE_PARAMETER: '',
      JUDGE_GROUNDING_SOURCE:      'retrieved-chunks',
      JUDGE_KB_ID:                 '',
      S3_VECTOR_BUCKET_NAME:       `accelerator-vectors-${ACCOUNT}-${REGION}`,
      ASYNC_RESULTS_TABLE:         'accelerator-async-results',
      WS_CONNECTIONS_TABLE:        'accelerator-ws-connections',
      ENABLE_PII_SCRUBBING:        'false',
    },
    // Unused fields — cast to any:
    runtimeRouterFn:   {} as any,
    semanticCacheFn:   {} as any,
    preValidationFn:   {} as any,
    circuitBreakerFn:  {} as any,
    hitlReviewApiFn:   {} as any,
    useCaseRegistryFn: {} as any,
    appConfigAppId:    'mock-app-id',
    appConfigEnvId:    'mock-env-id',
    albDnsName:        undefined,
    wsApiUrl:          'wss://mock.execute-api.eu-west-1.amazonaws.com/live',
    agentExecutionSfn: {} as any,
  };

  const useCasesStack = new AcceleratorUseCasesStack(app, 'TestUseCases', {
    config,
    tags:   TEST_TAGS,
    env:    TEST_ENV,
    foundationOutputs:    foundation.outputs,
    orchestrationOutputs: oo,
  });

  return Template.fromStack(useCasesStack);
}

describe('AcceleratorUseCasesStack', () => {
  let template: Template;

  beforeAll(() => { template = build(); });

  describe('Use-case registry entries', () => {
    // Every use case construct (SimpleRag, Strands, Pipeline)
    // creates exactly one Custom::AcceleratorUseCaseRegistry resource.
    // The Create property is an Fn::Join object (not a plain string), so we
    // verify count here; individual runtime checks follow in separate suites.

    it('removes each registry record when the stack is deleted', () => {
      // Otherwise deleting the stack leaves use cases registered, and active,
      // pointing at resources it removed
      const entries = Object.values(template.findResources('Custom::AcceleratorUseCaseRegistry'));
      expect(entries).toHaveLength(7);
      for (const entry of entries) {
        const onDelete = JSON.stringify(entry.Properties.Delete);
        expect(onDelete).toContain('deleteItem');
        expect(onDelete).toContain('useCaseId');
      }
      const policies = JSON.stringify(Object.values(template.findResources('AWS::IAM::Policy'))
        .filter(p => JSON.stringify(p.Properties.PolicyName).includes('RegistryEntry'))
        .map(p => p.Properties.PolicyDocument.Statement));
      expect(policies).toContain('dynamodb:DeleteItem');
    });

    it('uses the SDK built into Lambda rather than installing the latest from npm', () => {
      const entries = Object.values(template.findResources('Custom::AcceleratorUseCaseRegistry'));
      expect(entries).toHaveLength(7);
      for (const entry of entries) {
        expect(entry.Properties.InstallLatestAwsSdk).toBe(false);
      }
    });

    it('creates no Bedrock Agent (the bedrock-agent runtime was removed, ADR-020)', () => {
      template.resourceCountIs('Custom::AcceleratorUseCaseRegistry', 7);
      template.resourceCountIs('AWS::Bedrock::Agent', 0);
      template.resourceCountIs('AWS::Bedrock::KnowledgeBase', 0);
    });
  });

  describe('Strands agent Lambda', () => {
    it('tags the research assistant Lambda as an agent, so the admin console offers it', () => {
      template.hasResourceProperties('AWS::Lambda::Function', {
        FunctionName: 'accelerator-strands-research-assistant',
        Tags: Match.arrayWith([{ Key: 'AcceleratorRole', Value: 'agent' }]),
      });
    });

    it('deploys accelerator-strands-research-assistant Lambda', () => {
      template.hasResourceProperties('AWS::Lambda::Function', {
        FunctionName: 'accelerator-strands-research-assistant',
      });
    });

    it('can call the model, streaming included, and inbound-rag', () => {
      const policies = Object.values(template.findResources('AWS::IAM::Policy'))
        .filter(p => JSON.stringify(p.Properties.Roles).includes('ResearchAssistantAgentFn'));
      const statements = JSON.stringify(policies.map(p => p.Properties.PolicyDocument.Statement));
      expect(statements).toContain('bedrock:InvokeModelWithResponseStream');
      expect(statements).toContain('inference-profile/*');
      expect(statements).toContain('function:accelerator-inbound-rag');
      expect(statements).toContain('bedrock:ApplyGuardrail');
    });

    it('registers its own knowledge index, so its documents stay out of the shared one', () => {
      const entry = Object.entries(template.findResources('Custom::AcceleratorUseCaseRegistry'))
        .find(([id]) => id.startsWith('ResearchAssistantRegistryEntry'));
      expect(JSON.stringify(entry![1].Properties.Create)).toContain('knowledgeIndexName');
      expect(JSON.stringify(entry![1].Properties.Create)).toContain('research-assistant');
    });

    it('accelerator-strands-research-assistant has BEDROCK_MODEL_ID env var', () => {
      template.hasResourceProperties('AWS::Lambda::Function', {
        FunctionName: 'accelerator-strands-research-assistant',
        Environment: {
          Variables: Match.objectLike({
            BEDROCK_MODEL_ID: mockConfig.bedrockModelId,
          }),
        },
      });
    });
  });

  describe('HR policy agent (managed-agent)', () => {
    const create = () => JSON.stringify(Object.entries(
      template.findResources('Custom::AcceleratorUseCaseRegistry'),
    ).find(([id]) => id.startsWith('HrPolicyAgent'))![1].Properties.Create);

    it('registers a managed-agent use case on the HR Assistant\'s documents, with no tools', () => {
      expect(create()).toMatch(/runtime\\?":\{\\?"S\\?":\\?"managed-agent/);
      expect(create()).toMatch(/knowledgeIndexName\\?":\{\\?"S\\?":\\?"hr-assistant/);
      expect(create()).toMatch(/allowedTools\\?":\{\\?"L\\?":\[\]/);
    });

    it('is left out when the deployment has no harness', () => {
      const t = build({ ...mockConfig, managedAgentRuntime: false });
      t.resourceCountIs('Custom::AcceleratorUseCaseRegistry', 5);
    });
  });

  describe('IT service desk (managed-agent with a Gateway tool)', () => {
    const create = (t: Template) => JSON.stringify(Object.entries(
      t.findResources('Custom::AcceleratorUseCaseRegistry'),
    ).find(([id]) => id.startsWith('ItServiceDesk'))![1].Properties.Create);

    it('registers a managed-agent use case on its own documents', () => {
      expect(create(template)).toMatch(/runtime\\?":\{\\?"S\\?":\\?"managed-agent/);
      expect(create(template)).toMatch(/knowledgeIndexName\\?":\{\\?"S\\?":\\?"it-service-desk/);
    });

    it('gets the office hours tool when the deployment has a Gateway, and no tools without', () => {
      expect(create(template)).toMatch(/allowedTools\\?":\{\\?"L\\?":\[\]/);
      expect(create(build({ ...mockConfig, agentcoreGatewayId: 'accelerator-example-gateway-abcde12345' }))).toContain('gateway:office-hours');
    });
  });

  describe('example tools on the example Gateway', () => {
    const withGateway = () => build({ ...mockConfig, agentcoreGatewayId: 'accelerator-example-gateway-abcde12345' });

    it('adds the flight-status target to the deployment\'s Gateway, with its tool Lambda named for it', () => {
      const t = withGateway();
      t.hasResourceProperties('AWS::BedrockAgentCore::GatewayTarget', {
        GatewayIdentifier: 'accelerator-example-gateway-abcde12345',
        Name: 'flight-status',
        CredentialProviderConfigurations: [{ CredentialProviderType: 'GATEWAY_IAM_ROLE' }],
      });
      t.hasResourceProperties('AWS::Lambda::Function', { FunctionName: 'accelerator-example-tool-flight-status' });
      const schema = JSON.stringify(t.findResources('AWS::BedrockAgentCore::GatewayTarget', {
        Properties: { Name: 'flight-status' } }));
      for (const tool of ['get_flight_status', 'list_flights']) expect(schema).toContain(tool);
    });

    it('doesn\'t pass the caller assertion to a tool that serves everyone', () => {
      const targets = withGateway().findResources('AWS::BedrockAgentCore::GatewayTarget', {
        Properties: { Name: 'flight-status' } });
      expect(Object.values(targets)[0].Properties.MetadataConfiguration).toBeUndefined();
    });

    it('adds my-bookings for the signed-in user, which allows the header the caller assertion travels in', () => {
      const t = withGateway();
      t.hasResourceProperties('AWS::BedrockAgentCore::GatewayTarget', {
        Name: 'my-bookings',
        MetadataConfiguration: { AllowedRequestHeaders: ['baggage'] },
      });
      const schema = JSON.stringify(t.findResources('AWS::BedrockAgentCore::GatewayTarget', {
        Properties: { Name: 'my-bookings' } }));
      for (const tool of ['get_my_bookings', 'get_booking', 'change_seat', 'quote_booking', 'confirm_booking',
        'cancel_booking', 'get_my_travellers', 'add_traveller', 'remove_traveller', 'update_my_details',
        'delete_my_details',
      ]) expect(schema).toContain(tool);
      // Bookings are made only from a quote the user confirmed
      expect(schema).not.toContain('book_flight');
      // No tool takes passport details
      expect(schema.toLowerCase()).not.toMatch(/passportnumber|passport_number|nationality/);
      t.hasResourceProperties('AWS::Lambda::Function', {
        FunctionName: 'accelerator-example-tool-my-bookings',
        Environment: { Variables: Match.objectLike({
          CALLER_ASSERTION_KEY: 'alias/accelerator-caller-assertion',
          BOOKINGS_TABLE: Match.anyValue(), TRAVELLERS_TABLE: Match.anyValue() }) },
      });
    });

    it('keeps bookings and travellers for 30 days in tables of the example\'s own, deleted with the stack', () => {
      const t = withGateway();
      for (const [name, sortKey] of [['bookings', 'bookingReference'], ['travellers', 'travellerId']]) {
        t.hasResourceProperties('AWS::DynamoDB::Table', {
          TableName: `accelerator-example-airline-${name}`,
          KeySchema: [{ AttributeName: 'callerId', KeyType: 'HASH' }, { AttributeName: sortKey, KeyType: 'RANGE' }],
          TimeToLiveSpecification: { AttributeName: 'ttl', Enabled: true },
        });
      }
      const tables = Object.values(t.findResources('AWS::DynamoDB::Table'));
      expect(tables).toHaveLength(2);
      for (const table of tables) expect(table.DeletionPolicy).toBe('Delete');
    });

    it('gives the airline assistants a guardrail that lets names through and blocks passport and card details', () => {
      const t = withGateway();
      const guardrails = t.findResources('AWS::Bedrock::Guardrail');
      expect(Object.values(guardrails)).toHaveLength(1);
      const [id, guardrail] = Object.entries(guardrails)[0];
      const policy = guardrail.Properties.SensitiveInformationPolicyConfig;
      const actions = Object.fromEntries(policy.PiiEntitiesConfig.map((e: { Type: string; Action: string }) => [e.Type, e.Action]));
      expect(actions).toMatchObject({ US_PASSPORT_NUMBER: 'BLOCK', CREDIT_DEBIT_CARD_NUMBER: 'BLOCK',
        EMAIL: 'ANONYMIZE', PHONE: 'ANONYMIZE' });
      expect(actions.NAME).toBeUndefined();
      // Identity, card and bank numbers in questions only: answers give booking
      // references, which the detectors can take for passport or NI numbers
      for (const check of [...policy.PiiEntitiesConfig.filter((e: { Action: string }) => e.Action === 'BLOCK'),
                           ...policy.RegexesConfig]) {
        expect(check).toMatchObject({ InputAction: 'BLOCK', InputEnabled: true, OutputAction: 'NONE', OutputEnabled: false });
      }
      const pattern = new RegExp(policy.RegexesConfig[0].Pattern);
      expect(pattern.test('My passport number is 548213907')).toBe(true);
      expect(pattern.test('Passport: GBR 548213907')).toBe(true);
      expect(pattern.test('"passportOnFile": true, "passportEndsWith": "907"')).toBe(false);
      expect(pattern.test('Passport details are added at online check-in')).toBe(false);
      expect(pattern.test('passport GBR548213907')).toBe(true);
      expect(pattern.test('passport:548213907')).toBe(true);
      // A booking reference that's all digits after EX, soon after the word passport
      expect(pattern.test('No passport on file yet for EX138377')).toBe(false);
      expect(pattern.test('Add passports at check-in. Booked: EX138377')).toBe(false);
      expect(JSON.stringify(guardrail.Properties.ContentPolicyConfig)).toContain('PROMPT_ATTACK');
      // Both assistants use it
      const creates = Object.entries(t.findResources('Custom::AcceleratorUseCaseRegistry'))
        .filter(([rid]) => rid.startsWith('AirlineAssistant')).map(([, r]) => JSON.stringify(r.Properties.Create));
      expect(creates).toHaveLength(2);
      for (const create of creates) {
        expect(create).toMatch(/guardrailId/);
        expect(create).toContain(JSON.stringify({ 'Fn::GetAtt': [id, 'GuardrailId'] }));
      }
    });

    it('registers the airline assistant twice, as a strands agent and a managed agent, with both tools', () => {
      const t = withGateway();
      const creates = Object.entries(t.findResources('Custom::AcceleratorUseCaseRegistry'))
        .filter(([id]) => id.startsWith('AirlineAssistant')).map(([, r]) => JSON.stringify(r.Properties.Create));
      expect(creates).toHaveLength(2);
      for (const create of creates) {
        expect(create).toContain('gateway:flight-status');
        expect(create).toContain('gateway:my-bookings');
        expect(create).toMatch(/knowledgeIndexName\\?":\{\\?"S\\?":\\?"airline-assistant\\?"/);
      }
      expect(creates.join()).toMatch(/runtime\\?":\{\\?"S\\?":\\?"strands/);
      expect(creates.join()).toMatch(/runtime\\?":\{\\?"S\\?":\\?"managed-agent/);
    });

    it('adds no targets, table or airline use cases without a Gateway', () => {
      template.resourceCountIs('AWS::BedrockAgentCore::GatewayTarget', 0);
      template.resourceCountIs('AWS::DynamoDB::Table', 0);
      template.resourceCountIs('AWS::Bedrock::Guardrail', 0);
      expect(Object.keys(template.findResources('Custom::AcceleratorUseCaseRegistry'))
        .filter(id => id.startsWith('AirlineAssistant'))).toEqual([]);
    });
  });

  describe('Travel and expenses assistant (strands with an MCP server)', () => {
    const withServer = () => build({ ...mockConfig, mcpServers: [{ name: 'expenses-rates',
      url: 'https://abc.lambda-url.eu-west-1.on.aws/', headers: { 'x-api-key': { secret: 'k' } } }] });
    const create = (t: Template) => JSON.stringify(Object.entries(
      t.findResources('Custom::AcceleratorUseCaseRegistry'),
    ).find(([id]) => id.startsWith('ExpensesAssistant'))![1].Properties.Create);

    it('is left out unless mcpServers has the example server', () => {
      expect(Object.keys(template.findResources('Custom::AcceleratorUseCaseRegistry'))
        .some((id) => id.startsWith('ExpensesAssistant'))).toBe(false);
    });

    it('runs in the shared container on its own documents, with only the example server\'s tools', () => {
      const record = create(withServer());
      expect(record).toMatch(/runtime\\?":\{\\?"S\\?":\\?"strands/);
      expect(record).toMatch(/knowledgeIndexName\\?":\{\\?"S\\?":\\?"expenses-assistant/);
      expect(record).toContain('mcp:expenses-rates');
      expect(record).toMatch(/enableLlmJudge\\?":\{\\?"BOOL\\?":false/);
      expect(record).not.toContain('strandsAgentFunctionName');
    });
  });

  describe('General assistant (shared AgentCore container, judge off)', () => {
    const create = (prefix: string) => JSON.stringify(Object.entries(
      template.findResources('Custom::AcceleratorUseCaseRegistry'),
    ).find(([id]) => id.startsWith(prefix))![1].Properties.Create);

    it('runs in the shared container: no agent Lambda, and no function name in its record', () => {
      expect(Object.keys(template.findResources('AWS::Lambda::Function', {
        Properties: { FunctionName: 'accelerator-strands-general-assistant' },
      }))).toHaveLength(0);
      expect(create('GeneralAssistantRegistryEntry')).not.toContain('strandsAgentFunctionName');
      expect(create('GeneralAssistantRegistryEntry')).toContain('systemPrompt');
    });

    it('gives it no Gateway or MCP tools, since it answers from the model\'s own knowledge', () => {
      expect(create('GeneralAssistantRegistryEntry')).toMatch(/allowedTools\\?":\{\\?"L\\?":\[\]/);
    });

    it('registers the judge off, while the other examples keep it on', () => {
      expect(create('GeneralAssistantRegistryEntry')).toMatch(/enableLlmJudge\\?":\{\\?"BOOL\\?":false/);
      for (const prefix of ['HrAssistantRegistryEntry', 'ResearchAssistantRegistryEntry',
                            'HrSummarizerRegistryEntry', 'HrPolicyWithSummaryRegistryEntry']) {
        expect(create(prefix)).toMatch(/enableLlmJudge\\?":\{\\?"BOOL\\?":true/);
      }
    });
  });
});

describe('HR Quick Answers (simple-rag on a prompt router)', () => {
  const routers = { nova: { defaultModelId: 'eu.amazon.nova-lite-v1:0', alternateModelId: 'eu.amazon.nova-pro-v1:0',
                            responseQualityDifference: 50 } };

  it('is registered on the first router when the deployment defines promptRouters', () => {
    const t = build({ ...mockConfig, promptRouters: routers } as typeof mockConfig);
    const create = JSON.stringify(Object.entries(t.findResources('Custom::AcceleratorUseCaseRegistry'))
      .find(([id]) => id.startsWith('HrQuickAnswers'))![1].Properties.Create);
    expect(create).toMatch(/modelId\\?":\{\\?"S\\?":\\?"prompt-router:nova/);
    expect(create).toMatch(/runtime\\?":\{\\?"S\\?":\\?"simple-rag/);
    // The examples' use case with reranking off
    expect(create).toMatch(/enableReranking\\?":\{\\?"BOOL\\?":false/);
  });

  it('is left out without routers', () => {
    const t = build();
    expect(Object.keys(t.findResources('Custom::AcceleratorUseCaseRegistry')).some((id) => id.startsWith('HrQuickAnswers')))
      .toBe(false);
  });
});

describe('Sample documents', () => {
  // The folders the stack uploads a sample document to, and which one
  const uploads = (t: Template) => Object.values(t.findResources('Custom::CDKBucketDeployment'))
    .map((r: any) => r.Properties.DestinationBucketKeyPrefix).sort();
  const everything = { ...mockConfig, agentcoreGatewayId: 'accelerator-example-gateway-abcde12345',
    mcpServers: [{ name: 'expenses-rates', url: 'https://abc.lambda-url.eu-west-1.on.aws/',
      headers: { 'x-api-key': { secret: 'k' } } }] };

  it('uploads one to the folder of each example that searches its own documents', () => {
    expect(uploads(build(everything))).toEqual([
      'documents/airline-assistant/', 'documents/expenses-assistant/', 'documents/hr-assistant/',
      'documents/it-service-desk/', 'documents/research-assistant/',
    ]);
  });

  it('uploads only for the examples the deployment registers', () => {
    expect(uploads(build())).toEqual([
      'documents/hr-assistant/', 'documents/it-service-desk/', 'documents/research-assistant/',
    ]);
    expect(uploads(build({ ...everything, managedAgentRuntime: false } as typeof mockConfig)))
      .not.toContain('documents/it-service-desk/');
  });

  it('never deletes files uploaded some other way, and leaves the documents when the stack is deleted', () => {
    for (const upload of Object.values(build(everything).findResources('Custom::CDKBucketDeployment')) as any[]) {
      expect(upload.Properties.Prune).toBe(false);
      expect(upload.Properties.RetainOnDelete).toBe(true);
    }
  });
});
