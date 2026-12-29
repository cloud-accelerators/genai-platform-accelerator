import * as cdk from 'aws-cdk-lib';
import * as s3 from 'aws-cdk-lib/aws-s3';
import * as dynamodb from 'aws-cdk-lib/aws-dynamodb';
import * as sqs from 'aws-cdk-lib/aws-sqs';
import * as ec2 from 'aws-cdk-lib/aws-ec2';
import { Template, Match } from 'aws-cdk-lib/assertions';
import { AcceleratorKnowledgeStack } from '../lib/stacks/knowledge';
import { FoundationOutputs } from '../lib/stacks/foundation';
import { SecurityOutputs } from '../lib/stacks/security';
import { AcceleratorConfig } from '../lib/config';
import { mockConfig } from './fixtures/mock-config';
import { ACCOUNT, REGION, TEST_ENV, TEST_TAGS, createTestApp } from './fixtures/stack-builder';

// The knowledge stack only uses a subset of FoundationOutputs:
//   knowledgeBucket, feedbackBucket  (S3)
//   metricsTable, hitlTable, cacheTable           (DynamoDB)
//   openSearchCollectionArn, openSearchCollectionEndpoint (strings)
//
// Strategy: use imported (fromXxx) resources with env: TEST_ENV on the helper
// stack so all ARNs resolve to literal strings at synthesis time. This means
// the knowledge stack's IAM policies contain literal ARN strings — no CFN
// token cross-references from TestKnowledge → KnowledgeHelper. The feedback
// bucket → SQS notification lives in Foundation, so nothing in KnowledgeHelper
// references TestKnowledge either.

const VECTOR_BUCKET     = `accelerator-vectors-${ACCOUNT}-${REGION}`;
const JUDGE_GUARDRAIL_ARN = `arn:aws:bedrock:${REGION}:${ACCOUNT}:guardrail/judge-gr`;
const CONTENT_GUARDRAIL_ARN = `arn:aws:bedrock:${REGION}:${ACCOUNT}:guardrail/content-gr`;
const VECTOR_BUCKET_ARN = `arn:aws:s3vectors:${REGION}:${ACCOUNT}:bucket/${VECTOR_BUCKET}`;

