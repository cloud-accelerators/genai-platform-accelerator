import { Annotations, Template, Match } from 'aws-cdk-lib/assertions';
import { AcceleratorFoundationStack } from '../lib/stacks/foundation';
import { mockConfig } from './fixtures/mock-config';
import { createTestApp } from './fixtures/stack-builder';

const ACCOUNT = '123456789012';
const REGION = 'eu-west-1';

function buildStack(config: typeof mockConfig = mockConfig): Template {
  // The VPC comes from the config, so the app needs no lookup context
  const app = createTestApp();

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

    it('creates exactly two buckets', () => {
      template.resourceCountIs('AWS::S3::Bucket', 2);
    });

    it('every bucket deletes old versions after 90 days, then delete markers left on their own', () => {
      for (const bucket of Object.values(template.findResources('AWS::S3::Bucket'))) {
        expect(bucket.Properties.LifecycleConfiguration.Rules).toEqual([expect.objectContaining({
          Status: 'Enabled',
          NoncurrentVersionExpiration: { NoncurrentDays: 90 },
          ExpiredObjectDeleteMarker: true,
        })]);
      }
    });

    it('every bucket refuses requests not made over HTTPS', () => {
      const policies = Object.values(template.findResources('AWS::S3::BucketPolicy'));
      expect(policies).toHaveLength(2);
      for (const policy of policies) {
        expect(policy.Properties.PolicyDocument.Statement).toEqual(expect.arrayContaining([
          expect.objectContaining({
            Effect: 'Deny',
            Action: 's3:*',
            Condition: { Bool: { 'aws:SecureTransport': 'false' } },
          }),
        ]));
      }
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

    it('semantic cache index has only what a lookup compares, not questions or answers', () => {
      template.hasResourceProperties('AWS::DynamoDB::Table', {
        TableName: 'accelerator-semantic-cache',
        KeySchema: [{ AttributeName: 'cacheKey', KeyType: 'HASH' }],
        GlobalSecondaryIndexes: [{
          IndexName: 'byNamespace',
          KeySchema: [
            { AttributeName: 'namespace', KeyType: 'HASH' },
            { AttributeName: 'ttl', KeyType: 'RANGE' },
          ],
          Projection: { ProjectionType: 'INCLUDE', NonKeyAttributes: ['vector', 'embeddingModel'] },
        }],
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

    it('conversation table lists each caller\'s sessions by most recently used', () => {
      template.hasResourceProperties('AWS::DynamoDB::Table', {
        TableName: 'accelerator-conversations',
        GlobalSecondaryIndexes: Match.arrayWith([
          Match.objectLike({
            IndexName: 'byUser',
            KeySchema: [
              { AttributeName: 'userId', KeyType: 'HASH' },
              { AttributeName: 'updatedAt', KeyType: 'RANGE' },
            ],
          }),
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

    it('creates nine DynamoDB tables', () => {
      template.resourceCountIs('AWS::DynamoDB::Table', 9);
    });

    it('has point-in-time recovery on every table that holds what nothing else can recreate', () => {
      const recoverable = Object.values(template.findResources('AWS::DynamoDB::Table'))
        .filter(t => t.Properties.PointInTimeRecoverySpecification?.PointInTimeRecoveryEnabled)
        .map(t => t.Properties.TableName as string);
      expect(recoverable.sort()).toEqual([
        'accelerator-conversations', 'accelerator-hitl-queue', 'accelerator-metrics',
        'accelerator-semantic-cache', 'accelerator-use-case-history', 'accelerator-use-case-registry']);
    });

    it('streams every change to the registry, with the use case before and after', () => {
      template.hasResourceProperties('AWS::DynamoDB::Table', {
        TableName: 'accelerator-use-case-registry',
        StreamSpecification: { StreamViewType: 'NEW_AND_OLD_IMAGES' },
      });
    });

    it('keeps the use case history for good, with point-in-time recovery', () => {
      const [table] = Object.values(template.findResources('AWS::DynamoDB::Table', {
        Properties: { TableName: 'accelerator-use-case-history' } }));
      expect(table.DeletionPolicy).toBe('Retain');
      expect(table.Properties.TimeToLiveSpecification).toBeUndefined();
      expect(table.Properties.PointInTimeRecoverySpecification).toEqual({ PointInTimeRecoveryEnabled: true });
      expect(table.Properties.KeySchema).toEqual([
        { AttributeName: 'useCaseId', KeyType: 'HASH' }, { AttributeName: 'changeId', KeyType: 'RANGE' }]);
    });
  });

  describe('AgentCore Memory', () => {
    it('extracts only user preferences, filed under the user, use case and session, for 90 days', () => {
      const memories = Object.values(template.findResources('AWS::BedrockAgentCore::Memory'));
      expect(memories).toHaveLength(1);
      const strategies = memories[0].Properties.MemoryStrategies as Record<string, unknown>[];
      expect(strategies).toHaveLength(1);
      expect(Object.keys(strategies[0])).toEqual(['UserPreferenceMemoryStrategy']);
      expect(JSON.stringify(strategies)).toContain(
        '/accelerator/users/{actorId}/use-cases/{usecase}/{sessionId}/preferences');
      // Without its definition, AgentCore refuses a template that uses the variable
      expect(memories[0].Properties.NamespaceKeys).toEqual([{ Key: 'usecase' }]);
      // Events and extracted memories expire separately; without its own expiry, a memory is kept for good
      expect(memories[0].Properties.EventExpiryDuration).toBe(90);
      expect(strategies[0]).toMatchObject({
        UserPreferenceMemoryStrategy: { RecordExpirySpecification: { RecordExpiryDurationDays: 90 } } });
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

    it('sends documents/ object-created and object-removed events from the knowledge bucket to the queue', () => {
      const documents = { Key: { FilterRules: [{ Name: 'prefix', Value: 'documents/' }] } };
      template.hasResourceProperties('Custom::S3BucketNotifications', {
        NotificationConfiguration: {
          QueueConfigurations: [
            Match.objectLike({ Events: ['s3:ObjectCreated:*'], Filter: documents }),
            Match.objectLike({ Events: ['s3:ObjectRemoved:*'], Filter: documents }),
          ],
        },
      });
    });

    it('creates accelerator-feedback-queue with a DLQ after 3 receives', () => {
      template.hasResourceProperties('AWS::SQS::Queue', {
        QueueName: 'accelerator-feedback-queue',
        RedrivePolicy: Match.objectLike({ maxReceiveCount: 3 }),
        // At least the feedback loop's 2-minute timeout (knowledge.test.ts)
        VisibilityTimeout: 180,
      });
      template.hasResourceProperties('AWS::SQS::Queue', {
        QueueName: 'accelerator-feedback-dlq',
      });
    });

    it('refuses requests that don\'t use TLS on all four queues', () => {
      const policies = Object.values(template.findResources('AWS::SQS::QueuePolicy'));
      const tlsOnly = policies.filter(p => p.Properties.PolicyDocument.Statement.some((s: any) =>
        s.Effect === 'Deny' && s.Condition?.Bool?.['aws:SecureTransport'] === 'false'));
      const queues = tlsOnly.flatMap(p => p.Properties.Queues.map((q: any) => q.Ref));
      expect(queues.sort()).toEqual(Object.keys(template.findResources('AWS::SQS::Queue')).sort());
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
      template.resourceCountIs('AWS::OpenSearchServerless::VpcEndpoint', 0);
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

    // A Classic collection's data plane is reached through OpenSearch Serverless's
    // own endpoint; an EC2 one for com.amazonaws.<region>.aoss is the control plane's
    it('creates an OpenSearch Serverless VPC endpoint, and lets only it reach the collection', () => {
      osTemplate.hasResourceProperties('AWS::OpenSearchServerless::VpcEndpoint', {
        Name: 'accelerator-kb-vpce',
        SubnetIds: Match.anyValue(),
        SecurityGroupIds: Match.anyValue(),
      });
      expect(JSON.stringify(osTemplate.findResources('AWS::EC2::VPCEndpoint'))).not.toContain('.aoss');
      const [endpointId] = Object.keys(osTemplate.findResources('AWS::OpenSearchServerless::VpcEndpoint'));
      const network = Object.values(osTemplate.findResources('AWS::OpenSearchServerless::SecurityPolicy'))
        .find((r: any) => r.Properties.Type === 'network') as any;
      expect(JSON.stringify(network.Properties.Policy)).toContain('"AllowFromPublic\\":false');
      expect(network.Properties.Policy['Fn::Sub'][1]).toEqual({ AossVpceId: { 'Fn::GetAtt': [endpointId, 'Id'] } });
    });
  });

  describe('Interface VPC endpoints (ADR-021)', () => {
    const services = (t: Template) => Object.values(t.findResources('AWS::EC2::VPCEndpoint'))
      .filter((r: any) => r.Properties.VpcEndpointType === 'Interface')
      .map((r: any) => JSON.stringify(r.Properties.ServiceName).match(/\.([a-z-]+)"/)![1])
      .sort();

    it('creates Bedrock Runtime, Textract and Comprehend by default (pre-validation is on)', () => {
      expect(services(template)).toEqual(['bedrock-runtime', 'comprehend', 'textract']);
    });

    it('never creates Rekognition until requests can carry an image', () => {
      const all = buildStack({ ...mockConfig, networkMode: 'private', enablePiiScrubbing: true });
      expect(services(all)).not.toContain('rekognition');
    });

    it('skips Comprehend when pre-validation and PII scrubbing are both off', () => {
      const t = buildStack({ ...mockConfig, enablePreValidation: false, enablePiiScrubbing: false });
      expect(services(t)).toEqual(['bedrock-runtime', 'textract']);
    });

    it('creates Comprehend for PII scrubbing alone', () => {
      const t = buildStack({ ...mockConfig, enablePreValidation: false, enablePiiScrubbing: true });
      expect(services(t)).toContain('comprehend');
    });

    it('skips execute-api with regional-waf, whose private DNS would block WebSocket pushes', () => {
      expect(services(template)).not.toContain('execute-api');
    });

    it.each(['private', 'private-alb-waf'] as const)(
      'creates execute-api with private DNS in %s mode, which needs it to reach the API',
      (networkMode) => {
        const t = buildStack({ ...mockConfig, networkMode });
        const endpoint = Object.values(t.findResources('AWS::EC2::VPCEndpoint'))
          .find((r: any) => JSON.stringify(r.Properties.ServiceName).includes('execute-api')) as any;
        expect(endpoint.Properties.PrivateDnsEnabled).toBe(true);
      },
    );
  });

  it('lets browsers upload documents to the knowledge bucket with presigned PUT URLs', () => {
    template.hasResourceProperties('AWS::S3::Bucket', {
      BucketName: Match.stringLikeRegexp('knowledge'),
      CorsConfiguration: { CorsRules: [Match.objectLike({ AllowedMethods: ['PUT'], AllowedOrigins: ['*'] })] },
    });
  });

  describe('VPC from the config', () => {
    it('adds the S3 and DynamoDB gateway endpoints to the configured route tables', () => {
      const gateways = Object.values(template.findResources('AWS::EC2::VPCEndpoint'))
        .filter((r: any) => r.Properties.VpcEndpointType === 'Gateway') as any[];
      expect(gateways).toHaveLength(2);
      for (const g of gateways) {
        expect(g.Properties.VpcId).toBe(mockConfig.vpcId);
        expect(g.Properties.RouteTableIds).toEqual(mockConfig.privateSubnetRouteTableIds);
      }
    });

    it('puts the interface endpoints in the configured subnets only', () => {
      const t = buildStack({
        ...mockConfig,
        privateSubnetIds: ['subnet-0aaa1111', 'subnet-0bbb2222', 'subnet-0ccc3333'],
        availabilityZones: ['eu-west-1a', 'eu-west-1b', 'eu-west-1c'],
        privateSubnetRouteTableIds: ['rtb-aaa111', 'rtb-bbb222', 'rtb-ccc333'],
      });
      const endpoint = Object.values(t.findResources('AWS::EC2::VPCEndpoint'))
        .find((r: any) => r.Properties.VpcEndpointType === 'Interface') as any;
      expect(endpoint.Properties.SubnetIds).toEqual(['subnet-0aaa1111', 'subnet-0bbb2222', 'subnet-0ccc3333']);
    });

    it('lets the whole VPC CIDR reach the interface endpoints over HTTPS', () => {
      template.hasResourceProperties('AWS::EC2::SecurityGroup', Match.objectLike({
        GroupName: 'accelerator-lambda-sg',
        SecurityGroupIngress: Match.arrayWith([
          Match.objectLike({ CidrIp: mockConfig.vpcCidrBlock, FromPort: 443, ToPort: 443 }),
        ]),
      }));
    });

    it('refuses vpc settings that are missing', () => {
      expect(() => buildStack({ ...mockConfig, privateSubnetRouteTableIds: undefined }))
        .toThrow(/privateSubnetRouteTableIds needs one entry/);
    });
  });

  describe('Strands image', () => {
    // Orchestration builds it as a CDK asset in the bootstrap repository
    it('has no image repository of its own', () => {
      template.resourceCountIs('AWS::ECR::Repository', 0);
    });
  });

  describe('AgentCore Runtime security group', () => {
    const agentcoreGroup = (t: Template) => Object.entries(t.findResources('AWS::EC2::SecurityGroup'))
      .find(([id]) => id.startsWith('AgentCoreSecurityGroup'))!;

    it('is kept when the stack is deleted, so the teardown doesn\'t wait for AgentCore', () => {
      const [, group] = agentcoreGroup(template) as [string, any];
      expect(group.DeletionPolicy).toBe('Retain');
      expect(group.UpdateReplacePolicy).toBe('Retain');
    });

    it('has a generated name, so a group left behind never blocks the next deploy', () => {
      const [, group] = agentcoreGroup(template) as [string, any];
      expect(group.Properties.GroupName).toBeUndefined();
      expect(group.Properties.Tags).toEqual(
        expect.arrayContaining([{ Key: 'Name', Value: 'accelerator-agentcore-sg' }]));
    });

    it('can reach the VPC endpoints over HTTPS', () => {
      const [id] = agentcoreGroup(template);
      template.hasResourceProperties('AWS::EC2::SecurityGroupIngress', {
        IpProtocol: 'tcp', FromPort: 443, ToPort: 443,
        SourceSecurityGroupId: { 'Fn::GetAtt': [id, 'GroupId'] },
      });
    });

    it('is created with agentcoreInVpc false too, so switching it changes only Orchestration', () => {
      const t = buildStack({ ...mockConfig, agentcoreInVpc: false });
      expect(agentcoreGroup(t)).toBeDefined();
    });
  });

  describe('serviceNetwork public (ADR-021)', () => {
    const publicConfig = { ...mockConfig, serviceNetwork: 'public' as const, vpcId: undefined };

    it('creates no security group or VPC endpoints', () => {
      const t = buildStack(publicConfig);
      t.resourceCountIs('AWS::EC2::SecurityGroup', 0);
      t.resourceCountIs('AWS::EC2::VPCEndpoint', 0);
    });

    it('shares no VPC or security group with the other stacks', () => {
      const app = createTestApp();
      const stack = new AcceleratorFoundationStack(app, 'PublicFoundation', {
        config: publicConfig, tags: {}, env: { account: ACCOUNT, region: REGION },
      });
      expect(stack.outputs.vpc).toBeUndefined();
      expect(stack.outputs.lambdaSg).toBeUndefined();
      expect(stack.outputs.agentcoreSg).toBeUndefined();
      expect(stack.outputs.executeApiVpcEndpointId).toBeUndefined();
    });

    it('refuses the opensearch backend, whose collection needs a VPC endpoint', () => {
      expect(() => buildStack({ ...publicConfig, vectorStoreBackend: 'opensearch' }))
        .toThrow(/can't use vectorStoreBackend "opensearch"/);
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

    it("keeps Bedrock's default parser and the data source's name without a parsing model", () => {
      kbTemplate.hasResourceProperties('AWS::Bedrock::DataSource', {
        Name: 'accelerator-knowledge',
        VectorIngestionConfiguration: Match.absent(),
        // A replaced data source takes its passages with it
        DataDeletionPolicy: 'DELETE',
      });
    });

    it('syncs each new data source, so a replaced one reads every document again', () => {
      const syncs = Object.values(kbTemplate.findResources('Custom::AWS'))
        .map((r: any) => JSON.stringify(r.Properties.Update))
        .filter((u) => u.includes('StartIngestionJob'));
      expect(syncs).toHaveLength(1);
    });

    it("writes the data source's ID to an SSM parameter, never an export", () => {
      kbTemplate.hasResourceProperties('AWS::SSM::Parameter', {
        Name: '/accelerator-knowledge-base-data-source',
      });
      const outputs = JSON.stringify(kbTemplate.toJSON().Outputs ?? {});
      expect(outputs).not.toContain('KnowledgeBaseDataSource');
    });

    describe('with a parsing model', () => {
      const model = 'eu.anthropic.claude-haiku-4-5-20251001-v1:0';
      let parsed: Template;
      beforeAll(() => {
        parsed = buildStack({ ...mockConfig, vectorStoreBackend: 'bedrock-kb', knowledgeBaseParsingModelId: model });
      });

      it('parses with the model under a name of its own, with no image storage the Knowledge Base lacks', () => {
        parsed.hasResourceProperties('AWS::Bedrock::DataSource', {
          Name: Match.stringLikeRegexp('^accelerator-knowledge-[0-9a-f]{8}$'),
          VectorIngestionConfiguration: {
            ParsingConfiguration: {
              ParsingStrategy: 'BEDROCK_FOUNDATION_MODEL',
              BedrockFoundationModelConfiguration: {
                ModelArn: Match.stringLikeRegexp(`inference-profile/${model}`),
                ParsingModality: Match.absent(),
              },
            },
          },
        });
      });

      it("lets the Knowledge Base's role call the model through its profile", () => {
        const statements = Object.values(parsed.findResources('AWS::IAM::Policy'))
          .flatMap((p: any) => p.Properties.PolicyDocument.Statement)
          .filter((st: any) => ([] as string[]).concat(st.Action).includes('bedrock:InvokeModel'));
        const resources = JSON.stringify(statements.map((st: any) => st.Resource));
        expect(resources).toContain(`inference-profile/${model}`);
        expect(resources).toContain('foundation-model/anthropic.claude-haiku-4-5-20251001-v1:0');
        expect(resources).toContain(`foundation-model/${mockConfig.embeddingModelId}`);
      });

      it('lets the role look up the inference profile, which Bedrock does before parsing with it', () => {
        const lookups = Object.values(parsed.findResources('AWS::IAM::Policy'))
          .flatMap((p: any) => p.Properties.PolicyDocument.Statement)
          .filter((st: any) => ([] as string[]).concat(st.Action).includes('bedrock:GetInferenceProfile'));
        expect(lookups).toHaveLength(1);
        expect(JSON.stringify(lookups[0].Resource)).toContain(`inference-profile/${model}`);
        expect(JSON.stringify(lookups[0].Resource)).not.toContain('foundation-model');
      });
    });

    it('creates nothing when config names an existing knowledge base, but still names its data source', () => {
      const existing = buildStack({
        ...mockConfig, vectorStoreBackend: 'bedrock-kb',
        bedrockKnowledgeBaseId: 'KB123', bedrockKnowledgeBaseDataSourceId: 'DS123',
      });
      existing.resourceCountIs('AWS::Bedrock::KnowledgeBase', 0);
      existing.resourceCountIs('AWS::S3Vectors::VectorBucket', 0);
      existing.hasResourceProperties('AWS::SSM::Parameter', {
        Name: '/accelerator-knowledge-base-data-source', Value: 'DS123',
      });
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

  describe('kmsEncryptionKey', () => {
    const keyArn = `arn:aws:kms:${REGION}:111122223333:key/1234abcd-12ab-34cd-56ef-1234567890ab`;

    it('creates no key by default, and the stores use the keys AWS manages', () => {
      template.resourceCountIs('AWS::KMS::Key', 0);
      template.hasResourceProperties('AWS::S3::Bucket', {
        BucketEncryption: { ServerSideEncryptionConfiguration: [
          { ServerSideEncryptionByDefault: { SSEAlgorithm: 'AES256' } }] },
      });
      template.hasResourceProperties('AWS::SQS::Queue', { SqsManagedSseEnabled: true });
      template.hasResourceProperties('AWS::DynamoDB::Table', { SSESpecification: { SSEEnabled: true } });
    });

    describe('create', () => {
      let created: Template;
      beforeAll(() => {
        created = buildStack({ ...mockConfig, kmsEncryptionKey: 'create' });
      });

      it('creates one key, rotated yearly, kept with its alias when the stack is deleted, and tagged', () => {
        created.resourceCountIs('AWS::KMS::Key', 1);
        created.hasResource('AWS::KMS::Key', {
          Properties: Match.objectLike({
            EnableKeyRotation: true,
            Tags: Match.arrayWith([{ Key: 'accelerator:created-by', Value: mockConfig.appName ?? 'genai-accelerator' }]),
          }),
          DeletionPolicy: 'Retain',
          UpdateReplacePolicy: 'Retain',
        });
        created.hasResource('AWS::KMS::Alias', {
          Properties: { AliasName: `alias/${mockConfig.appName ?? 'genai-accelerator'}-data`, TargetKeyId: Match.anyValue() },
          DeletionPolicy: 'Retain',
        });
      });

      it('encrypts every bucket, table and queue with it', () => {
        const keyArnRef = { 'Fn::GetAtt': [Match.stringLikeRegexp('^DataKey'), 'Arn'] };
        for (const bucket of Object.values(created.findResources('AWS::S3::Bucket'))) {
          expect(bucket.Properties.BucketEncryption.ServerSideEncryptionConfiguration[0]).toEqual({
            BucketKeyEnabled: true,
            ServerSideEncryptionByDefault: { SSEAlgorithm: 'aws:kms', KMSMasterKeyID: expect.anything() },
          });
        }
        const tables = Object.values(created.findResources('AWS::DynamoDB::Table'));
        expect(tables.length).toBeGreaterThan(0);
        for (const table of tables) {
          expect(table.Properties.SSESpecification).toEqual({
            SSEEnabled: true, SSEType: 'KMS', KMSMasterKeyId: expect.anything() });
        }
        created.allResourcesProperties('AWS::SQS::Queue', { KmsMasterKeyId: keyArnRef });
      });

      it('lets S3 send events to the encrypted queues', () => {
        created.hasResourceProperties('AWS::KMS::Key', {
          KeyPolicy: { Statement: Match.arrayWith([Match.objectLike({
            Principal: { Service: 's3.amazonaws.com' },
            Action: ['kms:GenerateDataKey*', 'kms:Decrypt'],
          })]) },
        });
      });
    });

    it('uses an existing key by its ARN without creating one', () => {
      const existing = buildStack({ ...mockConfig, kmsEncryptionKey: keyArn });
      existing.resourceCountIs('AWS::KMS::Key', 0);
      existing.resourceCountIs('AWS::KMS::Alias', 0);
      existing.allResourcesProperties('AWS::SQS::Queue', { KmsMasterKeyId: keyArn });
      for (const table of Object.values(existing.findResources('AWS::DynamoDB::Table'))) {
        expect(table.Properties.SSESpecification.KMSMasterKeyId).toBe(keyArn);
      }
    });
  });

  describe('kmsEncryptionKey for the vector stores and AgentCore Memory', () => {
    const sameAccountKey = `arn:aws:kms:${REGION}:${ACCOUNT}:key/1234abcd-12ab-34cd-56ef-1234567890ab`;
    const otherAccountKey = `arn:aws:kms:${REGION}:111122223333:key/1234abcd-12ab-34cd-56ef-1234567890ab`;
    const build = (overrides: Partial<typeof mockConfig>) => {
      const stack = new AcceleratorFoundationStack(createTestApp(), 'TestFoundation', {
        config: { ...mockConfig, ...overrides },
        tags: { Environment: 'test' },
        env: { account: ACCOUNT, region: REGION },
      });
      return { template: Template.fromStack(stack), annotations: Annotations.fromStack(stack) };
    };

    it('leaves them on the keys AWS manages by default', () => {
      const vectors = template.findResources('AWS::S3Vectors::VectorBucket');
      for (const bucket of Object.values(vectors)) expect(bucket.Properties.EncryptionConfiguration).toBeUndefined();
      for (const memory of Object.values(template.findResources('AWS::BedrockAgentCore::Memory'))) {
        expect(memory.Properties.EncryptionKeyArn).toBeUndefined();
      }
    });

    describe('create, with a Knowledge Base', () => {
      let created: Template;
      beforeAll(() => {
        created = build({ kmsEncryptionKey: 'create', enableBedrockKnowledgeBase: true }).template;
      });
      const keyArn = { 'Fn::GetAtt': [Match.stringLikeRegexp('^DataKey'), 'Arn'] };

      it('encrypts the vector bucket, and lets S3 Vectors index it with the key', () => {
        created.hasResourceProperties('AWS::S3Vectors::VectorBucket', {
          EncryptionConfiguration: { SseType: 'aws:kms', KmsKeyArn: keyArn },
        });
        created.hasResourceProperties('AWS::KMS::Key', {
          KeyPolicy: { Statement: Match.arrayWith([Match.objectLike({
            Principal: { Service: 'indexing.s3vectors.amazonaws.com' },
            Action: 'kms:Decrypt',
            Condition: Match.objectLike({ StringEquals: { 'aws:SourceAccount': ACCOUNT } }),
          })]) },
        });
      });

      it('encrypts AgentCore Memory', () => {
        created.hasResourceProperties('AWS::BedrockAgentCore::Memory', { EncryptionKeyArn: keyArn });
      });

      it("encrypts the Knowledge Base's ingestion data, and lets its role use the key", () => {
        created.hasResourceProperties('AWS::Bedrock::DataSource', {
          ServerSideEncryptionConfiguration: { KmsKeyArn: keyArn },
        });
        const kbPolicies = Object.values(created.findResources('AWS::IAM::Policy'))
          .filter(p => JSON.stringify(p.Properties.Roles).includes('KnowledgeBaseRole'));
        const statements = JSON.stringify(kbPolicies.map(p => p.Properties.PolicyDocument.Statement));
        expect(statements).toContain(`"kms:ViaService":"s3vectors.${REGION}.amazonaws.com"`);
        expect(statements).toContain('kms:GenerateDataKey');
      });
    });

    it("encrypts the OpenSearch collection with the key", () => {
      const policies = build({ kmsEncryptionKey: sameAccountKey, vectorStoreBackend: 'opensearch' }).template
        .findResources('AWS::OpenSearchServerless::SecurityPolicy', { Properties: { Type: 'encryption' } });
      const policy = JSON.parse(Object.values(policies)[0].Properties.Policy);
      expect(policy).toMatchObject({ AWSOwnedKey: false, KmsARN: sameAccountKey });
    });

    it("encrypts Memory with an existing key in the deployment's account", () => {
      build({ kmsEncryptionKey: sameAccountKey }).template
        .hasResourceProperties('AWS::BedrockAgentCore::Memory', { EncryptionKeyArn: sameAccountKey });
    });

    it('keeps Memory on the AWS-managed key, with a warning, for a key in another account', () => {
      const { template: other, annotations } = build({ kmsEncryptionKey: otherAccountKey });
      for (const memory of Object.values(other.findResources('AWS::BedrockAgentCore::Memory'))) {
        expect(memory.Properties.EncryptionKeyArn).toBeUndefined();
      }
      other.hasResourceProperties('AWS::S3Vectors::VectorBucket', {
        EncryptionConfiguration: { SseType: 'aws:kms', KmsKeyArn: otherAccountKey },
      });
      annotations.hasWarning('*', Match.stringLikeRegexp('AgentCore Memory only accepts a key in its own account'));
      annotations.hasWarning('*', Match.stringLikeRegexp('must let S3 Vectors index'));
    });
  });
});
