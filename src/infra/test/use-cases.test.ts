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
      BEDROCK_MODEL_ID:            mockConfig.bedrockModelId,
      JUDGE_MODEL_ID:              mockConfig.judgeModelId,
      EMBEDDING_MODEL_ID:          mockConfig.embeddingModelId,
      FALLBACK_MODEL_ID:           mockConfig.judgeModelId,
      MODEL_FAILOVER_THRESHOLD:    '5',
      KNOWLEDGE_BUCKET:            'accelerator-knowledge-test',
      FEEDBACK_BUCKET:             'accelerator-feedback-test',
      AUDIT_BUCKET:                'accelerator-audit-test',
      OPENSEARCH_ENDPOINT:         'https://mock.aoss.amazonaws.com',
      CACHE_TABLE:                 'accelerator-semantic-cache',
      METRICS_TABLE:               'accelerator-metrics',
      HITL_TABLE:                  'accelerator-hitl-queue',
      USE_CASE_REGISTRY_TABLE:     'accelerator-use-case-registry',
      HITL_QUEUE_URL:              'https://sqs.eu-west-1.amazonaws.com/123456789012/accelerator-hitl',
      SIMILARITY_THRESHOLD:        '0.92',
      JUDGE_CONFIDENCE_THRESHOLD:  '3',
      RAG_TOP_K:                   '5',
      MAX_TOKENS:                  '2048',
      GUARDRAIL_ID:                'mock-guardrail',
      DEFAULT_INDEX:               'accelerator-knowledge',
      CONVERSATION_TABLE:          'accelerator-conversations',
      COST_BUDGET_TABLE:           'accelerator-cost-budgets',
      INGESTION_TABLE:             'accelerator-ingestion',
      GLOBAL_DAILY_TOKEN_BUDGET:   '1000000',
      PER_USER_DAILY_TOKEN_BUDGET: '50000',
      MAX_CONVERSATION_TURNS:      '20',
      CHUNK_SIZE:                  '512',
      CHUNK_OVERLAP:               '50',
      DEFAULT_CHUNK_STRATEGY:      'semantic',
      EVAL_DATASET_S3_KEY:         'eval/golden-dataset.jsonl',
      ENVIRONMENT:                 'test',
      VECTOR_STORE_BACKEND:        's3vectors',
      ENABLE_PRE_VALIDATION:       'true',
      BEDROCK_KB_ID:               '',
      BEDROCK_KB_DATA_SOURCE_ID:   '',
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

// The legacy bedrock-agent example is opt-in (ADR-020)
const withAgent = { ...mockConfig, deployBedrockAgentExample: true };