// withOpenSearch=false mimics the default s3vectors backend (vector bucket, no collection).
function build(withOpenSearch = true, configOverrides: Partial<AcceleratorConfig> = {}): { knowledgeTemplate: Template; helperTemplate: Template } {
  const app = createTestApp();

  // Helper stack — env: TEST_ENV gives explicit account/region so that
  // imported-resource ARNs are literal strings, not pseudo-parameter tokens.
  const helperStack = new cdk.Stack(app, 'KnowledgeHelper', { env: TEST_ENV });
  // Holds only imported resources, so its template is empty by design
  cdk.Validations.of(helperStack).acknowledge({ id: 'CloudFormation-Validate::F0001', reason: 'test helper stack of imports' });

  const fo: FoundationOutputs = {
    knowledgeBucket: s3.Bucket.fromBucketName(
      helperStack, 'KB', 'accelerator-knowledge-test',
    ) as unknown as s3.Bucket,
    feedbackBucket: s3.Bucket.fromBucketName(
      helperStack, 'FB', 'accelerator-feedback-test',
    ) as unknown as s3.Bucket,
    metricsTable: dynamodb.Table.fromTableName(
      helperStack, 'MetricsTable', 'accelerator-metrics',
    ) as unknown as dynamodb.Table,
    hitlTable: dynamodb.Table.fromTableName(
      helperStack, 'HitlTable', 'accelerator-hitl-queue',
    ) as unknown as dynamodb.Table,
    cacheTable: dynamodb.Table.fromTableName(
      helperStack, 'CacheTable', 'accelerator-semantic-cache',
    ) as unknown as dynamodb.Table,
    useCaseHistoryTable: dynamodb.Table.fromTableName(
      helperStack, 'HistoryTable', 'accelerator-use-case-history',
    ) as unknown as dynamodb.Table,
    useCaseRegistryTable: dynamodb.Table.fromTableName(
      helperStack, 'RegistryTable', 'accelerator-use-case-registry',
    ) as unknown as dynamodb.Table,
    ...(withOpenSearch ? {
      openSearchCollectionArn:      `arn:aws:aoss:${REGION}:${ACCOUNT}:collection/mock`,
      openSearchCollectionEndpoint: 'https://mock.aoss.amazonaws.com',
      s3VectorBucketName:           '',
    } : {
      s3VectorBucketName: VECTOR_BUCKET,
      s3VectorBucketArn:  VECTOR_BUCKET_ARN,
    }),
    // Foundation passes the KB through: an existing one from config, or one it created
    bedrockKnowledgeBaseId:           configOverrides.bedrockKnowledgeBaseId,
    // Foundation writes its data source's ID to this parameter
    bedrockKnowledgeBaseDataSourceParameter: configOverrides.bedrockKnowledgeBaseDataSourceId
      ? '/accelerator-knowledge-base-data-source' : undefined,
    // The Lambdas' VPC and security group (serviceNetwork "vpc")
    vpc: ec2.Vpc.fromVpcAttributes(helperStack, 'Vpc', {
      vpcId:             mockConfig.vpcId!,
      availabilityZones: mockConfig.availabilityZones!,
      privateSubnetIds:  mockConfig.privateSubnetIds!,
    }),
    lambdaSg: ec2.SecurityGroup.fromSecurityGroupId(
      helperStack, 'LambdaSg', 'sg-0123456789abcdef0',
    ) as unknown as ec2.SecurityGroup,
    // Unused by AcceleratorKnowledgeStack:
    executeApiVpcEndpointId: 'vpce-mock',
    costBudgetTable: dynamodb.Table.fromTableName(
      helperStack, 'CostTable', 'accelerator-cost-budgets',
    ) as unknown as dynamodb.Table,
    conversationTable:    {} as any,
    ingestionTable:       {} as any,
    ingestionQueue:       {} as any,
    feedbackQueue: sqs.Queue.fromQueueArn(
      helperStack, 'FeedbackQueue',
      `arn:aws:sqs:${REGION}:${ACCOUNT}:accelerator-feedback-queue`,
    ) as unknown as sqs.Queue,
    wsConnectionsTable:   {} as any,
    agentcoreMemoryId:    'mock-memory-id',
    agentcoreMemoryArn:   `arn:aws:bedrock-agentcore:${REGION}:${ACCOUNT}:memory/mock`,
  };

  const knowledgeStack = new AcceleratorKnowledgeStack(app, 'TestKnowledge', {
    config:            { ...mockConfig, ...configOverrides },
    tags:              TEST_TAGS,
    env:               TEST_ENV,
    foundationOutputs: fo,
    securityOutputs:   {
      judgeGuardrail: { id: 'judge-gr', arn: JUDGE_GUARDRAIL_ARN },
      contentGuardrail: { id: 'content-gr', arn: CONTENT_GUARDRAIL_ARN },
    } as unknown as SecurityOutputs,
  });

  return {
    knowledgeTemplate: Template.fromStack(knowledgeStack),
    helperTemplate:    Template.fromStack(helperStack),
  };
}

