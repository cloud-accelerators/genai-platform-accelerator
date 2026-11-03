import * as cdk from 'aws-cdk-lib';
import { Template, Match } from 'aws-cdk-lib/assertions';
import { AcceleratorFoundationStack } from '../lib/stacks/foundation';
import { mockConfig } from './fixtures/mock-config';

const ACCOUNT = '123456789012';
const REGION = 'eu-west-1';

const VPC_CONTEXT_KEY =
  `vpc-provider:account=${ACCOUNT}:filter.vpc-id=${mockConfig.vpcId}:region=${REGION}:returnAsymmetricSubnets=true`;

function buildStack(config: typeof mockConfig = mockConfig): Template {
  const app = new cdk.App();
  app.node.setContext(VPC_CONTEXT_KEY, {
    vpcId: mockConfig.vpcId,
    vpcCidrBlock: '10.0.0.0/16',
    availabilityZones: mockConfig.availabilityZones,
    ownerAccountId: ACCOUNT,
    region: REGION,
    subnetGroups: [
      {
        name: 'Private',
        type: 'Private',
        subnets: mockConfig.privateSubnetIds.map((subnetId, i) => ({
          subnetId,
          availabilityZone: mockConfig.availabilityZones[i],
          routeTableId: ['rtb-aaa111', 'rtb-bbb222'][i],
        })),
      },
    ],
  });

  const stack = new AcceleratorFoundationStack(app, 'TestFoundation', {
    config,
    tags: { Environment: 'test', Owner: 'test' },
    env: { account: ACCOUNT, region: REGION },
  });
  return Template.fromStack(stack);
}