describe('AcceleratorUseCasesStack', () => {
  let template: Template;

  beforeAll(() => { template = build(); });

  describe('Use-case registry entries', () => {
    // Every use case construct (SimpleRag, BedrockAgent, Strands, Pipeline)
    // creates exactly one Custom::AcceleratorUseCaseRegistry resource.
    // The Create property is an Fn::Join object (not a plain string), so we
    // verify count here; individual runtime checks follow in separate suites.

    it('removes each registry record when the stack is deleted', () => {
      // Otherwise deleting the stack leaves use cases registered, and active,
      // pointing at resources it removed
      const entries = Object.values(template.findResources('Custom::AcceleratorUseCaseRegistry'));
      expect(entries).toHaveLength(4);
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

    it('skips the legacy Bedrock Agent example by default', () => {
      template.resourceCountIs('Custom::AcceleratorUseCaseRegistry', 4);
      template.resourceCountIs('AWS::Bedrock::Agent', 0);
      template.resourceCountIs('AWS::Bedrock::KnowledgeBase', 0);
    });

    it('creates 5 use cases with deployBedrockAgentExample and the default s3vectors backend', () => {
      const agentTemplate = build(withAgent);
      agentTemplate.resourceCountIs('Custom::AcceleratorUseCaseRegistry', 5);
      agentTemplate.resourceCountIs('AWS::Bedrock::Agent', 1);
    });

    it('creates all 5 use cases with deployBedrockAgentExample and the opensearch backend', () => {
      build({ ...withAgent, vectorStoreBackend: 'opensearch' })
        .resourceCountIs('Custom::AcceleratorUseCaseRegistry', 5);
    });

    // bedrock-kb creates neither an S3 vector bucket nor a collection, so the
    // IT Service Desk example (which creates its own knowledge base) is skipped.
    it('skips the IT Service Desk example with an existing Knowledge Base', () => {
      // No S3 Vectors bucket then, so the agent's knowledge base has nowhere to go
      const kbTemplate = build({
        ...withAgent, vectorStoreBackend: 'bedrock-kb',
        bedrockKnowledgeBaseId: 'KB123', bedrockKnowledgeBaseDataSourceId: 'DS123',
      });
      kbTemplate.resourceCountIs('Custom::AcceleratorUseCaseRegistry', 4);
      kbTemplate.resourceCountIs('AWS::Bedrock::Agent', 0);
    });

    it('keeps the IT Service Desk example when Foundation creates the Knowledge Base', () => {
      const kbTemplate = build({ ...withAgent, vectorStoreBackend: 'bedrock-kb' });
      kbTemplate.resourceCountIs('Custom::AcceleratorUseCaseRegistry', 5);
      kbTemplate.resourceCountIs('AWS::Bedrock::Agent', 1);
    });
  });

  describe('IT Service Desk knowledge base on S3 Vectors (default backend)', () => {
    let template: Template;
    beforeAll(() => { template = build(withAgent); });

    it('stores the knowledge base in an S3 Vectors index', () => {
      template.hasResourceProperties('AWS::Bedrock::KnowledgeBase', {
        Name: 'accelerator-it-service-desk-kb',
        StorageConfiguration: {
          Type: 'S3_VECTORS',
          S3VectorsConfiguration: {
            VectorBucketArn: Match.anyValue(),
            IndexArn: Match.anyValue(),
          },
        },
      });
    });

    it('creates the index Bedrock needs: float32, 1024 dims, Bedrock keys non-filterable', () => {
      template.hasResourceProperties('AWS::S3Vectors::Index', {
        IndexName: 'it-service-desk-bedrock-kb',
        DataType: 'float32',
        Dimension: 1024,
        DistanceMetric: 'cosine',
        MetadataConfiguration: {
          NonFilterableMetadataKeys: ['AMAZON_BEDROCK_TEXT', 'AMAZON_BEDROCK_METADATA'],
        },
      });
    });

    it('lets the knowledge base role read and write only its own index', () => {
      template.hasResourceProperties('AWS::IAM::Policy', {
        PolicyDocument: {
          Statement: Match.arrayWith([
            Match.objectLike({
              Action: [
                's3vectors:PutVectors',
                's3vectors:GetVectors',
                's3vectors:DeleteVectors',
                's3vectors:QueryVectors',
                's3vectors:GetIndex',
              ],
              Resource: { 'Fn::GetAtt': [Match.stringLikeRegexp('^ItServiceDeskVectorIndex'), 'IndexArn'] },
            }),
          ]),
        },
      });
    });

    it('creates the knowledge base after its role policy', () => {
      const kbs = template.findResources('AWS::Bedrock::KnowledgeBase');
      const dependsOn: string[] = Object.values(kbs)[0].DependsOn ?? [];
      expect(dependsOn.some((d) => /^ItServiceDeskKbRoleDefaultPolicy/.test(d))).toBe(true);
    });
  });

  describe('Strands agent Lambda', () => {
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

  describe('Bedrock Agent (it-service-desk)', () => {
    // Built with the opensearch backend to cover the OpenSearch storage path.
    let template: Template;
    beforeAll(() => { template = build({ ...withAgent, vectorStoreBackend: 'opensearch' }); });

    it('creates accelerator-it-service-desk Bedrock Agent', () => {
      template.hasResourceProperties('AWS::Bedrock::Agent', {
        AgentName: 'accelerator-it-service-desk',
      });
    });

    it('creates a PROD alias for accelerator-it-service-desk', () => {
      template.hasResourceProperties('AWS::Bedrock::AgentAlias', {
        AgentAliasName: 'PROD',
      });
    });

    it('creates a knowledge base for it-service-desk in OpenSearch Serverless', () => {
      template.hasResourceProperties('AWS::Bedrock::KnowledgeBase', {
        Name: 'accelerator-it-service-desk-kb',
        StorageConfiguration: { Type: 'OPENSEARCH_SERVERLESS' },
      });
      template.resourceCountIs('AWS::S3Vectors::Index', 0);
    });

    it('knowledge base embeds with config.embeddingModelId, not a hard-coded model', () => {
      template.hasResourceProperties('AWS::Bedrock::KnowledgeBase', {
        KnowledgeBaseConfiguration: {
          VectorKnowledgeBaseConfiguration: {
            EmbeddingModelArn: `arn:aws:bedrock:eu-west-1::foundation-model/${mockConfig.embeddingModelId}`,
          },
        },
      });
    });
  });
});