describe('AcceleratorKnowledgeStack', () => {
  let knowledgeTemplate: Template;
  let helperTemplate: Template;

  beforeAll(() => {
    ({ knowledgeTemplate, helperTemplate } = build());
  });

  it('creates no queues: human review runs on Step Functions', () => {
    knowledgeTemplate.resourceCountIs('AWS::SQS::Queue', 0);
  });

  describe('Lambda function names', () => {
    it('creates accelerator-inbound-rag', () => {
      knowledgeTemplate.hasResourceProperties('AWS::Lambda::Function', {
        FunctionName: 'accelerator-inbound-rag',
      });
    });

    it('creates accelerator-llm-judge', () => {
      knowledgeTemplate.hasResourceProperties('AWS::Lambda::Function', {
        FunctionName: 'accelerator-llm-judge',
      });
    });

    it('creates accelerator-quality-exception', () => {
      knowledgeTemplate.hasResourceProperties('AWS::Lambda::Function', {
        FunctionName: 'accelerator-quality-exception',
      });
    });

    it('creates accelerator-feedback-loop, with time to wait for OpenSearch Serverless to show its write', () => {
      knowledgeTemplate.hasResourceProperties('AWS::Lambda::Function', {
        FunctionName: 'accelerator-feedback-loop',
        // Within the feedback queue's 3-minute visibility timeout (foundation.test.ts)
        Timeout: 120,
      });
    });

    it('attaches feedback-loop to the Foundation feedback queue', () => {
      knowledgeTemplate.hasResourceProperties('AWS::Lambda::EventSourceMapping', {
        EventSourceArn: `arn:aws:sqs:${REGION}:${ACCOUNT}:accelerator-feedback-queue`,
        BatchSize: 1,
      });
    });
  });

  describe('IAM policies', () => {
    it('inbound-rag has aoss:APIAccessAll permission', () => {
      knowledgeTemplate.hasResourceProperties('AWS::IAM::Policy', {
        PolicyDocument: {
          Statement: Match.arrayWith([
            Match.objectLike({
              Sid:    'OpenSearch',
              Action: 'aoss:APIAccessAll',
              Effect: 'Allow',
            }),
          ]),
        },
      });
    });

    // OpenSearch Serverless refuses a role its data access policies don't name,
    // whatever IAM allows
    it('names inbound-rag and feedback-loop in a data access policy on the collection\'s indexes', () => {
      const policies = knowledgeTemplate.findResources('AWS::OpenSearchServerless::AccessPolicy');
      expect(Object.keys(policies)).toHaveLength(1);
      const policy = Object.values(policies)[0] as any;
      expect(policy.Properties.Name).toBe('accelerator-data-know');
      expect(policy.Properties.Type).toBe('data');
      const text = JSON.stringify(policy.Properties.Policy);
      expect(text).toContain('index/accelerator-kb/*');
      expect(text).toContain('aoss:WriteDocument');
      const roles = Object.keys(knowledgeTemplate.findResources('AWS::IAM::Role'))
        .filter(id => /^(InboundRagFn|FeedbackLoopFn)/.test(id));
      expect(roles).toHaveLength(2);
      for (const role of roles) expect(text).toContain(role);
    });

    it('grants no aoss permission and leaves OPENSEARCH_ENDPOINT empty without a collection', () => {
      const { knowledgeTemplate: noOs } = build(false);
      const json = JSON.stringify(noOs.toJSON());
      expect(json).not.toContain('aoss:APIAccessAll');
      expect(json).not.toContain('mock.aoss.amazonaws.com');
      noOs.resourceCountIs('AWS::OpenSearchServerless::AccessPolicy', 0);
    });

    it('inbound-rag and feedback-loop can use the S3 Vectors bucket and its indexes', () => {
      const { knowledgeTemplate: s3v } = build(false);
      const statement = Match.objectLike({
        Sid:      'S3Vectors',
        Action:   Match.arrayWith(['s3vectors:CreateIndex', 's3vectors:PutVectors', 's3vectors:QueryVectors']),
        Resource: [VECTOR_BUCKET_ARN, `${VECTOR_BUCKET_ARN}/index/*`],
      });
      const policies = s3v.findResources('AWS::IAM::Policy', {
        Properties: { PolicyDocument: { Statement: Match.arrayWith([statement]) } },
      });
      expect(Object.keys(policies)).toHaveLength(2);   // inbound-rag + feedback-loop
    });

    it('grants no S3 Vectors permission on the opensearch backend', () => {
      expect(JSON.stringify(knowledgeTemplate.toJSON())).not.toContain('s3vectors:');
    });

    it('feedback-loop can mark reviews resolved and read the use case registry', () => {
      const policies = Object.values(knowledgeTemplate.findResources('AWS::IAM::Policy'))
        .filter(p => JSON.stringify(p.Properties.Roles).includes('FeedbackLoopFn'));
      const statements = JSON.stringify(policies.map(p => p.Properties.PolicyDocument.Statement));
      expect(statements).toContain('dynamodb:UpdateItem');
      expect(statements).toContain('accelerator-hitl-queue');
      expect(statements).toContain('dynamodb:GetItem');
      expect(statements).toContain('accelerator-use-case-registry');
    });

    it('llm-judge has Bedrock InvokeModel and InvokeModelWithResponseStream', () => {
      knowledgeTemplate.hasResourceProperties('AWS::IAM::Policy', {
        PolicyDocument: {
          Statement: Match.arrayWith([
            Match.objectLike({
              Sid:    'BedrockInvoke',
              Action: Match.arrayWith([
                'bedrock:InvokeModel',
                'bedrock:InvokeModelWithResponseStream',
              ]),
              Effect: 'Allow',
            }),
          ]),
        },
      });
    });
  });

  describe('Environment variables', () => {
    it('llm-judge and inbound-rag each have a guardrail of their own, and may apply no other', () => {
      knowledgeTemplate.hasResourceProperties('AWS::Lambda::Function', {
        FunctionName: 'accelerator-llm-judge',
        Environment: { Variables: Match.objectLike({ JUDGE_GUARDRAIL_ID: 'judge-gr' }) },
      });
      knowledgeTemplate.hasResourceProperties('AWS::Lambda::Function', {
        FunctionName: 'accelerator-inbound-rag',
        Environment: { Variables: Match.objectLike({ CONTENT_GUARDRAIL_ID: 'content-gr' }) },
      });
      const grants = Object.entries(knowledgeTemplate.findResources('AWS::IAM::Policy')).flatMap(([id, p]) =>
        (p.Properties.PolicyDocument.Statement as { Action: unknown; Resource: unknown }[])
          .filter(s => JSON.stringify(s.Action).includes('bedrock:ApplyGuardrail'))
          .map(s => [id.replace(/ServiceRole.*/, ''), s.Resource]));
      expect(Object.fromEntries(grants)).toEqual({
        InboundRagFn: CONTENT_GUARDRAIL_ARN, LlmJudgeFn: JUDGE_GUARDRAIL_ARN,
      });
      expect(grants).toHaveLength(2);
    });

    // invoke_model counts Bedrock failures there, and the judge reads its model's
    // count to check the circuit
    it('llm-judge can record and read model failures in the cost-budgets table', () => {
      knowledgeTemplate.hasResourceProperties('AWS::Lambda::Function', {
        FunctionName: 'accelerator-llm-judge',
        Environment: {
          Variables: Match.objectLike({
            COST_BUDGET_TABLE: 'accelerator-cost-budgets',
            MODEL_FAILOVER_THRESHOLD: '5',
            JUDGE_FALLBACK_MODEL_ID: mockConfig.judgeFallbackModelId,
          }),
        },
      });
      const policies = Object.values(knowledgeTemplate.findResources('AWS::IAM::Policy'))
        .filter(p => JSON.stringify(p.Properties.Roles).includes('LlmJudgeFn'));
      const statements = policies.flatMap(p => p.Properties.PolicyDocument.Statement);
      expect(statements.some(s =>
        JSON.stringify(s.Action).includes('dynamodb:UpdateItem')
        && JSON.stringify(s.Action).includes('dynamodb:BatchGetItem')
        && JSON.stringify(s.Resource).includes('accelerator-cost-budgets'),
      )).toBe(true);
    });

    it('Lambdas get the vector store backend, bucket and registry table', () => {
      const { knowledgeTemplate: s3v } = build(false);
      s3v.hasResourceProperties('AWS::Lambda::Function', {
        FunctionName: 'accelerator-feedback-loop',
        Environment: {
          Variables: Match.objectLike({
            VECTOR_STORE_BACKEND:    's3vectors',
            S3_VECTOR_BUCKET_NAME:   VECTOR_BUCKET,
            USE_CASE_REGISTRY_TABLE: 'accelerator-use-case-registry',
          }),
        },
      });
    });

    it('gives no Lambda a shared index to fall back to', () => {
      const vars = Object.values(knowledgeTemplate.findResources('AWS::Lambda::Function'))
        .map((fn) => Object.keys(fn.Properties.Environment?.Variables ?? {}));
      expect(vars.flat()).not.toContain('INDEX_NAME');
      expect(vars.flat()).not.toContain('DEFAULT_INDEX');
    });
  });

  describe('S3 event notification', () => {
    // The feedback bucket → SQS notification lives in Foundation (see
    // foundation.test.ts); the helper stack must not carry one pointing back here.
    it('helper (foundation) stack has no notification targeting the knowledge stack', () => {
      helperTemplate.resourceCountIs('Custom::S3BucketNotifications', 0);
    });
  });

  describe('Bedrock Knowledge Bases', () => {
    const fnWith = (template: Template, functionName: string) =>
      Object.values(template.findResources('AWS::Lambda::Function', { Properties: { FunctionName: functionName } }))[0];
    const retrieveGrantees = (template: Template) => Object.values(template.findResources('AWS::IAM::Policy'))
      .filter(p => JSON.stringify(p.Properties.PolicyDocument).includes('bedrock:Retrieve'))
      .map(p => JSON.stringify(p.Properties.Roles));

    test('bedrock-kb retrieval: inbound-rag gets the KB ID and Retrieve on that KB', () => {
      const { knowledgeTemplate } = build(false, {
        vectorStoreBackend: 'bedrock-kb', bedrockKnowledgeBaseId: 'KB123', bedrockKnowledgeBaseDataSourceId: 'DS123',
      });
      const fn = fnWith(knowledgeTemplate, 'accelerator-inbound-rag');
      expect(fn.Properties.Environment.Variables.BEDROCK_KB_ID).toBe('KB123');
      const grantees = retrieveGrantees(knowledgeTemplate);
      expect(grantees).toHaveLength(1);
      expect(grantees[0]).toContain('InboundRagFn');
      expect(JSON.stringify(knowledgeTemplate.toJSON())).toContain('knowledge-base/KB123');
    });

    test('bedrock-kb judge grounding: the judge gets the source, KB ID and Retrieve', () => {
      const { knowledgeTemplate } = build(true, { judgeGroundingSource: 'bedrock-kb', judgeKnowledgeBaseId: 'JKB1' });
      const env = fnWith(knowledgeTemplate, 'accelerator-llm-judge').Properties.Environment.Variables;
      expect(env.JUDGE_GROUNDING_SOURCE).toBe('bedrock-kb');
      expect(env.JUDGE_KB_ID).toBe('JKB1');
      const grantees = retrieveGrantees(knowledgeTemplate);
      expect(grantees).toHaveLength(1);
      expect(grantees[0]).toContain('LlmJudgeFn');
    });

    test('a Knowledge Base alongside s3vectors still gets inbound-rag Retrieve, for use cases that choose it', () => {
      // Foundation passes a KB through with enableBedrockKnowledgeBase; the default stays s3vectors
      const { knowledgeTemplate } = build(false, {
        vectorStoreBackend: 's3vectors', bedrockKnowledgeBaseId: 'KB123', bedrockKnowledgeBaseDataSourceId: 'DS123',
      });
      const env = fnWith(knowledgeTemplate, 'accelerator-inbound-rag').Properties.Environment.Variables;
      expect(env.VECTOR_STORE_BACKEND).toBe('s3vectors');
      expect(env.BEDROCK_KB_ID).toBe('KB123');
      expect(retrieveGrantees(knowledgeTemplate)[0]).toContain('InboundRagFn');
    });

    test('no Retrieve permission without a Knowledge Base configured', () => {
      const { knowledgeTemplate } = build(true);
      expect(retrieveGrantees(knowledgeTemplate)).toHaveLength(0);
    });
  });
  describe('Reranking', () => {
    const inboundRag = (template: Template) => Object.values(template.findResources('AWS::Lambda::Function', {
      Properties: { FunctionName: 'accelerator-inbound-rag' },
    }))[0].Properties.Environment.Variables;

    test('without a rerank model, nothing is reranked and nothing is granted', () => {
      const { knowledgeTemplate } = build(false);
      expect(inboundRag(knowledgeTemplate).RERANK_MODEL_ID).toBe('');
      expect(JSON.stringify(knowledgeTemplate.toJSON())).not.toContain('bedrock:Rerank');
    });

    test('inbound-rag gets the model, its Region and only the listed models to invoke there', () => {
      const { knowledgeTemplate } = build(false, { rerankModelId: 'amazon.rerank-v1:0', rerankRegion: 'eu-central-1',
        allowedRerankModelIds: ['amazon.rerank-v1:0'] });
      const env = inboundRag(knowledgeTemplate);
      expect(env.RERANK_MODEL_ID).toBe('amazon.rerank-v1:0');
      expect(env.RERANK_REGION).toBe('eu-central-1');
      expect(env.ALLOWED_RERANK_MODEL_IDS).toBe('["amazon.rerank-v1:0"]');
      knowledgeTemplate.hasResourceProperties('AWS::IAM::Policy', {
        PolicyDocument: {
          Statement: Match.arrayWith([
            Match.objectLike({ Sid: 'BedrockRerank', Action: 'bedrock:Rerank', Resource: '*' }),
            Match.objectLike({
              Sid: 'BedrockRerankModel',
              Action: 'bedrock:InvokeModel',
              Resource: 'arn:aws:bedrock:eu-central-1::foundation-model/amazon.rerank-v1:0',
            }),
          ]),
        },
      });
    });

    test('without allowedRerankModelIds, either known rerank model can be invoked', () => {
      const { knowledgeTemplate } = build(false, { rerankModelId: 'amazon.rerank-v1:0', rerankRegion: 'eu-central-1' });
      expect(inboundRag(knowledgeTemplate).ALLOWED_RERANK_MODEL_IDS).toBe('[]');
      knowledgeTemplate.hasResourceProperties('AWS::IAM::Policy', {
        PolicyDocument: {
          Statement: Match.arrayWith([
            Match.objectLike({
              Sid: 'BedrockRerankModel',
              Resource: [
                'arn:aws:bedrock:eu-central-1::foundation-model/amazon.rerank-v1:0',
                'arn:aws:bedrock:eu-central-1::foundation-model/cohere.rerank-v3-5:0',
              ],
            }),
          ]),
        },
      });
    });

    test("rerankRegion defaults to the deployment's Region", () => {
      const { knowledgeTemplate } = build(false, { rerankModelId: 'amazon.rerank-v1:0', region: 'eu-west-3' });
      expect(inboundRag(knowledgeTemplate).RERANK_REGION).toBe('eu-west-3');
    });
  });
});