describe('AcceleratorFoundationStack', () => {
  let template: Template;

  beforeAll(() => {
    template = buildStack();
  });

  it('does not build or export the shared utils layer', () => {
    // Each consuming stack builds its own copy; an export would lock every utils.py change
    template.resourceCountIs('AWS::Lambda::LayerVersion', 0);
  });

  describe('S3 buckets', () => {
    it('creates KnowledgeBucket with versioning and blocked public access', () => {
      template.hasResourceProperties('AWS::S3::Bucket', {
        VersioningConfiguration: { Status: 'Enabled' },
        PublicAccessBlockConfiguration: {
          BlockPublicAcls: true,
          BlockPublicPolicy: true,
          IgnorePublicAcls: true,
          RestrictPublicBuckets: true,
        },
        BucketEncryption: {
          ServerSideEncryptionConfiguration: Match.arrayWith([
            Match.objectLike({
              ServerSideEncryptionByDefault: { SSEAlgorithm: 'AES256' },
            }),
          ]),
        },
      });
    });

    it('creates exactly three buckets', () => {
      template.resourceCountIs('AWS::S3::Bucket', 3);
    });

    it('audit bucket has a glacier lifecycle transition', () => {
      template.hasResourceProperties('AWS::S3::Bucket', {
        LifecycleConfiguration: {
          Rules: Match.arrayWith([
            Match.objectLike({
              Transitions: Match.arrayWith([
                Match.objectLike({ StorageClass: 'GLACIER' }),
              ]),
            }),
          ]),
        },
      });
    });
  });

  describe('DynamoDB tables', () => {
    it('all tables use PAY_PER_REQUEST billing mode', () => {
      const tables = template.findResources('AWS::DynamoDB::Table');
      for (const [, resource] of Object.entries(tables)) {
        expect((resource as any).Properties.BillingMode).toBe('PAY_PER_REQUEST');
      }
    });

    it('semantic cache table has TTL enabled', () => {
      template.hasResourceProperties('AWS::DynamoDB::Table', {
        TableName: 'accelerator-semantic-cache',
        TimeToLiveSpecification: { AttributeName: 'ttl', Enabled: true },
      });
    });

    it('HITL queue table has a byStatus GSI', () => {
      template.hasResourceProperties('AWS::DynamoDB::Table', {
        TableName: 'accelerator-hitl-queue',
        GlobalSecondaryIndexes: Match.arrayWith([
          Match.objectLike({ IndexName: 'byStatus' }),
        ]),
      });
    });

    it('metrics table has a byDate GSI', () => {
      template.hasResourceProperties('AWS::DynamoDB::Table', {
        TableName: 'accelerator-metrics',
        GlobalSecondaryIndexes: Match.arrayWith([
          Match.objectLike({ IndexName: 'byDate' }),
        ]),
      });
    });

    it('conversation table has TTL and composite key', () => {
      template.hasResourceProperties('AWS::DynamoDB::Table', {
        TableName: 'accelerator-conversations',
        TimeToLiveSpecification: { AttributeName: 'ttl', Enabled: true },
        KeySchema: Match.arrayWith([
          Match.objectLike({ AttributeName: 'sessionId', KeyType: 'HASH' }),
          Match.objectLike({ AttributeName: 'turnIndex', KeyType: 'RANGE' }),
        ]),
      });
    });

    it('creates eight DynamoDB tables', () => {
      template.resourceCountIs('AWS::DynamoDB::Table', 8);
    });
  });

  describe('IAM role', () => {
    it('creates an AgentCore Memory service role trusting bedrock-agentcore.amazonaws.com', () => {
      template.hasResourceProperties('AWS::IAM::Role', {
        AssumeRolePolicyDocument: {
          Statement: Match.arrayWith([
            Match.objectLike({
              Principal: { Service: 'bedrock-agentcore.amazonaws.com' },
              Action: 'sts:AssumeRole',
            }),
          ]),
        },
      });
    });

    it('creates only the AgentCore Memory role plus the CDK S3-notifications handler role', () => {
      template.resourceCountIs('AWS::IAM::Role', 2);
    });
  });

  describe('Ingestion and feedback queues', () => {
    it('creates accelerator-ingestion-queue with a DLQ after 3 receives', () => {
      template.hasResourceProperties('AWS::SQS::Queue', {
        QueueName: 'accelerator-ingestion-queue',
        VisibilityTimeout: 660,
        RedrivePolicy: Match.objectLike({ maxReceiveCount: 3 }),
      });
    });

    it('creates accelerator-ingestion-dlq', () => {
      template.hasResourceProperties('AWS::SQS::Queue', {
        QueueName: 'accelerator-ingestion-dlq',
      });
    });

    it('sends documents/ object-created events from the knowledge bucket to the queue', () => {
      template.hasResourceProperties('Custom::S3BucketNotifications', {
        NotificationConfiguration: {
          QueueConfigurations: [Match.objectLike({
            Events: ['s3:ObjectCreated:*'],
            Filter: { Key: { FilterRules: [{ Name: 'prefix', Value: 'documents/' }] } },
          })],
        },
      });
    });

    it('creates accelerator-feedback-queue with a DLQ after 3 receives', () => {
      template.hasResourceProperties('AWS::SQS::Queue', {
        QueueName: 'accelerator-feedback-queue',
        RedrivePolicy: Match.objectLike({ maxReceiveCount: 3 }),
      });
      template.hasResourceProperties('AWS::SQS::Queue', {
        QueueName: 'accelerator-feedback-dlq',
      });
    });

    it('sends corrections/ object-created events from the feedback bucket to the queue', () => {
      template.hasResourceProperties('Custom::S3BucketNotifications', {
        NotificationConfiguration: {
          QueueConfigurations: [Match.objectLike({
            Events: ['s3:ObjectCreated:*'],
            Filter: { Key: { FilterRules: [{ Name: 'prefix', Value: 'corrections/' }] } },
          })],
        },
      });
    });
  });

  // A collection bills a minimum of 2 OCUs from the moment it exists, so it is
  // only created for the opensearch backend. mockConfig uses s3vectors.
  describe('OpenSearch Serverless — default s3vectors backend', () => {
    it('creates no collection or security policies', () => {
      template.resourceCountIs('AWS::OpenSearchServerless::Collection', 0);
      template.resourceCountIs('AWS::OpenSearchServerless::SecurityPolicy', 0);
    });

    it('creates no aoss VPC endpoint', () => {
      expect(JSON.stringify(template.findResources('AWS::EC2::VPCEndpoint'))).not.toContain('.aoss');
    });
  });

  describe('OpenSearch Serverless — opensearch backend', () => {
    let osTemplate: Template;

    beforeAll(() => {
      osTemplate = buildStack({ ...mockConfig, vectorStoreBackend: 'opensearch' });
    });

    it('creates VECTORSEARCH collection', () => {
      osTemplate.hasResourceProperties('AWS::OpenSearchServerless::Collection', {
        Name: 'accelerator-kb',
        Type: 'VECTORSEARCH',
      });
    });

    it('creates encryption and network security policies', () => {
      osTemplate.hasResourceProperties('AWS::OpenSearchServerless::SecurityPolicy', {
        Type: 'encryption',
      });
      osTemplate.hasResourceProperties('AWS::OpenSearchServerless::SecurityPolicy', {
        Type: 'network',
      });
    });

    it('creates the aoss VPC endpoint the network policy depends on', () => {
      expect(JSON.stringify(osTemplate.findResources('AWS::EC2::VPCEndpoint'))).toContain('.aoss');
    });
  });

  describe('execute-api VPC endpoint private DNS', () => {
    // Private DNS sends every *.execute-api address in the VPC to the endpoint,
    // which blocks the Lambdas' WebSocket pushes in regional-waf mode
    const executeApiEndpoint = (t: Template) => Object.values(t.findResources('AWS::EC2::VPCEndpoint'))
      .find((r: any) => JSON.stringify(r.Properties.ServiceName).includes('execute-api')) as any;

    it('is off with regional-waf, so pushes reach the public WebSocket API', () => {
      expect(executeApiEndpoint(template).Properties.PrivateDnsEnabled).toBe(false);
    });

    it('is on with the private network modes, which need it to reach the private API', () => {
      const privateTemplate = buildStack({ ...mockConfig, networkMode: 'private' });
      expect(executeApiEndpoint(privateTemplate).Properties.PrivateDnsEnabled).toBe(true);
    });
  });

  describe('Bedrock Knowledge Base — bedrock-kb backend', () => {
    let kbTemplate: Template;

    beforeAll(() => {
      kbTemplate = buildStack({
        ...mockConfig, vectorStoreBackend: 'bedrock-kb', embeddingModelId: 'amazon.titan-embed-text-v2:0',
      });
    });

    it('keeps the S3 Vectors bucket, so switching backends does not delete it', () => {
      kbTemplate.resourceCountIs('AWS::S3Vectors::VectorBucket', 1);
    });

    it('creates an index sized for the embedding model with Bedrock fields non-filterable', () => {
      kbTemplate.hasResourceProperties('AWS::S3Vectors::Index', {
        IndexName: 'accelerator-bedrock-kb',
        Dimension: 1024,
        MetadataConfiguration: {
          NonFilterableMetadataKeys: ['AMAZON_BEDROCK_TEXT', 'AMAZON_BEDROCK_METADATA'],
        },
      });
    });

    it('creates the knowledge base on S3 Vectors', () => {
      kbTemplate.hasResourceProperties('AWS::Bedrock::KnowledgeBase', {
        StorageConfiguration: { Type: 'S3_VECTORS' },
      });
    });

    it('syncs only the documents/ prefix of the knowledge bucket', () => {
      kbTemplate.hasResourceProperties('AWS::Bedrock::DataSource', {
        DataSourceConfiguration: {
          Type: 'S3',
          S3Configuration: { InclusionPrefixes: ['documents/'] },
        },
      });
    });

    it('creates nothing when config names an existing knowledge base', () => {
      const existing = buildStack({
        ...mockConfig, vectorStoreBackend: 'bedrock-kb',
        bedrockKnowledgeBaseId: 'KB123', bedrockKnowledgeBaseDataSourceId: 'DS123',
      });
      existing.resourceCountIs('AWS::Bedrock::KnowledgeBase', 0);
      existing.resourceCountIs('AWS::S3Vectors::VectorBucket', 0);
    });

    it('rejects an embedding model whose vector size it does not know', () => {
      expect(() => buildStack({
        ...mockConfig, vectorStoreBackend: 'bedrock-kb', embeddingModelId: 'example.unknown-embed',
      })).toThrow(/EMBEDDING_DIMENSIONS/);
    });

    it('rejects an existing knowledge base without its data source', () => {
      expect(() => buildStack({
        ...mockConfig, vectorStoreBackend: 'bedrock-kb', bedrockKnowledgeBaseId: 'KB123',
      })).toThrow(/bedrockKnowledgeBaseDataSourceId/);
    });

    it('creates no knowledge base with the default s3vectors backend', () => {
      template.resourceCountIs('AWS::Bedrock::KnowledgeBase', 0);
    });

    it('creates one alongside s3vectors with enableBedrockKnowledgeBase', () => {
      const both = buildStack({ ...mockConfig, enableBedrockKnowledgeBase: true });
      both.resourceCountIs('AWS::S3Vectors::VectorBucket', 1);
      both.resourceCountIs('AWS::Bedrock::KnowledgeBase', 1);
      both.resourceCountIs('AWS::Bedrock::DataSource', 1);
    });
  });
});
