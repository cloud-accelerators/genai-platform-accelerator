import * as fs from 'fs';
import * as path from 'path';
import * as cdk from 'aws-cdk-lib';
import * as cxapi from 'aws-cdk-lib/cx-api';
import * as ec2 from 'aws-cdk-lib/aws-ec2';
import * as s3 from 'aws-cdk-lib/aws-s3';
import * as dynamodb from 'aws-cdk-lib/aws-dynamodb';
import * as lambda from 'aws-cdk-lib/aws-lambda';
import * as sqs from 'aws-cdk-lib/aws-sqs';
import * as kms from 'aws-cdk-lib/aws-kms';
import * as cognito from 'aws-cdk-lib/aws-cognito';
import { Template, Match } from 'aws-cdk-lib/assertions';
import { AcceleratorOrchestrationStack } from '../lib/stacks/orchestration';
import { FoundationOutputs } from '../lib/stacks/foundation';
import { SecurityOutputs } from '../lib/stacks/security';
import { KnowledgeOutputs } from '../lib/stacks/knowledge';
import { AcceleratorConfig, McpServerConfig } from '../lib/config';
import { mockConfig } from './fixtures/mock-config';
import { ACCOUNT, REGION, TEST_ENV, TEST_TAGS, createTestApp } from './fixtures/stack-builder';

// Build the orchestration stack using:
//   - foundationHelper: imported (fromXxx) resources — all ARNs resolve to literal
//     strings at synthesis time, so NO CFN token cross-references are created from
//     orchStack → foundationHelper.  The S3 → SQS ingestion notification lives
//     in Foundation, so nothing points from foundationHelper back to orchStack.
//   - so: a plain-object mock; the user pool is imported into foundationHelper so the
//     Cognito authorizer gets a literal ARN. The REST API and its routes are real
//     (the stack creates them itself via AcceleratorApi).
//   - knowledgeHelper: real CDK constructs (Lambda + SQS) used in SFN definition.
//     The grants add IAM policies inside orchStack; no reverse dependency.
function buildStack(configOverrides: Partial<AcceleratorConfig> = {},
                    stageAssets = false): AcceleratorOrchestrationStack {
  const app = createTestApp({ stageAssets });

  // Foundation helper — all resources imported from explicit names/attributes.
  // With env: TEST_ENV the account/region are known values, so formatArn()
  // produces literal strings rather than token references.
  const foundationHelper = new cdk.Stack(app, 'FoundationHelper', { env: TEST_ENV });
  // Holds only imported resources, so its template is empty by design
  cdk.Validations.of(foundationHelper).acknowledge({ id: 'CloudFormation-Validate::F0001', reason: 'test helper stack of imports' });

  const fo: FoundationOutputs = {
    vpc: ec2.Vpc.fromVpcAttributes(foundationHelper, 'VPC', {
      vpcId:             mockConfig.vpcId!,
      availabilityZones: mockConfig.availabilityZones!,
      privateSubnetIds:  mockConfig.privateSubnetIds!,
    }),
    lambdaSg: ec2.SecurityGroup.fromSecurityGroupId(
      foundationHelper, 'LambdaSg', 'sg-0123456789abcdef0',
    ) as unknown as ec2.SecurityGroup,
    knowledgeBucket: s3.Bucket.fromBucketName(
      foundationHelper, 'KB', 'accelerator-knowledge-test',
    ) as unknown as s3.Bucket,
    feedbackBucket: s3.Bucket.fromBucketName(
      foundationHelper, 'FB', 'accelerator-feedback-test',
    ) as unknown as s3.Bucket,
    cacheTable: dynamodb.Table.fromTableName(
      foundationHelper, 'CacheTable', 'accelerator-semantic-cache',
    ) as unknown as dynamodb.Table,
    metricsTable: dynamodb.Table.fromTableName(
      foundationHelper, 'MetricsTable', 'accelerator-metrics',
    ) as unknown as dynamodb.Table,
    hitlTable: dynamodb.Table.fromTableName(
      foundationHelper, 'HitlTable', 'accelerator-hitl-queue',
    ) as unknown as dynamodb.Table,
    useCaseRegistryTable: dynamodb.Table.fromTableAttributes(foundationHelper, 'RegistryTable', {
      tableName: 'accelerator-use-case-registry',
      tableStreamArn: `arn:aws:dynamodb:${REGION}:${ACCOUNT}:table/accelerator-use-case-registry/stream/2026-12-29T00:00:00.000`,
    }) as unknown as dynamodb.Table,
    useCaseHistoryTable: dynamodb.Table.fromTableName(
      foundationHelper, 'HistoryTable', 'accelerator-use-case-history',
    ) as unknown as dynamodb.Table,
    conversationTable: dynamodb.Table.fromTableName(
      foundationHelper, 'ConvTable', 'accelerator-conversations',
    ) as unknown as dynamodb.Table,
    costBudgetTable: dynamodb.Table.fromTableName(
      foundationHelper, 'CostTable', 'accelerator-cost-budgets',
    ) as unknown as dynamodb.Table,
    ingestionTable: dynamodb.Table.fromTableName(
      foundationHelper, 'IngestionTable', 'accelerator-ingestion',
    ) as unknown as dynamodb.Table,
    ingestionQueue: sqs.Queue.fromQueueArn(
      foundationHelper, 'IngestionQueue',
      `arn:aws:sqs:${REGION}:${ACCOUNT}:accelerator-ingestion-queue`,
    ) as unknown as sqs.Queue,
    feedbackQueue: sqs.Queue.fromQueueArn(
      foundationHelper, 'FeedbackQueue',
      `arn:aws:sqs:${REGION}:${ACCOUNT}:accelerator-feedback-queue`,
    ) as unknown as sqs.Queue,
    wsConnectionsTable: dynamodb.Table.fromTableName(
      foundationHelper, 'WsTable', 'accelerator-ws-connections',
    ) as unknown as dynamodb.Table,
    openSearchCollectionArn:      `arn:aws:aoss:${REGION}:${ACCOUNT}:collection/mock`,
    openSearchCollectionEndpoint: 'https://mock.aoss.amazonaws.com',
    executeApiVpcEndpointId:      'vpce-mock',
    agentcoreMemoryId:            'mock-memory-id',
    agentcoreMemoryArn:           `arn:aws:bedrock-agentcore:${REGION}:${ACCOUNT}:memory/mock`,
    s3VectorBucketName:           `accelerator-vectors-${ACCOUNT}-${REGION}`,
    s3VectorBucketArn:            `arn:aws:s3vectors:${REGION}:${ACCOUNT}:bucket/accelerator-vectors-${ACCOUNT}-${REGION}`,
    // Foundation passes the KB through: an existing one from config, or one it created
    bedrockKnowledgeBaseId:           configOverrides.bedrockKnowledgeBaseId,
    // Foundation writes its data source's ID to this parameter
    bedrockKnowledgeBaseDataSourceParameter: configOverrides.bedrockKnowledgeBaseDataSourceId
      ? '/accelerator-knowledge-base-data-source' : undefined,
  };

  const so: SecurityOutputs = {
    bedrockGuardrailId:      'mock-guardrail-id',
    judgeGuardrail:          { id: 'mock-judge-guardrail-id', arn: 'mock-judge-guardrail-arn' },
    contentGuardrail:        { id: 'mock-content-guardrail-id', arn: 'mock-content-guardrail-arn' },
    userPool: cognito.UserPool.fromUserPoolId(
      foundationHelper, 'UserPool', 'eu-west-1_mockpool',
    ),
    wafAclArn:               'arn:aws:wafv2:eu-west-1:123456789012:regional/webacl/accelerator-waf/0123abcd-4567-89ab-cdef-0123456789ab',
    cognitoDomain:           undefined,
    agentWorkloadIdentityArn: `arn:aws:iam::${ACCOUNT}:role/mock-workload-identity`,
    callerAssertionKey: kms.Key.fromKeyArn(
      foundationHelper, 'CallerAssertionKey', `arn:aws:kms:${REGION}:${ACCOUNT}:key/0123abcd-mock-caller-assertion`,
    ),
  };

  // Knowledge helper — real CDK Lambda + Queue used in SFN definition.
  const knowledgeHelperStack = new cdk.Stack(app, 'KnowledgeHelper', { env: TEST_ENV });
  const mockQualityFn = new lambda.Function(knowledgeHelperStack, 'QualityFn', {
    runtime: lambda.Runtime.PYTHON_3_12,
    handler: 'index.handler',
    code:    lambda.Code.fromInline('def handler(e, c): pass'),
  });
  const ko: KnowledgeOutputs = {
    qualityExceptionFn: mockQualityFn,
    inboundRagFn:       {} as any,
    llmJudgeFn:         {} as any,
    feedbackLoopFn:     {} as any,
  };

  // serviceNetwork "public": Foundation creates no VPC or security group
  if (configOverrides.serviceNetwork === 'public') {
    fo.vpc = undefined;
    fo.lambdaSg = undefined;
  }

  const orchStack = new AcceleratorOrchestrationStack(app, 'TestOrchestration', {
    config: { ...mockConfig, ...configOverrides },
    tags:   TEST_TAGS,
    env:    TEST_ENV,
    foundationOutputs:  fo,
    securityOutputs:    so,
    knowledgeOutputs:   ko,
  });

  return orchStack;
}

function build(configOverrides: Partial<AcceleratorConfig> = {}): Template {
  return Template.fromStack(buildStack(configOverrides));
}

describe('AcceleratorOrchestrationStack', () => {
  let template: Template;

  beforeAll(() => { template = build(); });

  it("gives every Lambda a log group of the stack's, except CDK's log retention Lambda", () => {
    // That one sets 1 day on the log group Lambda makes for it, the first time
    // it runs (see logRetentionDays in docs/configuration.md)
    const missing = Object.entries(template.findResources('AWS::Lambda::Function'))
      .filter(([id, fn]) => !fn.Properties.LoggingConfig?.LogGroup && !id.startsWith('LogRetentionaae0aa3c'))
      .map(([id]) => id);
    expect(missing).toEqual([]);
  });

  describe('HITL notifications', () => {
    test('hitlNotificationEmail is subscribed to the expert topic only', () => {
      const subs = Object.values(template.findResources('AWS::SNS::Subscription'));
      expect(subs).toHaveLength(1);
      expect(subs[0].Properties).toMatchObject({ Protocol: 'email', Endpoint: mockConfig.hitlNotificationEmail });
      expect(JSON.stringify(subs[0].Properties.TopicArn)).toContain('ExpertNotificationTopic');
    });

    test('the notifier knows the review window, for the expert email', () => {
      template.hasResourceProperties('AWS::Lambda::Function', {
        FunctionName: 'accelerator-hitl-notifier',
        Environment: { Variables: Match.objectLike({
          HITL_TIMEOUT_HOURS: String(mockConfig.hitlTimeoutHours ?? 24),
        }) },
      });
    });
  });

  describe('X-Ray tracing', () => {
    test('every Lambda has active tracing', () => {
      // CDK's own custom resource handler has no function name and no tracing setting
      const fns = Object.values(template.findResources('AWS::Lambda::Function'))
        .filter((fn: any) => fn.Properties.FunctionName);
      expect(fns.length).toBeGreaterThan(0);
      for (const fn of fns) {
        expect(fn.Properties.TracingConfig).toEqual({ Mode: 'Active' });
      }
    });

    test('the REST API stage has tracing on', () => {
      template.hasResourceProperties('AWS::ApiGateway::Stage', { TracingEnabled: true });
    });
  });

  describe('Bedrock guardrail and memory permissions', () => {
    // Statements of the policy attached to the role of the named function
    const statementsFor = (functionName: string) => {
      const fns = template.findResources('AWS::Lambda::Function', { Properties: { FunctionName: functionName } });
      const roleId = (Object.values(fns)[0].Properties.Role as { 'Fn::GetAtt': string[] })['Fn::GetAtt'][0];
      const policies = template.findResources('AWS::IAM::Policy');
      return Object.values(policies)
        .filter(p => JSON.stringify(p.Properties.Roles).includes(roleId))
        .flatMap(p => p.Properties.PolicyDocument.Statement as { Action: string | string[] }[]);
    };
    const actions = (functionName: string) => statementsFor(functionName).flatMap(s => ([] as string[]).concat(s.Action));

    test('the review API can check text for personal details, whatever the settings', () => {
      expect(actions('accelerator-hitl-review-api').filter(a => a.startsWith('comprehend:')))
        .toEqual(['comprehend:DetectPiiEntities']);
    });

    test("the documents API can delete corrections' saved copies, and not read or write them", () => {
      const corrections = statementsFor('accelerator-documents')
        .filter(s => JSON.stringify(s).includes('/corrections/*'));
      expect(corrections.flatMap(s => ([] as string[]).concat(s.Action))).toEqual(['s3:DeleteObject*']);
    });

    // Any of the account's guardrails, since a use case can name its own
    const guardrailResources = (statements: { Action: string | string[]; Resource?: unknown }[]) =>
      JSON.stringify(statements.filter(st => ([] as string[]).concat(st.Action).includes('bedrock:ApplyGuardrail'))
        .map(st => st.Resource));

    test.each(['accelerator-runtime-simple-rag', 'accelerator-runtime-strands'])(
      "%s can apply the deployment's guardrail or a use case's own", (fn) => {
        expect(guardrailResources(statementsFor(fn as string) as never)).toContain(':guardrail/*');
      });

    test("the AgentCore container can apply the deployment's guardrail or a use case's own", () => {
      const roles = template.findResources('AWS::IAM::Role', { Properties: { RoleName: 'accelerator-agentcore-execution' } });
      const roleId = Object.keys(roles)[0];
      const statements = Object.values(template.findResources('AWS::IAM::Policy'))
        .filter(p => JSON.stringify(p.Properties.Roles).includes(roleId))
        .flatMap(p => p.Properties.PolicyDocument.Statement);
      expect(guardrailResources(statements)).toContain(':guardrail/*');
    });

    test('agent-dispatcher applies the guardrail for managed agents, so the harness role cannot', () => {
      expect(guardrailResources(statementsFor('accelerator-agent-dispatcher') as never)).toContain(':guardrail/*');
      const harness = Object.values(template.findResources('AWS::IAM::Policy'))
        .filter(p => JSON.stringify(p.Properties.Roles).includes('ManagedAgentHarnessRole'));
      expect(harness.length).toBeGreaterThan(0);
      expect(JSON.stringify(harness)).not.toContain('bedrock:ApplyGuardrail');
    });

    test('the review API can write corrections to the feedback bucket', () => {
      expect(actions('accelerator-hitl-review-api')).toEqual(expect.arrayContaining(['s3:PutObject']));
    });

    test("the review API can show a decision in the asker's conversation", () => {
      expect(actions('accelerator-hitl-review-api')).toEqual(
        expect.arrayContaining(['dynamodb:Query', 'dynamodb:UpdateItem']));
      expect(JSON.stringify(Object.values(template.findResources('AWS::IAM::Policy'))
        .filter(p => JSON.stringify(p.Properties.Roles).includes('HitlReviewApi'))))
        .toContain('table/accelerator-conversations');
    });

    test('ingestion can call Textract for scanned PDFs, and pre-validation, which never does, cannot', () => {
      expect(actions('accelerator-ingestion')).toEqual(expect.arrayContaining(
        ['textract:StartDocumentTextDetection', 'textract:GetDocumentTextDetection']));
      expect(actions('accelerator-ingestion')).not.toContain('textract:DetectDocumentText');
      expect(actions('accelerator-pre-validation').filter(a => a.startsWith('textract:'))).toEqual([]);
    });

    test('pre-validation can make only the Comprehend calls it uses, and no image moderation until images can be sent', () => {
      const calls = actions('accelerator-pre-validation').filter(a => /^(comprehend|rekognition):/.test(a));
      expect(calls.sort()).toEqual(['comprehend:DetectDominantLanguage', 'comprehend:DetectPiiEntities']);
    });

    test('the router can read and write AgentCore Memory', () => {
      expect(actions('accelerator-runtime-router')).toEqual(
        expect.arrayContaining(['bedrock-agentcore:RetrieveMemoryRecords', 'bedrock-agentcore:CreateEvent']));
    });

    test('the documents Lambda reaches only the documents and evaluation folders, and can remove reviewed answers', () => {
      const statements = statementsFor('accelerator-documents');
      const s3Resources = JSON.stringify(statements.filter(s => JSON.stringify(s.Action).includes('s3:')));
      expect(s3Resources).toContain('/documents/*');
      expect(s3Resources).toContain('/eval/*');
      // It starts an evaluation by name, only that Lambda
      const invoke = statements.find(s => (s as any).Sid === 'StartEvaluation') as any;
      expect(JSON.stringify(invoke.Resource)).toContain('function:accelerator-model-eval');
      template.hasResourceProperties('AWS::Lambda::Function', {
        FunctionName: 'accelerator-documents',
        Environment: { Variables: Match.objectLike({ EVALUATION_FN: 'accelerator-model-eval' }) },
      });
      expect(actions('accelerator-documents')).toEqual(expect.arrayContaining([
        's3:ListBucket', 's3:DeleteObject*', 's3:PutObject', 'dynamodb:BatchGetItem', 'dynamodb:UpdateItem',
        's3vectors:DeleteVectors',
      ]));
      const listing = statements.find(s => ([] as string[]).concat(s.Action).includes('s3:ListBucket')) as any;
      expect(listing.Condition).toEqual({ StringLike: { 's3:prefix': ['documents/*'] } });
    });

    test('the use case deletion Lambda can delete what a use case kept, in the background', () => {
      expect(actions('accelerator-use-case-deletion')).toEqual(expect.arrayContaining([
        's3:ListBucket', 's3:DeleteObject*', 's3vectors:DeleteIndex', 's3vectors:DeleteVectors',
        'dynamodb:DeleteItem', 'dynamodb:BatchWriteItem', 'lambda:InvokeFunction',
        'bedrock-agentcore:DeleteEvent', 'bedrock-agentcore:BatchDeleteMemoryRecords',
      ]));
      // It invokes only itself
      const invoke = statementsFor('accelerator-use-case-deletion')
        .find(s => ([] as string[]).concat(s.Action).includes('lambda:InvokeFunction')) as any;
      expect(JSON.stringify(invoke.Resource)).toContain('function:accelerator-use-case-deletion');
      // A run can wait for ingestion to remove the documents
      template.hasResourceProperties('AWS::Lambda::Function', {
        FunctionName: 'accelerator-use-case-deletion', Timeout: 900,
      });
    });

    test('the use case deletion Lambda can list and delete its golden dataset and evaluation files', () => {
      const statements = statementsFor('accelerator-use-case-deletion');
      const deletes = JSON.stringify(statements.filter(s => JSON.stringify(s.Action).includes('s3:DeleteObject')));
      for (const folder of ['/documents/*', '/eval/*', '/bedrock-eval-input/*', '/bedrock-eval-results/*']) {
        expect(deletes).toContain(folder);
      }
      const listing = statements.find(s => ([] as string[]).concat(s.Action).includes('s3:ListBucket')) as any;
      expect(listing.Condition).toEqual({ StringLike: { 's3:prefix': [
        'documents/*', 'eval/*', 'bedrock-eval-input/*', 'bedrock-eval-results/*'] } });
    });

    test('the use case history Lambda records the registry stream, and can add to the history but not change it', () => {
      const [fnId] = Object.keys(template.findResources('AWS::Lambda::Function', {
        Properties: { FunctionName: 'accelerator-use-case-history' } }));
      const [dlqId] = Object.keys(template.findResources('AWS::SQS::Queue', {
        Properties: { QueueName: 'accelerator-use-case-history-dlq' } }));
      template.hasResourceProperties('AWS::Lambda::EventSourceMapping', {
        FunctionName: { Ref: fnId },
        EventSourceArn: Match.stringLikeRegexp('table/accelerator-use-case-registry/stream/'),
        StartingPosition: 'TRIM_HORIZON',
        FunctionResponseTypes: ['ReportBatchItemFailures'],
        BisectBatchOnFunctionError: true,
        MaximumRetryAttempts: 10,
        DestinationConfig: { OnFailure: { Destination: { 'Fn::GetAtt': [dlqId, 'Arn'] } } },
      });
      const history = statementsFor('accelerator-use-case-history')
        .filter(s => JSON.stringify(s).includes('table/accelerator-use-case-history'))
        .flatMap(s => ([] as string[]).concat(s.Action));
      expect(history.sort()).toEqual(['dynamodb:PutItem', 'dynamodb:Query']);
      expect(actions('accelerator-use-case-history')).not.toContain('dynamodb:DeleteItem');
    });

    test('only the use case deletion and knowledge index Lambdas can delete a whole index', () => {
      // Deleting a use case, and moving one to another index, delete an index no other use case uses
      const withDeleteIndex = Object.values(template.findResources('AWS::IAM::Policy'))
        .filter(p => JSON.stringify(p.Properties.PolicyDocument).includes('s3vectors:DeleteIndex'))
        .map(p => JSON.stringify(p.Properties.Roles));
      expect(withDeleteIndex).toHaveLength(2);
      expect(withDeleteIndex.join()).toContain('UseCaseDeletion');
      expect(withDeleteIndex.join()).toContain('KnowledgeIndex');
    });

    test('the knowledge index Lambda checks for orphaned indexes daily, and the registry can start a move', () => {
      template.hasResourceProperties('AWS::Events::Rule', {
        Name: 'accelerator-orphaned-index-check',
        ScheduleExpression: 'cron(30 7 * * ? *)',
        Targets: [Match.objectLike({ Input: '{"checkOrphans":true}' })],
      });
      const registry = Object.values(template.findResources('AWS::Lambda::Function', {
        Properties: { FunctionName: 'accelerator-use-case-registry' } }))[0];
      expect(registry.Properties.Environment.Variables.KNOWLEDGE_INDEX_FN).toBeDefined();
    });

    test('the sessions Lambda can erase a session\'s AgentCore Memory, and the router cannot', () => {
      expect(actions('accelerator-sessions')).toEqual(expect.arrayContaining([
        'bedrock-agentcore:ListEvents', 'bedrock-agentcore:DeleteEvent',
        'bedrock-agentcore:ListMemoryRecords', 'bedrock-agentcore:BatchDeleteMemoryRecords',
      ]));
      expect(actions('accelerator-runtime-router')).not.toContain('bedrock-agentcore:DeleteEvent');
    });
  });

  describe('Shared utils layer', () => {
    test('is built in this stack, not imported from another', () => {
      template.resourceCountIs('AWS::Lambda::LayerVersion', 1);
      for (const fn of Object.values(template.findResources('AWS::Lambda::Function'))) {
        for (const layer of fn.Properties.Layers ?? []) {
          expect(JSON.stringify(layer)).not.toContain('Fn::ImportValue');
        }
      }
    });
  });

  describe('AgentCore tracing', () => {
    test('is off by default, so no X-Ray trace delivery is created', () => {
      template.resourceCountIs('AWS::BedrockAgentCore::Runtime', 1);
      expect(Object.keys(template.findResources('AWS::Logs::Delivery'))
        .filter(k => k.includes('TracesDelivery'))).toHaveLength(0);
    });

    test('agentcoreTracingEnabled creates the trace delivery', () => {
      const traced = build({ agentcoreTracingEnabled: true });
      expect(Object.keys(traced.findResources('AWS::Logs::Delivery'))
        .filter(k => k.includes('TracesDelivery'))).toHaveLength(1);
    });
  });

  describe('API Gateway', () => {
    // CORS preflight (OPTIONS) methods are unauthenticated by design.
    const routes = () => Object.values(template.findResources('AWS::ApiGateway::Method'))
      .filter(m => m.Properties.HttpMethod !== 'OPTIONS');

    it('owns the REST API (moved from Security to avoid a stack cycle)', () => {
      template.resourceCountIs('AWS::ApiGateway::RestApi', 1);
      template.hasResourceProperties('AWS::ApiGateway::Authorizer', { Type: 'COGNITO_USER_POOLS' });
    });

    it('registers all 26 routes', () => {
      expect(routes()).toHaveLength(26);
    });

    it('manages documents and reviewed answers through the documents Lambda, under a use case', () => {
      const paths = Object.fromEntries(Object.entries(template.findResources('AWS::ApiGateway::Resource'))
        .map(([id, r]) => [id, r.Properties.PathPart]));
      const documentMethods = routes()
        .filter(m => JSON.stringify(m.Properties.Integration).includes('DocumentsFn'))
        .map(m => `${m.Properties.HttpMethod} ${paths[m.Properties.ResourceId.Ref]}`)
        .sort();
      expect(documentMethods).toEqual([
        'DELETE documents', 'DELETE golden-dataset', 'DELETE {reviewId}', 'GET corrections', 'GET documents',
        'GET golden-dataset', 'POST documents', 'POST golden-dataset', 'POST run', 'PUT golden-dataset',
      ]);
    });

    it('deletes a use case for good through the use case deletion Lambda, under the use case', () => {
      const paths = Object.fromEntries(Object.entries(template.findResources('AWS::ApiGateway::Resource'))
        .map(([id, r]) => [id, r.Properties.PathPart]));
      const deletionMethods = routes()
        .filter(m => JSON.stringify(m.Properties.Integration).includes('UseCaseDeletionFn'))
        .map(m => `${m.Properties.HttpMethod} ${paths[m.Properties.ResourceId.Ref]}`)
        .sort();
      expect(deletionMethods).toEqual(['GET deletion', 'POST deletion']);
    });

    it("lists a use case's changes through the use case history Lambda", () => {
      const paths = Object.fromEntries(Object.entries(template.findResources('AWS::ApiGateway::Resource'))
        .map(([id, r]) => [id, r.Properties.PathPart]));
      const historyMethods = routes()
        .filter(m => JSON.stringify(m.Properties.Integration).includes('UseCaseHistoryFn'))
        .map(m => `${m.Properties.HttpMethod} ${paths[m.Properties.ResourceId.Ref]}`);
      expect(historyMethods).toEqual(['GET changes']);
    });

    it('lists, reads and erases sessions through the sessions Lambda', () => {
      const sessionMethods = routes()
        .filter(m => JSON.stringify(m.Properties.Integration).includes('SessionsFn'))
        .map(m => m.Properties.HttpMethod)
        .sort();
      expect(sessionMethods).toEqual(['DELETE', 'GET', 'GET']);
    });

    it('every route uses the Cognito authorizer', () => {
      const unauthenticated = routes().filter(m =>
        m.Properties.AuthorizationType !== 'COGNITO_USER_POOLS' || !m.Properties.AuthorizerId);
      expect(unauthenticated).toEqual([]);
    });
  });

  describe('DynamoDB', () => {
    it('creates accelerator-async-results table with TTL enabled', () => {
      template.hasResourceProperties('AWS::DynamoDB::Table', {
        TableName: 'accelerator-async-results',
        TimeToLiveSpecification: { AttributeName: 'ttl', Enabled: true },
        BillingMode: 'PAY_PER_REQUEST',
      });
    });
  });

  describe('Ingestion consumer', () => {
    it('attaches the ingestion Lambda to the Foundation queue with batch size 1', () => {
      template.hasResourceProperties('AWS::Lambda::EventSourceMapping', {
        EventSourceArn: `arn:aws:sqs:${REGION}:${ACCOUNT}:accelerator-ingestion-queue`,
        BatchSize: 1,
      });
    });

    it('can read the use case registry and write to the S3 Vectors bucket', () => {
      const policies = Object.values(template.findResources('AWS::IAM::Policy'))
        .filter(p => JSON.stringify(p.Properties.Roles).includes('IngestionFn'));
      const statements = JSON.stringify(policies.map(p => p.Properties.PolicyDocument.Statement));
      expect(statements).toContain('dynamodb:GetItem');
      expect(statements).toContain('accelerator-use-case-registry');
      expect(statements).toContain('s3vectors:PutVectors');
      expect(statements).toContain('s3vectors:CreateIndex');
    });

    it('does not own the ingestion queues (they live in Foundation)', () => {
      template.resourcePropertiesCountIs('AWS::SQS::Queue', {
        QueueName: Match.stringLikeRegexp('accelerator-ingestion'),
      }, 0);
    });
  });

  describe('Lambda function names', () => {
    it('creates accelerator-runtime-router', () => {
      template.hasResourceProperties('AWS::Lambda::Function', {
        FunctionName: 'accelerator-runtime-router',
      });
    });

    it('creates accelerator-pipeline-executor', () => {
      template.hasResourceProperties('AWS::Lambda::Function', {
        FunctionName: 'accelerator-pipeline-executor',
      });
    });

    it('creates accelerator-circuit-breaker', () => {
      template.hasResourceProperties('AWS::Lambda::Function', {
        FunctionName: 'accelerator-circuit-breaker',
      });
    });

    it('creates accelerator-semantic-cache', () => {
      template.hasResourceProperties('AWS::Lambda::Function', {
        FunctionName: 'accelerator-semantic-cache',
      });
    });

    it('creates accelerator-ingestion', () => {
      template.hasResourceProperties('AWS::Lambda::Function', {
        FunctionName: 'accelerator-ingestion',
      });
    });
  });

  describe('Runtime router environment variables', () => {
    // These env vars reference same-stack Lambdas via CFN Ref tokens at
    // synthesis time; the test verifies the key is present, not the resolved name.
    it('runtime-router has CIRCUIT_BREAKER_FN env var', () => {
      template.hasResourceProperties('AWS::Lambda::Function', {
        FunctionName: 'accelerator-runtime-router',
        Environment: {
          Variables: Match.objectLike({
            CIRCUIT_BREAKER_FN: Match.anyValue(),
          }),
        },
      });
    });

    // invoke_agent_runtime needs the Runtime's ARN, not its ID
    it.each(['accelerator-runtime-router', 'accelerator-agent-dispatcher'])(
      '%s gets the AgentCore Runtime ARN', (functionName) => {
        template.hasResourceProperties('AWS::Lambda::Function', {
          FunctionName: functionName,
          Environment: {
            Variables: Match.objectLike({
              RUNTIME_STRANDS_RUNTIME_ARN: { 'Fn::GetAtt': [Match.anyValue(), 'AgentRuntimeArn'] },
            }),
          },
        });
      });

    it('async postprocessor can save conversation turns and memory events', () => {
      const policies = Object.values(template.findResources('AWS::IAM::Policy'))
        .filter(p => JSON.stringify(p.Properties.Roles).includes('AsyncPostprocessorFn'));
      const statements = JSON.stringify(policies.map(p => p.Properties.PolicyDocument.Statement));
      expect(statements).toContain('dynamodb:Query');
      expect(statements).toContain('accelerator-conversations');
      expect(statements).toContain('bedrock-agentcore:CreateEvent');
      template.hasResourceProperties('AWS::Lambda::Function', {
        FunctionName: 'accelerator-async-postprocessor',
        Environment: { Variables: Match.objectLike({ AGENTCORE_MEMORY_ID: Match.anyValue() }) },
      });
    });

    // The cost-budgets table holds the daily token counters and the model-failure
    // counters: the router and each pipeline step read a model's to check its
    // circuit, and the Strands container counts its own model's failures
    const costBudgetActions = (role: string): string => JSON.stringify(
      Object.values(template.findResources('AWS::IAM::Policy'))
        .filter(p => JSON.stringify(p.Properties.Roles).includes(role))
        .flatMap(p => p.Properties.PolicyDocument.Statement)
        .filter(s => JSON.stringify(s.Resource).includes('accelerator-cost-budgets'))
        .map(s => s.Action));

    it.each([
      ['RuntimeRouterFn',         'dynamodb:BatchGetItem'],
      ['PipelineExecutorFn',      'dynamodb:BatchGetItem'],
      ['AsyncPostprocessorFn',    'dynamodb:UpdateItem'],
      ['AgentCoreExecutionRole',  'dynamodb:UpdateItem'],
    ])('%s can use the cost-budgets table (%s)', (role, action) => {
      expect(costBudgetActions(role)).toContain(action);
    });

    // It only reads AppConfig; the circuit is checked where models are chosen
    it('the circuit breaker Lambda has no access to the failure counters', () => {
      expect(costBudgetActions('CircuitBreakerFn')).toBe('[]');
    });

    // The handlers read these names with no fallback, so a missing one fails at startup
    it.each([
      ['accelerator-runtime-router',      ['COST_BUDGET_TABLE', 'CONVERSATION_TABLE', 'AGENTCORE_MEMORY_NAMESPACE_ROOT']],
      ['accelerator-async-postprocessor', ['COST_BUDGET_TABLE', 'CONVERSATION_TABLE']],
      ['accelerator-sessions',      ['CONVERSATION_TABLE', 'AGENTCORE_MEMORY_ID', 'AGENTCORE_MEMORY_NAMESPACE_ROOT']],
      ['accelerator-runtime-simple-rag',  ['INBOUND_RAG_FN', 'COST_BUDGET_TABLE']],
      ['accelerator-agent-dispatcher',    ['RUNTIME_STRANDS_FN', 'PIPELINE_EXECUTOR_FN']],
      ['accelerator-pipeline-executor',   ['SIMPLE_RAG_FN', 'STRANDS_FN']],
      ['accelerator-ws-handler',          ['WS_CONNECTIONS_TABLE']],
    ])('%s gets the resource names it needs', (functionName, names) => {
      const fn = Object.values(template.findResources('AWS::Lambda::Function', {
        Properties: { FunctionName: functionName },
      }))[0] as any;
      const variables = fn.Properties.Environment.Variables;
      names.forEach(name => expect(variables).toHaveProperty(name));
    });

    // AgentCore allows 50 environment variables, so the Runtime gets only what the container reads
    it('the Strands AgentCore Runtime gets only the variables its container reads', () => {
      const runtime = Object.values(template.findResources('AWS::BedrockAgentCore::Runtime'))[0] as any;
      expect(Object.keys(runtime.Properties.EnvironmentVariables).sort()).toEqual([
        'AGENTCORE_GATEWAY_ID', 'BEDROCK_MODEL_ID', 'CONTENT_GUARDRAIL_ID', 'COST_BUDGET_TABLE', 'INBOUND_RAG_FN',
        'LOG_LEVEL', 'MCP_SERVERS', 'POWERTOOLS_SERVICE_NAME', 'STRANDS_MAX_TURNS',
      ]);
    });

    it('pipeline executor can read the use case registry', () => {
      const policies = Object.values(template.findResources('AWS::IAM::Policy'))
        .filter(p => JSON.stringify(p.Properties.Roles).includes('PipelineExecutorFn'));
      const statements = JSON.stringify(policies.map(p => p.Properties.PolicyDocument.Statement));
      expect(statements).toContain('dynamodb:GetItem');
      expect(statements).toContain('accelerator-use-case-registry');
    });

    it('runtime-router has RUNTIME_SIMPLE_RAG_FN env var', () => {
      template.hasResourceProperties('AWS::Lambda::Function', {
        FunctionName: 'accelerator-runtime-router',
        Environment: {
          Variables: Match.objectLike({
            RUNTIME_SIMPLE_RAG_FN: Match.anyValue(),
          }),
        },
      });
    });
  });

  describe('IAM policies', () => {
    // Who can invoke what: the Lambdas each one's code calls, and no others
    const invokable = (t: Template, roleId: string) => [...new Set(Object.values(t.findResources('AWS::IAM::Policy'))
      .filter(p => JSON.stringify(p.Properties.Roles).includes(roleId))
      .flatMap(p => p.Properties.PolicyDocument.Statement as { Action: string | string[]; Resource: unknown }[])
      .filter(st => ([] as string[]).concat(st.Action).some(a => a.startsWith('lambda:Invoke') || a === 'lambda:*'))
      .flatMap(st => [...JSON.stringify(st.Resource).matchAll(/:function:([^"]+)/g)].map(m => m[1])))].sort();
    const roleOf = (t: Template, fn: string) => {
      const fns = t.findResources('AWS::Lambda::Function', { Properties: { FunctionName: fn } });
      return (Object.values(fns)[0].Properties.Role as { 'Fn::GetAtt': string[] })['Fn::GetAtt'][0];
    };

    it.each([
      ['runtime-simple-rag', ['inbound-rag']],
      ['runtime-strands', ['strands-*']],
      ['runtime-router', ['circuit-breaker', 'llm-judge', 'pre-validation', 'quality-exception',
        'runtime-simple-rag', 'runtime-strands', 'semantic-cache']],
      ['agent-dispatcher', ['inbound-rag', 'pipeline-executor', 'runtime-strands']],
      ['async-postprocessor', ['llm-judge', 'semantic-cache']],
      ['pipeline-executor', ['agent-dispatcher', 'runtime-simple-rag', 'runtime-strands']],
    ])('%s can invoke only the Lambdas it calls', (fn, calls) => {
      expect(invokable(template, roleOf(template, `accelerator-${fn}`))).toEqual(
        (calls as string[]).map(c => `accelerator-${c}`));
    });

    it('the Strands container can invoke only inbound-rag', () => {
      const roles = template.findResources('AWS::IAM::Role', { Properties: { RoleName: 'accelerator-agentcore-execution' } });
      expect(invokable(template, Object.keys(roles)[0])).toEqual(['accelerator-inbound-rag']);
    });

    // OpenSearch Serverless refuses a role its data access policies don't name,
    // whatever IAM allows. The container searches through inbound-rag, so it has neither.
    it('names exactly the Lambdas that use the vector store in a data access policy', () => {
      const policies = Object.values(template.findResources('AWS::OpenSearchServerless::AccessPolicy')) as any[];
      expect(policies.map(p => [p.Properties.Name, p.Properties.Type])).toEqual([['accelerator-data-orch', 'data']]);
      const principals = JSON.stringify(policies[0].Properties.Policy);
      const named = ['ingestion', 'documents', 'use-case-deletion', 'knowledge-index'];
      for (const fn of named) expect(principals).toContain(roleOf(template, `accelerator-${fn}`));
      const aossRoles = Object.values(template.findResources('AWS::IAM::Policy'))
        .filter(p => JSON.stringify(p.Properties.PolicyDocument).includes('aoss:APIAccessAll'))
        .flatMap(p => p.Properties.Roles.map((r: { Ref: string }) => r.Ref)).sort();
      expect(aossRoles).toEqual(named.map(fn => roleOf(template, `accelerator-${fn}`)).sort());
    });

    it('agent-dispatcher needs no document search without managed agents', () => {
      const t = build({ managedAgentRuntime: false });
      expect(invokable(t, roleOf(t, 'accelerator-agent-dispatcher'))).not.toContain('accelerator-inbound-rag');
    });

    it('nothing can invoke every Lambda of the deployment, and strands-* matches none of the platform\'s', () => {
      const all = Object.keys(template.findResources('AWS::IAM::Role')).flatMap(id => invokable(template, id));
      expect(all).not.toContain('accelerator-*');
      expect(all.filter(name => name.includes('*') && name !== 'accelerator-strands-*' && !name.includes(':'))).toEqual([]);
      const names = Object.values(template.findResources('AWS::Lambda::Function')).map(f => String(f.Properties.FunctionName));
      expect(names.filter(name => name.startsWith('accelerator-strands-'))).toEqual([]);
    });

    it.each(['agent-dispatcher', 'pipeline-executor'])(
      "%s's role has the name the signing key's policy allows, and keeps its basic permissions", (fn) => {
        const role = template.findResources('AWS::IAM::Role')[roleOf(template, `accelerator-${fn}`)];
        expect(role.Properties.RoleName).toBe(`accelerator-${fn}-signer`);
        expect(JSON.stringify(role.Properties.ManagedPolicyArns)).toContain('AWSLambdaBasicExecutionRole');
      });

    it('only those two roles are granted kms:Sign', () => {
      const signing = Object.values(template.findResources('AWS::IAM::Policy'))
        .filter(p => JSON.stringify(p.Properties.PolicyDocument).includes('kms:Sign'));
      expect(signing.map(p => p.Properties.Roles[0].Ref).sort()).toEqual(
        ['agent-dispatcher', 'pipeline-executor'].map(fn => roleOf(template, `accelerator-${fn}`)).sort());
    });

    it('runtime-router can invoke AgentCore runtimes', () => {
      template.hasResourceProperties('AWS::IAM::Policy', {
        PolicyDocument: {
          Statement: Match.arrayWith([
            Match.objectLike({
              Sid:    'AgentCoreRuntimeInvoke',
              Action: Match.arrayWith([
                'bedrock-agentcore:InvokeAgentRuntime',
                'bedrock-agentcore:InvokeAgentRuntimeForUser',
              ]),
              Effect: 'Allow',
            }),
          ]),
        },
      });
    });

    // Current Claude models are only callable through cross-Region inference
    // profiles (e.g. eu.anthropic.claude-sonnet-4-6). Those need the profile ARN
    // and the model ARN in every destination Region — see lib/bedrock-iam.ts.
    it('Bedrock invoke permissions cover inference profiles and prompt routers', () => {
      template.hasResourceProperties('AWS::IAM::Policy', {
        PolicyDocument: {
          Statement: Match.arrayWith([
            Match.objectLike({
              Action: Match.arrayWith(['bedrock:InvokeModel', 'bedrock:InvokeModelWithResponseStream']),
              Effect: 'Allow',
              Resource: Match.arrayWith([
                'arn:aws:bedrock:*::foundation-model/*',
                'arn:aws:bedrock:::foundation-model/*',
                `arn:aws:bedrock:${REGION}:${ACCOUNT}:inference-profile/*`,
                `arn:aws:bedrock:${REGION}:${ACCOUNT}:prompt-router/*`,
                `arn:aws:bedrock:${REGION}:${ACCOUNT}:default-prompt-router/*`,
              ]),
            }),
          ]),
        },
      });
    });

    it('with allowedModelIds, every Bedrock permission names only the allowed models', () => {
      const allowed = [mockConfig.bedrockModelId, mockConfig.judgeModelId];
      const json = JSON.stringify(build({ allowedModelIds: allowed }).toJSON());
      expect(json).not.toContain('foundation-model/*');
      expect(json).not.toContain('inference-profile/*');
      expect(json).toContain(`foundation-model/${mockConfig.bedrockModelId}`);
      expect(json).toContain(`foundation-model/${mockConfig.embeddingModelId}`);
    });

    it('no Bedrock permission is limited to in-Region foundation models', () => {
      expect(JSON.stringify(template.toJSON()))
        .not.toContain(`arn:aws:bedrock:${REGION}::foundation-model/*`);
    });

    it('hitl-review-api can send SFN task tokens', () => {
      template.hasResourceProperties('AWS::IAM::Policy', {
        PolicyDocument: {
          Statement: Match.arrayWith([
            Match.objectLike({
              Sid:    'SfnTaskToken',
              Action: Match.arrayWith([
                'states:SendTaskSuccess',
                'states:SendTaskFailure',
              ]),
              Effect: 'Allow',
            }),
          ]),
        },
      });
    });

    it('circuit-breaker has AppConfig read permissions', () => {
      template.hasResourceProperties('AWS::IAM::Policy', {
        PolicyDocument: {
          Statement: Match.arrayWith([
            Match.objectLike({
              Sid:    'AppConfigAccess',
              Action: Match.arrayWith([
                'appconfig:StartConfigurationSession',
              ]),
              Effect: 'Allow',
            }),
          ]),
        },
      });
    });

    it('limits the circuit breaker\'s AppConfig reads to this deployment\'s application', () => {
      const statements = Object.values(template.findResources('AWS::IAM::Policy'))
        .flatMap(p => p.Properties.PolicyDocument.Statement)
        .filter((s: any) => s.Sid === 'AppConfigAccess');
      expect(statements).toHaveLength(1);
      const resources = JSON.stringify(statements[0].Resource);
      expect(resources).not.toContain('"*"');
      expect(resources).toContain(':application/');
      expect(resources).toContain('AppConfigApp');
    });

    it('refuses publishing to the review topics without TLS', () => {
      const policies = Object.values(template.findResources('AWS::SNS::TopicPolicy'));
      const tlsOnly = policies.filter(p => p.Properties.PolicyDocument.Statement.some((s: any) =>
        s.Effect === 'Deny' && s.Condition?.Bool?.['aws:SecureTransport'] === 'false'));
      const topics = tlsOnly.flatMap(p => p.Properties.Topics.map((t: any) => t.Ref));
      expect(topics.sort()).toEqual(Object.keys(template.findResources('AWS::SNS::Topic')).sort());
    });
  });

  describe('Step Functions', () => {
    it('creates accelerator-hitl-workflow as a Standard state machine', () => {
      template.hasResourceProperties('AWS::StepFunctions::StateMachine', {
        StateMachineName: 'accelerator-hitl-workflow',
        StateMachineType: 'STANDARD',
      });
    });

    it('waits the configured review window with no heartbeat timeout cutting it short', () => {
      const machine = Object.values(template.findResources('AWS::StepFunctions::StateMachine', {
        Properties: { StateMachineName: 'accelerator-hitl-workflow' },
      }))[0] as any;
      const definition = JSON.stringify(machine.Properties.DefinitionString);
      expect(definition).not.toContain('HeartbeatSeconds');
      expect(definition).toContain('States.Timeout');
    });

    it('creates accelerator-agent-execution as a Standard state machine', () => {
      template.hasResourceProperties('AWS::StepFunctions::StateMachine', {
        StateMachineName: 'accelerator-agent-execution',
        StateMachineType: 'STANDARD',
      });
    });

    it('saves an added answer only after the approval reaches the workflow, and still tells the user if it fails', () => {
      const machine = Object.values(template.findResources('AWS::StepFunctions::StateMachine', {
        Properties: { StateMachineName: 'accelerator-hitl-workflow' },
      }))[0] as any;
      const parts = machine.Properties.DefinitionString['Fn::Join'][1];
      const definition = JSON.parse(parts.map((p: unknown) => typeof p === 'string' ? p : 'TOKEN').join(''));
      const states = definition.States;
      const outcome = states.ReviewOutcome.Choices;
      expect(outcome[0].And).toEqual(expect.arrayContaining([
        { Variable: '$.reviewDecision.correction', IsPresent: true }]));
      expect(outcome[0].Next).toBe('SaveCorrection');
      expect(outcome[1].Next).toBe('NotifyUserApproved');
      expect(states.SaveCorrection.Resource).toContain('aws-sdk:s3:putObject');
      // The object, which Step Functions writes as JSON; a string would be encoded twice
      expect(states.SaveCorrection.Parameters['Body.$']).toBe('$.reviewDecision.correction');
      expect(states.SaveCorrection.Next).toBe('NotifyUserApproved');
      expect(states.SaveCorrection.Retry[0].ErrorEquals).toEqual(['States.ALL']);
      expect(states.SaveCorrection.Catch[0].Next).toBe('NotifyUserApprovedCorrectionNotSaved');
      expect(states.NotifyUserApprovedCorrectionNotSaved.Next).toBe('CorrectionNotSaved');
      expect(states.CorrectionNotSaved.Type).toBe('Fail');
    });

    it('lets the HITL workflow write only to corrections/ in the feedback bucket', () => {
      const policies = Object.values(template.findResources('AWS::IAM::Policy'))
        .filter(p => JSON.stringify(p.Properties.Roles).includes('HitlStateMachine'));
      const put = policies.flatMap(p => p.Properties.PolicyDocument.Statement)
        .filter((st: any) => [st.Action].flat().includes('s3:putObject'));
      expect(put).toHaveLength(1);
      expect(JSON.stringify(put[0].Resource)).toContain('/corrections/*');
    });

    it('HITL workflow uses WAIT_FOR_TASK_TOKEN integration', () => {
      // DefinitionString is an Fn::Join object at synthesis time (Lambda ARNs
      // are tokens); match inside the join parts array for the pattern.
      template.hasResourceProperties('AWS::StepFunctions::StateMachine', {
        StateMachineName: 'accelerator-hitl-workflow',
        DefinitionString: {
          'Fn::Join': Match.arrayWith([
            Match.arrayWith([Match.stringLikeRegexp('waitForTaskToken')]),
          ]),
        },
      });
    });
  });

  describe('AppConfig', () => {
    /** The circuit-breaker profile's flags in a built template. */
    const circuitBreakerFlags = (t: Template) => {
      const profileId = Object.entries(t.findResources('AWS::AppConfig::ConfigurationProfile'))
        .find(([, p]) => (p as any).Properties.Name === 'circuit-breakers')![0];
      const version = Object.values(t.findResources('AWS::AppConfig::HostedConfigurationVersion'))
        .find(v => (v as any).Properties.ConfigurationProfileId.Ref === profileId) as any;
      return JSON.parse(version.Properties.Content);
    };

    it('names the AppConfig application genai-accelerator by default', () => {
      build({ appName: undefined }).hasResourceProperties('AWS::AppConfig::Application', {
        Name: 'genai-accelerator',
      });
    });

    it('puts the default models and the judge models in the circuit-breaker flags', () => {
      const flags = circuitBreakerFlags(template);
      expect(flags.activeModel).toBe(mockConfig.bedrockModelId);
      expect(flags.fallbackModel).toBe(mockConfig.fallbackModelId);
      expect(flags.judgeModel).toBe(mockConfig.judgeModelId);
      expect(flags.judgeFallbackModel).toBe(mockConfig.judgeFallbackModelId);
    });

    it('leaves allowedModelIds out of the flags when any model is allowed', () => {
      const flags = circuitBreakerFlags(template);
      expect('allowedModelIds' in flags).toBe(false);
    });

    // A deploy that changes the flags deploys them again in full, so the switches set
    // by hand in an incident live in their own profile
    it('keeps the incident switches out of the circuit-breaker flags', () => {
      const flags = circuitBreakerFlags(template);
      expect('enableAI' in flags).toBe(false);
      expect('modelOverrides' in flags).toBe(false);
      expect('maintenanceMode' in flags).toBe(false);
    });

    it('deploys the incident switches, all off, in their own profile', () => {
      const profiles = template.findResources('AWS::AppConfig::ConfigurationProfile');
      const [profileId] = Object.entries(profiles)
        .filter(([, p]) => (p as any).Properties.Name === 'incident-switches').map(([id]) => id);
      expect(profileId).toBeDefined();
      const versions = Object.entries(template.findResources('AWS::AppConfig::HostedConfigurationVersion'))
        .filter(([, v]) => (v as any).Properties.ConfigurationProfileId.Ref === profileId);
      expect(versions).toHaveLength(1);
      const [versionId, version] = versions[0];
      expect(JSON.parse((version as any).Properties.Content)).toEqual({ enableAI: true, modelOverrides: {} });
      template.hasResourceProperties('AWS::AppConfig::Deployment', {
        ConfigurationProfileId: { Ref: profileId },
        ConfigurationVersion: { Ref: versionId },
      });
      template.hasResourceProperties('AWS::Lambda::Function', {
        FunctionName: 'accelerator-circuit-breaker',
        Environment: { Variables: Match.objectLike({ APPCONFIG_INCIDENT_PROFILE_ID: { Ref: profileId } }) },
      });
    });

    // Its content must never depend on config: a change would redeploy it and undo the switches
    it('deploys the same incident switches whatever the config', () => {
      const content = (t: Template) => Object.values(t.findResources('AWS::AppConfig::HostedConfigurationVersion'))
        .map(v => (v as any).Properties.Content)
        .find(c => 'modelOverrides' in JSON.parse(c));
      const changed = build({
        perUserDailyTokenBudget: mockConfig.perUserDailyTokenBudget + 1,
        enableLlmJudge: !mockConfig.enableLlmJudge,
        allowedModelIds: [mockConfig.bedrockModelId, mockConfig.judgeModelId],
        judgeFallbackModelId: 'eu.judge-backup',
      });
      expect(content(changed)).toBe(content(template));
    });

    // AppConfig runs one deployment at a time in an environment
    it('deploys the incident switches after the circuit-breaker flags', () => {
      const deployments = template.findResources('AWS::AppConfig::Deployment');
      const [flagsDeploymentId] = Object.entries(deployments)
        .filter(([, d]) => (d as any).Properties.Description.startsWith('Circuit-breaker')).map(([id]) => id);
      const incident = Object.values(deployments)
        .find(d => (d as any).Properties.Description.startsWith('Incident')) as any;
      expect(incident.DependsOn).toContain(flagsDeploymentId);
    });

    it('puts allowedModelIds in the flags and the Lambdas when it is set', () => {
      const allowed = [mockConfig.bedrockModelId, mockConfig.judgeModelId, 'eu.amazon.nova-pro-v1:0'];
      const built = build({ allowedModelIds: allowed });
      expect(circuitBreakerFlags(built).allowedModelIds).toEqual(allowed);
      built.hasResourceProperties('AWS::Lambda::Function', {
        FunctionName: 'accelerator-use-case-registry',
        Environment: { Variables: Match.objectLike({ ALLOWED_MODEL_IDS: JSON.stringify(allowed) }) },
      });
    });

    it('puts judgeFallbackModelId in the flags when it is set', () => {
      expect(circuitBreakerFlags(build({ judgeFallbackModelId: 'eu.judge-backup' })).judgeFallbackModel)
        .toBe('eu.judge-backup');
    });

    it('puts the daily token budgets in the circuit-breaker flags', () => {
      const flags = circuitBreakerFlags(template);
      expect(flags.globalDailyTokenBudget).toBe(mockConfig.globalDailyTokenBudget);
      expect(flags.perUserDailyTokenBudget).toBe(mockConfig.perUserDailyTokenBudget);
    });

    it('names the AppConfig application after appName', () => {
      build({ appName: 'genai-sandbox' })
        .hasResourceProperties('AWS::AppConfig::Application', {
          Name: 'genai-sandbox',
        });
    });

    // AppConfig deletion protection would block a teardown within an hour of use
    it('lets the stack delete its own AppConfig environment and profile', () => {
      template.hasResourceProperties('AWS::AppConfig::Environment', { DeletionProtectionCheck: 'BYPASS' });
      template.hasResourceProperties('AWS::AppConfig::ConfigurationProfile', { DeletionProtectionCheck: 'BYPASS' });
    });

    it('creates circuit-breaker configuration profile', () => {
      template.hasResourceProperties('AWS::AppConfig::ConfigurationProfile', {
        Name: 'circuit-breakers',
      });
    });

    // Without a deployment, StartConfigurationSession fails with "Deployment not found"
    it('deploys the circuit-breaker flags to the environment straight away', () => {
      const [versionId] = Object.keys(template.findResources('AWS::AppConfig::HostedConfigurationVersion'));
      const [strategyId] = Object.keys(template.findResources('AWS::AppConfig::DeploymentStrategy'));
      template.hasResourceProperties('AWS::AppConfig::Deployment', {
        ConfigurationVersion: { Ref: versionId },
        DeploymentStrategyId: { Ref: strategyId },
      });
      template.hasResourceProperties('AWS::AppConfig::DeploymentStrategy', {
        DeploymentDurationInMinutes: 0,
        FinalBakeTimeInMinutes: 0,
        GrowthFactor: 100,
      });
    });
  });

  describe('WebSocket API', () => {
    it('creates accelerator-ws WebSocket API', () => {
      template.hasResourceProperties('AWS::ApiGatewayV2::Api', {
        Name: 'accelerator-ws',
        ProtocolType: 'WEBSOCKET',
      });
    });

    it('deploys the WebSocket API to a live stage', () => {
      template.hasResourceProperties('AWS::ApiGatewayV2::Stage', {
        StageName: 'live',
        AutoDeploy: true,
      });
    });

    it('logs who connects, but never the query string, which holds the token', () => {
      template.hasResourceProperties('AWS::Logs::LogGroup', {
        LogGroupName: '/accelerator/ws-access',
      });
      const [stage] = Object.values(template.findResources('AWS::ApiGatewayV2::Stage')) as any[];
      expect(JSON.stringify(stage.Properties.AccessLogSettings.DestinationArn)).toContain('WebSocketAccessLogs');
      // Exactly these fields: a new one must be checked for the token before it's added
      expect(JSON.parse(stage.Properties.AccessLogSettings.Format)).toEqual({
        requestId: '$context.requestId',
        extendedRequestId: '$context.extendedRequestId',
        ip: '$context.identity.sourceIp',
        requestTime: '$context.requestTime',
        eventType: '$context.eventType',
        routeKey: '$context.routeKey',
        status: '$context.status',
        connectionId: '$context.connectionId',
        error: '$context.error.message',
      });
      // Execution logs could include the query string
      expect(stage.Properties.DefaultRouteSettings?.LoggingLevel).toBeUndefined();
      expect(stage.Properties.DefaultRouteSettings?.DataTraceEnabled).toBeUndefined();
    });

    it('requires a sign-in on $connect: the Cognito token from the token query parameter', () => {
      template.hasResourceProperties('AWS::ApiGatewayV2::Route', {
        RouteKey: '$connect',
        AuthorizationType: 'CUSTOM',
      });
      template.hasResourceProperties('AWS::ApiGatewayV2::Authorizer', {
        AuthorizerType: 'REQUEST',
        IdentitySource: ['route.request.querystring.token'],
      });
      const authorizerFn = Object.values(template.findResources('AWS::Lambda::Function', {
        Properties: { FunctionName: 'accelerator-ws-authorizer' },
      }))[0] as any;
      const env = authorizerFn.Properties.Environment.Variables;
      expect(JSON.stringify(env.OIDC_ISSUER_URL)).toContain('cognito-idp');
      expect(JSON.stringify(env.OIDC_ISSUER_URL)).toContain('eu-west-1_mockpool');
      // An ID token from any of the pool's app clients: each browser UI has its own
      expect(env.OIDC_AUDIENCE).toBe('');
      expect(env.ANY_COGNITO_APP_CLIENT).toBe('true');
    });

    it('makes the default route two-way so clients can ask for their connection ID', () => {
      template.hasResourceProperties('AWS::ApiGatewayV2::Route', {
        RouteKey: '$default',
        RouteResponseSelectionExpression: '$default',
      });
    });

    it('lets every Lambda that has the callback URL send messages', () => {
      const sends = (Object.values(template.findResources('AWS::IAM::Policy')) as any[])
        .filter(p => JSON.stringify(p.Properties.PolicyDocument).includes('execute-api:ManageConnections'))
        .flatMap(p => p.Properties.Roles.map((r: { Ref: string }) => r.Ref));
      const withUrl = (Object.values(template.findResources('AWS::Lambda::Function')) as any[])
        .filter(fn => fn.Properties.Environment?.Variables?.WS_CALLBACK_URL);
      expect(withUrl.map(fn => fn.Properties.FunctionName).sort()).toEqual([
        'accelerator-agent-failure-handler', 'accelerator-async-postprocessor',
        'accelerator-runtime-router', 'accelerator-runtime-simple-rag',
      ]);
      for (const fn of withUrl) {
        const role = fn.Properties.Role['Fn::GetAtt'][0];
        expect({ fn: fn.Properties.FunctionName, canSend: sends.includes(role) })
          .toEqual({ fn: fn.Properties.FunctionName, canSend: true });
      }
    });

    it('lets only the router read the connections table to check ownership', () => {
      const policies = Object.values(template.findResources('AWS::IAM::Policy')) as any[];
      const routerPolicy = policies.find(p => JSON.stringify(p.Properties.Roles).includes('RuntimeRouterFn'));
      expect(JSON.stringify(routerPolicy.Properties.PolicyDocument)).toContain('accelerator-ws-connections');
    });
  });
});

describe('AcceleratorOrchestrationStack WebSocket API per mode', () => {
  const wsApis = (template: Template) =>
    Object.keys(template.findResources('AWS::ApiGatewayV2::Api')).length;

  it('uses IAM signing on $connect in iam auth mode', () => {
    const template = build({ authMode: 'iam' });
    template.hasResourceProperties('AWS::ApiGatewayV2::Route', {
      RouteKey: '$connect',
      AuthorizationType: 'AWS_IAM',
    });
  });

  it('checks the OIDC issuer and audience in oidc auth mode', () => {
    const template = build({
      authMode: 'oidc', oidcIssuerUrl: 'https://login.example.com/tenant/v2.0', oidcAudience: 'api-client',
    });
    template.hasResourceProperties('AWS::Lambda::Function', {
      FunctionName: 'accelerator-ws-authorizer',
      Environment: { Variables: Match.objectLike({
        OIDC_ISSUER_URL: 'https://login.example.com/tenant/v2.0', OIDC_AUDIENCE: 'api-client',
        ANY_COGNITO_APP_CLIENT: 'false',
      }) },
    });
  });

  it('refuses an OIDC issuer URL that is not https', () => {
    expect(() => build({
      authMode: 'oidc', oidcIssuerUrl: 'http://login.example.com/tenant/v2.0', oidcAudience: 'api-client',
    })).toThrow(/must start with https:\/\//);
  });

  it('has no WebSocket API in api-key auth mode', () => {
    expect(wsApis(build({ authMode: 'api-key' }))).toBe(0);
  });

  it('has no WebSocket API in the private network mode', () => {
    const template = build({ networkMode: 'private' });
    expect(wsApis(template)).toBe(0);
    const router = Object.values(template.findResources('AWS::Lambda::Function', {
      Properties: { FunctionName: 'accelerator-runtime-router' },
    }))[0] as any;
    expect(router.Properties.Environment.Variables.WS_CALLBACK_URL).toBeUndefined();
  });
});

describe('AcceleratorOrchestrationStack registry choices', () => {
  it('lets the registry list guardrails, models, prompts and tagged agent Lambdas, read-only', () => {
    const policies = Object.values(build().findResources('AWS::IAM::Policy')) as any[];
    const registryPolicy = policies.find(p => JSON.stringify(p.Properties.Roles).includes('UseCaseRegistryFn'));
    const statement = (registryPolicy.Properties.PolicyDocument.Statement as any[]).find(st => st.Sid === 'ListChoices');
    expect(statement.Action).toEqual([
      'bedrock:ListGuardrails', 'bedrock:ListInferenceProfiles', 'bedrock:ListFoundationModels',
      'bedrock:ListPrompts', 'tag:GetResources',
    ]);
    // Only List and Get actions
    expect((statement.Action as string[]).every(a => /:(List|Get)/.test(a))).toBe(true);
  });
});

describe('AcceleratorOrchestrationStack Strands container prompts', () => {
  it('lets the container read Prompt Management prompts, for a use case with a promptId', () => {
    const policies = Object.values(build().findResources('AWS::IAM::Policy')) as any[];
    const containerPolicy = policies.find(p => JSON.stringify(p.Properties.Roles).includes('AgentCoreExecutionRole'));
    const statements = containerPolicy.Properties.PolicyDocument.Statement as any[];
    const prompts = statements.find(st => st.Sid === 'BedrockPrompts');
    expect(prompts.Action).toBe('bedrock:GetPrompt');
    expect(JSON.stringify(prompts.Resource)).toContain(':prompt/*');
  });
});

describe('AcceleratorOrchestrationStack registry defaults', () => {
  it('lets the registry read the circuit breaker, for the defaults it shows administrators', () => {
    const template = build();
    template.hasResourceProperties('AWS::Lambda::Function', {
      FunctionName: 'accelerator-use-case-registry',
      Environment: { Variables: Match.objectLike({ CIRCUIT_BREAKER_FN: Match.anyValue() }) },
    });
    const policies = Object.values(template.findResources('AWS::IAM::Policy')) as any[];
    const registryPolicy = policies.find(p => JSON.stringify(p.Properties.Roles).includes('UseCaseRegistryFn'));
    expect(JSON.stringify(registryPolicy.Properties.PolicyDocument)).toContain('lambda:InvokeFunction');
    expect(JSON.stringify(registryPolicy.Properties.PolicyDocument)).toContain('CircuitBreakerFn');
  });
});

describe('AcceleratorOrchestrationStack pipeline steps in the Strands container', () => {
  it('gives pipeline-executor the AgentCore Runtime ARN and leave to invoke it', () => {
    const template = build();
    template.hasResourceProperties('AWS::Lambda::Function', {
      FunctionName: 'accelerator-pipeline-executor',
      Environment: { Variables: Match.objectLike({ RUNTIME_STRANDS_RUNTIME_ARN: Match.anyValue() }) },
    });
    const policies = Object.values(template.findResources('AWS::IAM::Policy')) as any[];
    const executorPolicy = policies.find(p => JSON.stringify(p.Properties.Roles).includes('PipelineExecutorFn'));
    const document = JSON.stringify(executorPolicy.Properties.PolicyDocument);
    expect(document).toContain('bedrock-agentcore:InvokeAgentRuntime');
    expect(document).toContain('bedrock-agentcore:InvokeAgentRuntimeForUser');
  });
});

describe('AcceleratorOrchestrationStack roles and access (ADR-023)', () => {
  const API_HANDLERS = [
    'accelerator-runtime-router', 'accelerator-query-status', 'accelerator-use-case-registry',
    'accelerator-hitl-review-api', 'accelerator-sessions', 'accelerator-ws-handler',
    'accelerator-documents', 'accelerator-use-case-deletion',
  ];

  it.each(API_HANDLERS)('%s gets the role and gate settings, with defaults', (functionName) => {
    build().hasResourceProperties('AWS::Lambda::Function', {
      FunctionName: functionName,
      Environment: { Variables: Match.objectLike({
        ADMIN_GROUPS: '["admins"]', REVIEWER_GROUPS: '["reviewers"]',
        USER_GROUPS: '[]', PRINCIPAL_GROUPS: '{}',
      }) },
    });
  });

  it('passes configured groups and principals as JSON', () => {
    build({
      authMode: 'iam', userGroups: ['genai-users'],
      principalGroups: { 'arn:aws:iam::111122223333:role/ci-deployer': ['admins'] },
    }).hasResourceProperties('AWS::Lambda::Function', {
      FunctionName: 'accelerator-runtime-router',
      Environment: { Variables: Match.objectLike({
        USER_GROUPS: '["genai-users"]',
        PRINCIPAL_GROUPS: '{"arn:aws:iam::111122223333:role/ci-deployer":["admins"]}',
      }) },
    });
  });

  it('reads cognito:groups on WebSocket $connect in cognito mode', () => {
    build().hasResourceProperties('AWS::Lambda::Function', {
      FunctionName: 'accelerator-ws-authorizer',
      Environment: { Variables: Match.objectLike({ OIDC_GROUPS_CLAIM: 'cognito:groups' }) },
    });
  });

  it('reads oidcGroupsClaim on WebSocket $connect in oidc mode', () => {
    build({
      authMode: 'oidc', oidcIssuerUrl: 'https://login.example.com/tenant/v2.0', oidcAudience: 'api-client',
      oidcGroupsClaim: 'roles',
    }).hasResourceProperties('AWS::Lambda::Function', {
      FunctionName: 'accelerator-ws-authorizer',
      Environment: { Variables: Match.objectLike({ OIDC_GROUPS_CLAIM: 'roles' }) },
    });
  });
});

describe('AcceleratorOrchestrationStack with Bedrock Knowledge Bases', () => {
  // The ingestion policy is the one holding the Knowledge Base sync statement
  function ingestionStatements(template: Template): any[] {
    const policies = Object.values(template.findResources('AWS::IAM::Policy')) as any[];
    const statements = policies.map(p => p.Properties.PolicyDocument.Statement as any[]);
    return statements.find(s => s.some(st => st.Sid === 'BedrockKBStartIngestion')) ?? [];
  }
  const actionsOf = (statements: any[]) => statements.flatMap(st => [].concat(st.Action));

  it('lets ingestion sync the Knowledge Base and write metadata files', () => {
    const statements = ingestionStatements(build({
      vectorStoreBackend: 'bedrock-kb',
      bedrockKnowledgeBaseId: 'KB123',
      bedrockKnowledgeBaseDataSourceId: 'DS123',
    }));
    expect(actionsOf(statements)).toEqual(expect.arrayContaining([
      'bedrock:StartIngestionJob', 'bedrock:GetIngestionJob', 's3:PutObject', 'ssm:GetParameter',
    ]));
  });

  it("gives Lambdas the data source's parameter, never its ID, which changes with its parser", () => {
    const template = build({
      vectorStoreBackend: 'bedrock-kb', bedrockKnowledgeBaseId: 'KB123', bedrockKnowledgeBaseDataSourceId: 'DS123',
    });
    const fns = Object.values(template.findResources('AWS::Lambda::Function'))
      .map((fn: any) => fn.Properties.Environment?.Variables ?? {})
      .filter((env: any) => 'BEDROCK_KB_DATA_SOURCE_PARAMETER' in env);
    expect(fns.length).toBeGreaterThan(0);
    for (const env of fns) {
      expect(env.BEDROCK_KB_DATA_SOURCE_PARAMETER).toBe('/accelerator-knowledge-base-data-source');
      expect(env).not.toHaveProperty('BEDROCK_KB_DATA_SOURCE_ID');
    }
  });

  it('lets ingestion delete only metadata files, when a document is deleted', () => {
    const statements = ingestionStatements(build({
      vectorStoreBackend: 'bedrock-kb',
      bedrockKnowledgeBaseId: 'KB123',
      bedrockKnowledgeBaseDataSourceId: 'DS123',
    }));
    const deletes = statements.filter(st => [].concat(st.Action).some((a: string) => a.startsWith('s3:DeleteObject')));
    expect(deletes).toHaveLength(1);
    expect(JSON.stringify(deletes[0].Resource)).toContain('/documents/*.metadata.json');
  });

  it('gives ingestion no Knowledge Base sync access without a Knowledge Base', () => {
    expect(ingestionStatements(build())).toEqual([]);
  });
});

describe('AcceleratorOrchestrationStack Step Functions throttle retries', () => {
  // A throttled Lambda task never started, so retrying it is safe; without the
  // retry one throttle failed the request or left it showing RUNNING
  const template = build();
  // Each definition is a Fn::Join of JSON text and tokens (ARNs inside string
  // values); swapping each token for "X" gives JSON that parses
  const states: Record<string, any> = Object.assign({}, ...Object.values(
    template.findResources('AWS::StepFunctions::StateMachine')).map((sm: any) => {
    const parts = sm.Properties.DefinitionString['Fn::Join'][1];
    return JSON.parse(parts.map((p: unknown) => (typeof p === 'string' ? p : 'X')).join('')).States;
  }));

  it.each(['DispatchAgent', 'PostProcess', 'WriteAgentFailure', 'WriteHitlRecord',
    'NotifyExpertAndWait', 'NotifyUserApproved', 'NotifyUserRejected'])('%s retries a Lambda throttle', (task) => {
    const retry = (states[task].Retry ?? []).find((r: any) => r.ErrorEquals.includes('Lambda.TooManyRequestsException'));
    expect(retry).toMatchObject({ IntervalSeconds: 1, BackoffRate: 2, MaxAttempts: 5, JitterStrategy: 'FULL' });
  });

  it('records a failed expert notification apart from a review that timed out', () => {
    const catches = Object.fromEntries(states.NotifyExpertAndWait.Catch
      .map((c: any) => [c.Next, c.ErrorEquals]));
    expect(catches).toEqual({
      HitlReviewTimeout: ['States.Timeout', 'States.HeartbeatTimeout'],
      HitlReviewFailed:  ['States.TaskFailed'],
    });
    expect(states.HitlReviewTimeout.Error).toBe('ReviewTimeout');
    expect(states.HitlReviewFailed.Error).toBe('ReviewFailed');
  });

  const TASKS = ['DispatchAgent', 'PostProcess', 'WriteAgentFailure', 'WriteHitlRecord',
    'NotifyExpertAndWait', 'NotifyUserApproved', 'NotifyUserRejected'];
  const AFTER_START = ['Lambda.ClientExecutionTimeoutException', 'Lambda.SdkClientException'];
  const retriedErrors = (task: string): string[] => (states[task].Retry ?? []).flatMap((r: any) => r.ErrorEquals);

  it.each(TASKS)('%s backs off with full jitter on every retry', (task) => {
    const retries = states[task].Retry ?? [];
    expect(retries.length).toBe(2);
    for (const r of retries) expect(r).toMatchObject({ BackoffRate: 2, JitterStrategy: 'FULL' });
  });

  it.each(['DispatchAgent', 'PostProcess', 'WriteHitlRecord'])(
    '%s never retries errors that can follow a started run', (task) => {
      const errors = retriedErrors(task);
      for (const e of AFTER_START) expect(errors).not.toContain(e);
      expect(errors).toEqual(expect.arrayContaining(['Lambda.ServiceException', 'Lambda.AWSLambdaException']));
    });

  it.each(['WriteAgentFailure', 'NotifyExpertAndWait', 'NotifyUserApproved', 'NotifyUserRejected'])(
    '%s, safe to repeat, retries every Lambda service error', (task) => {
      expect(retriedErrors(task)).toEqual(expect.arrayContaining(AFTER_START));
    });
});

describe('AcceleratorOrchestrationStack Strands container image', () => {
  // Copies the image's build folder, to check what's in it
  const stack = buildStack({}, true);
  const template = Template.fromStack(stack);
  const runtime = Object.values(template.findResources('AWS::BedrockAgentCore::Runtime'))[0] as any;
  const containerUri = JSON.stringify(runtime.Properties.AgentRuntimeArtifact.ContainerConfiguration.ContainerUri);
  // The stack's asset manifest lists the images cdk deploy builds and pushes
  const assembly = cdk.Stage.of(stack)!.synth();
  const manifest = assembly.artifacts.find(a => a instanceof cxapi.AssetManifestArtifact
    && a.id.startsWith(stack.artifactId)) as cxapi.AssetManifestArtifact;
  const images = Object.entries(JSON.parse(fs.readFileSync(manifest.file, 'utf8')).dockerImages ?? {}) as [string, any][];

  it('builds the image during cdk deploy, into the CDK bootstrap repository', () => {
    expect(images).toHaveLength(1);
    expect(containerUri).toContain('container-assets');
  });

  it('tags the image by its contents, not latest, so a code change rolls out', () => {
    const [hash, image] = images[0];
    const tag = (Object.values(image.destinations)[0] as any).imageTag;
    expect(tag).toBe(hash);
    expect(containerUri).toContain(hash);
    expect(containerUri).not.toContain(':latest');
  });

  it('builds for ARM64, which AgentCore runs', () => {
    expect(images[0][1].source.platform).toBe('linux/arm64');
  });

  it('leaves tests and Python caches out of the image, so running the tests changes nothing', () => {
    const staged = fs.readdirSync(path.join(assembly.directory, images[0][1].source.directory));
    expect(staged).toEqual(expect.arrayContaining(['Dockerfile', 'requirements.txt', 'src']));
    expect(staged).not.toContain('tests');
  });

  it('no longer waits for a hand-pushed image', () => {
    expect(Object.keys(template.findResources('Custom::AcceleratorStrandsImageCheck'))).toHaveLength(0);
  });
});

describe('AcceleratorOrchestrationStack service network (ADR-021)', () => {
  // The WebSocket authorizer only checks tokens, so it runs outside the VPC in both;
  // CDK's own custom resource handlers have no function name and are left out too
  const vpcConfigs = (template: Template) =>
    Object.values(template.findResources('AWS::Lambda::Function'))
      .filter((fn: any) => fn.Properties.FunctionName && fn.Properties.FunctionName !== 'accelerator-ws-authorizer')
      .map((fn: any) => fn.Properties.VpcConfig);

  it('runs every other Lambda in the VPC by default', () => {
    const configs = vpcConfigs(build());
    expect(configs.length).toBeGreaterThan(15);
    expect(configs.every(c => c?.SubnetIds?.length === 2 && c.SecurityGroupIds?.length === 1)).toBe(true);
  });

  it('runs every Lambda outside a VPC with serviceNetwork public', () => {
    const configs = vpcConfigs(build({ serviceNetwork: 'public' }));
    expect(configs.length).toBeGreaterThan(15);
    expect(configs.every(c => c === undefined)).toBe(true);
  });
});

describe('evaluation', () => {
  it('has no evaluation Lambda: the nightly one is in the Observability stack', () => {
    expect(JSON.stringify(build().findResources('AWS::Lambda::Function'))).not.toContain('accelerator-evaluation');
  });
});

describe('example AgentCore Gateway', () => {
  const runtimeEnv = (t: Template) =>
    (Object.values(t.findResources('AWS::BedrockAgentCore::Runtime'))[0] as any).Properties.EnvironmentVariables;
  const runtimePolicies = (t: Template) => JSON.stringify(Object.values(t.findResources('AWS::IAM::Policy'))
    .filter(p => JSON.stringify(p.Properties.Roles).includes('AgentCoreExecutionRole')));

  it('is never created here, and with no agentcoreGatewayId the container gets no Gateway', () => {
    const t = build();
    expect(Object.keys(t.findResources('AWS::BedrockAgentCore::Gateway'))).toHaveLength(0);
    expect(runtimeEnv(t).AGENTCORE_GATEWAY_ID).toBe('');
    expect(runtimePolicies(t)).not.toContain('bedrock-agentcore:InvokeGateway');
  });

  it('gives the container the configured Gateway and lets the runtime role invoke it', () => {
    const t = build({ agentcoreGatewayId: 'tools-abc123' });
    expect(runtimeEnv(t).AGENTCORE_GATEWAY_ID).toBe('tools-abc123');
    expect(runtimePolicies(t)).toContain('bedrock-agentcore:InvokeGateway');
    expect(runtimePolicies(t)).toContain('gateway/tools-abc123');
    expect(Object.keys(t.findResources('AWS::BedrockAgentCore::Gateway'))).toHaveLength(0);
  });
});

describe('MCP server header secrets', () => {
  const secretStatement = (t: Template) => Object.values(t.findResources('AWS::IAM::Policy'))
    .filter(p => JSON.stringify(p.Properties.Roles).includes('AgentCoreExecutionRole'))
    .flatMap((p: any) => p.Properties.PolicyDocument.Statement)
    .find((st: any) => st.Sid === 'McpServerHeaderSecrets');

  it('grants no secrets when no header names one', () => {
    expect(secretStatement(build({ mcpServers: [{ name: 'a', url: 'https://a.example.com/mcp',
      headers: { 'x-team': 'finance' } }] }))).toBeUndefined();
  });

  it('lets the runtime role read each named secret, by name or ARN, and passes the servers to the container', () => {
    const servers: McpServerConfig[] = [
      { name: 'a', url: 'https://a.example.com/mcp', headers: { 'x-api-key': { secret: 'a-key' } } },
      { name: 'b', url: 'https://b.example.com/sse', transport: 'sse' as const,
        headers: { Authorization: { secret: 'arn:aws:secretsmanager:eu-west-1:111111111111:secret:b-AbCdEf' } } },
    ];
    const t = build({ mcpServers: servers });
    const st = secretStatement(t);
    expect(st.Action).toBe('secretsmanager:GetSecretValue');
    const resources = JSON.stringify(st.Resource);
    expect(resources).toContain(':secret:a-key-??????');
    expect(resources).toContain('arn:aws:secretsmanager:eu-west-1:111111111111:secret:b-AbCdEf*');
    const env = (Object.values(t.findResources('AWS::BedrockAgentCore::Runtime'))[0] as any)
      .Properties.EnvironmentVariables;
    expect(JSON.parse(env.MCP_SERVERS)).toEqual(servers);
  });
});

describe('AcceleratorOrchestrationStack: tool sources for allowedTools', () => {
  const registry = (template: Template) => Object.values(template.findResources('AWS::Lambda::Function', {
    Properties: { FunctionName: 'accelerator-use-case-registry' },
  }))[0] as any;
  const statements = (template: Template): any[] => Object.values(template.findResources('AWS::IAM::Policy'))
    .flatMap((p: any) => p.Properties.PolicyDocument.Statement);

  it('gives the registry the Gateway ID and MCP server names, and lets it list the targets', () => {
    const template = build({
      agentcoreGatewayId: 'tools-abc123',
      mcpServers: [{ name: 'jira', url: 'https://jira.example.com/sse' }],
    });
    const env = registry(template).Properties.Environment.Variables;
    expect(env.AGENTCORE_GATEWAY_ID).toBe('tools-abc123');
    expect(env.MCP_SERVER_NAMES).toBe('["jira"]');
    const list = statements(template).find((st) => st.Sid === 'ListGatewayTargets');
    expect(list.Action).toBe('bedrock-agentcore:ListGatewayTargets');
    expect(JSON.stringify(list.Resource)).toContain('gateway/tools-abc123');
  });

  it('lets the registry read the Gateway\'s tools, to show them in the admin console', () => {
    const tools = statements(build({ agentcoreGatewayId: 'tools-abc123' })).find((st) => st.Sid === 'ListGatewayTools');
    expect(tools.Action).toBe('bedrock-agentcore:InvokeGateway');
    expect(JSON.stringify(tools.Resource)).toContain('gateway/tools-abc123');
  });

  it('grants no Gateway listing without a Gateway', () => {
    expect(statements(build()).find((st) => st.Sid === 'ListGatewayTargets')).toBeUndefined();
    expect(statements(build()).find((st) => st.Sid === 'ListGatewayTools')).toBeUndefined();
  });
});

describe('managed-agent runtime (AgentCore Harness)', () => {
  const fnEnv = (t: Template, name: string) =>
    Object.values(t.findResources('AWS::Lambda::Function', { Properties: { FunctionName: name } }))[0]
      .Properties.Environment.Variables;
  let template: Template;
  beforeAll(() => { template = build(); });

  it('creates one harness with no tools allowed, memory off and a 60-second idle timeout', () => {
    template.resourceCountIs('AWS::BedrockAgentCore::Harness', 1);
    template.hasResourceProperties('AWS::BedrockAgentCore::Harness', {
      HarnessName: 'accelerator_managed_agent',
      AllowedTools: [],
      MaxIterations: 10,
      TimeoutSeconds: 300,
      Memory: { Disabled: {} },
      Environment: { AgentCoreRuntimeEnvironment: Match.objectLike({
        LifecycleConfiguration: { IdleRuntimeSessionTimeout: 60 },
      }) },
    });
  });

  it('keeps message text out of the harness logs', () => {
    template.hasResourceProperties('AWS::BedrockAgentCore::Harness', {
      EnvironmentVariables: Match.objectLike({
        OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT: 'false',
        OTEL_SEMCONV_STABILITY_OPT_IN: 'gen_ai_unredacted_attributes=',
      }),
    });
  });

  it('turns off the harness OpenTelemetry metrics, which created custom metrics for every request', () => {
    template.hasResourceProperties('AWS::BedrockAgentCore::Harness', {
      EnvironmentVariables: Match.objectLike({ OTEL_METRICS_EXPORTER: 'none' }),
    });
  });

  it("keeps the AgentCore runtimes' logs for 90 days, and only the Strands one's without a harness", () => {
    const groups = (t: Template) => Object.values(t.findResources('Custom::LogRetention'))
      .filter(r => JSON.stringify(r.Properties.LogGroupName).includes('/aws/bedrock-agentcore/runtimes/'));
    expect(groups(template).map(r => r.Properties.RetentionInDays)).toEqual([90, 90]);
    expect(JSON.stringify(groups(template))).toContain('ManagedAgentHarness');
    expect(groups(build({ managedAgentRuntime: false }))).toHaveLength(1);
  });

  it('runs the harness on the public network with agentcoreInVpc false or serviceNetwork public', () => {
    for (const t of [build({ agentcoreInVpc: false }), build({ serviceNetwork: 'public' })]) {
      t.hasResourceProperties('AWS::BedrockAgentCore::Harness', {
        Environment: { AgentCoreRuntimeEnvironment: Match.objectLike({
          NetworkConfiguration: { NetworkMode: 'PUBLIC' },
        }) },
      });
    }
  });

  it.each(['accelerator-agent-dispatcher', 'accelerator-pipeline-executor'])(
    '%s can sign the caller assertion with the key, named by its alias', (fn) => {
      expect(fnEnv(template, fn).CALLER_ASSERTION_KEY).toBe('alias/accelerator-caller-assertion');
      const fns = template.findResources('AWS::Lambda::Function', { Properties: { FunctionName: fn } });
      const roleId = (Object.values(fns)[0].Properties.Role as { 'Fn::GetAtt': string[] })['Fn::GetAtt'][0];
      const statements = Object.values(template.findResources('AWS::IAM::Policy'))
        .filter(p => JSON.stringify(p.Properties.Roles).includes(roleId))
        .flatMap(p => p.Properties.PolicyDocument.Statement as { Action: string | string[] }[]);
      expect(statements.flatMap(s => ([] as string[]).concat(s.Action))).toContain('kms:Sign');
    });

  it('lets agent-dispatcher stop sessions through the harness, not its runtime', () => {
    const statements = Object.values(template.findResources('AWS::IAM::Policy'))
      .flatMap(p => p.Properties.PolicyDocument.Statement as { Sid?: string; Resource: unknown }[]);
    const stop = statements.find(s => s.Sid === 'ManagedAgentStopSession');
    expect(stop).toBeDefined();
    const resource = JSON.stringify(stop!.Resource);
    expect(resource).toMatch(/ManagedAgentHarness[^"]*","Arn"/);
    expect(resource).toContain('/runtime-endpoint/*');
    expect(resource).not.toContain('AgentRuntimeArn');
  });

  it('gives agent-dispatcher the harness and the limits', () => {
    const env = fnEnv(template, 'accelerator-agent-dispatcher');
    expect(env.MANAGED_AGENT_HARNESS_ARN).toBeDefined();
    expect(env.MANAGED_AGENT_RUNTIME_ARN).toBeUndefined();
    expect(env.MANAGED_AGENT_MAX_ITERATIONS).toBe('10');
    expect(env.MANAGED_AGENT_TIMEOUT_SECONDS).toBe('300');
    expect(JSON.stringify(template.findResources('AWS::IAM::Policy'))).toContain('bedrock-agentcore:InvokeHarness');
    expect(JSON.stringify(template.findResources('AWS::IAM::Policy'))).toContain('bedrock-agentcore:StopRuntimeSession');
  });

  it('tells the registry the runtime is deployed, and the pipeline where agent-dispatcher is', () => {
    expect(fnEnv(template, 'accelerator-use-case-registry').MANAGED_AGENT_RUNTIME).toBe('true');
    expect(fnEnv(template, 'accelerator-pipeline-executor').AGENT_DISPATCHER_FN).toBe('accelerator-agent-dispatcher');
  });

  it('leaves the harness out with managedAgentRuntime false', () => {
    const t = build({ managedAgentRuntime: false });
    t.resourceCountIs('AWS::BedrockAgentCore::Harness', 0);
    expect(fnEnv(t, 'accelerator-use-case-registry').MANAGED_AGENT_RUNTIME).toBe('false');
    expect(fnEnv(t, 'accelerator-agent-dispatcher').MANAGED_AGENT_HARNESS_ARN).toBeUndefined();
  });

  it('keeps idle Strands sessions for 15 minutes, set explicitly', () => {
    const idle = Object.values(build({}).findResources('AWS::BedrockAgentCore::Runtime'))
      .map(r => r.Properties.LifecycleConfiguration);
    expect(idle).toEqual([{ IdleRuntimeSessionTimeout: 900 }]);
  });

  it('limits how many documents are ingested at once', () => {
    const limits = (t: Template) => Object.values(t.findResources('AWS::Lambda::EventSourceMapping'))
      .map(r => r.Properties.ScalingConfig);
    expect(limits(build({}))).toEqual([{ MaximumConcurrency: 5 }]);
    expect(limits(build({ ingestionMaxConcurrency: 20 }))).toEqual([{ MaximumConcurrency: 20 }]);
  });

  it('reserves concurrency only for the router, and only when asked', () => {
    const reserved = (t: Template) => Object.values(t.findResources('AWS::Lambda::Function'))
      .filter(f => f.Properties.ReservedConcurrentExecutions !== undefined)
      .map(f => [f.Properties.FunctionName, f.Properties.ReservedConcurrentExecutions]);
    expect(reserved(build({}))).toEqual([]);
    expect(reserved(build({ routerReservedConcurrency: 50 }))).toEqual([['accelerator-runtime-router', 50]]);
  });

  it('lets pre-validation look for personal data only while its check is on', () => {
    const check = (t: Template) => [
      fnEnv(t, 'accelerator-pre-validation').ENABLE_HIGH_RISK_PII_CHECK,
      Object.values(t.findResources('AWS::IAM::Policy'))
        .filter(p => JSON.stringify(p.Properties.Roles).includes('PreValidationFn'))
        .some(p => JSON.stringify(p).includes('comprehend:DetectPiiEntities')),
    ];
    expect(check(build({}))).toEqual(['true', true]);
    // On even when the guardrail handles PII, as it does in the test config
    expect(check(build({ enableHighRiskPiiCheck: true }))).toEqual(['true', true]);
    expect(check(build({ enableHighRiskPiiCheck: false }))).toEqual(['false', false]);
  });

  it('passes the turn limit to the Strands container', () => {
    const limit = (t: Template) => Object.values(t.findResources('AWS::BedrockAgentCore::Runtime'))
      .map(r => r.Properties.EnvironmentVariables?.STRANDS_MAX_TURNS).filter(Boolean);
    expect(limit(build({}))).toEqual(['20']);
    expect(limit(build({ strandsMaxTurns: 7 }))).toEqual(['7']);
  });

  it('tells the registry whether the deployment reranks, for the use case defaults', () => {
    expect(fnEnv(build({}), 'accelerator-use-case-registry').RERANK_MODEL_ID).toBe('');
    expect(fnEnv(build({ rerankModelId: 'amazon.rerank-v1:0', rerankRegion: 'eu-central-1' }),
      'accelerator-use-case-registry').RERANK_MODEL_ID).toBe('amazon.rerank-v1:0');
  });

  it('tells the registry which rerank models use cases may choose', () => {
    expect(fnEnv(build({ rerankModelId: 'amazon.rerank-v1:0' }),
      'accelerator-use-case-registry').ALLOWED_RERANK_MODEL_IDS).toBe('[]');
    expect(fnEnv(build({ rerankModelId: 'amazon.rerank-v1:0', allowedRerankModelIds: ['amazon.rerank-v1:0'] }),
      'accelerator-use-case-registry').ALLOWED_RERANK_MODEL_IDS).toBe('["amazon.rerank-v1:0"]');
  });

  it('passes the deployment\'s limits to the harness and agent-dispatcher', () => {
    const t = build({ managedAgentMaxIterations: 5, managedAgentTimeoutSeconds: 120 });
    t.hasResourceProperties('AWS::BedrockAgentCore::Harness', { MaxIterations: 5, TimeoutSeconds: 120 });
    expect(fnEnv(t, 'accelerator-agent-dispatcher').MANAGED_AGENT_TIMEOUT_SECONDS).toBe('120');
  });

  const harnessPolicies = (t: Template) => JSON.stringify(Object.values(t.findResources('AWS::IAM::Policy'))
    .filter(p => JSON.stringify(p.Properties.Roles).includes('ManagedAgentHarnessRole')));

  it('lets the harness call the configured Gateway, and tells agent-dispatcher which it is', () => {
    const t = build({ agentcoreGatewayId: 'tools-abc123' });
    expect(harnessPolicies(t)).toContain('bedrock-agentcore:InvokeGateway');
    expect(harnessPolicies(t)).toContain('gateway/tools-abc123');
    expect(JSON.stringify(fnEnv(t, 'accelerator-agent-dispatcher').MANAGED_AGENT_GATEWAY_ARN))
      .toContain('gateway/tools-abc123');
  });

  it('gives the harness no Gateway without one', () => {
    expect(harnessPolicies(template)).not.toContain('InvokeGateway');
    expect(fnEnv(template, 'accelerator-agent-dispatcher').MANAGED_AGENT_GATEWAY_ARN).toBe('');
  });
});

describe('prompt routers (ADR-016)', () => {
  const fnEnv = (t: Template, name: string) =>
    Object.values(t.findResources('AWS::Lambda::Function', { Properties: { FunctionName: name } }))[0]
      .Properties.Environment.Variables;
  const routers = { nova: { defaultModelId: 'eu.amazon.nova-lite-v1:0', alternateModelId: 'eu.amazon.nova-pro-v1:0',
                            responseQualityDifference: 50 } };

  it('tells the Lambdas that resolve router names where the routers are, and lets them read it', () => {
    const t = build({ promptRouters: routers });
    for (const name of ['use-case-registry', 'runtime-simple-rag', 'runtime-router', 'pipeline-executor']) {
      expect(fnEnv(t, `accelerator-${name}`).PROMPT_ROUTERS_PARAMETER).toBe('/accelerator-prompt-routers');
    }
    t.hasResourceProperties('AWS::IAM::Policy', {
      PolicyDocument: { Statement: Match.arrayWith([Match.objectLike({
        Sid: 'ReadPromptRouters', Action: 'ssm:GetParameter',
        Resource: Match.stringLikeRegexp('parameter/accelerator-prompt-routers$'),
      })]) },
    });
  });

  it('sets nothing without routers', () => {
    expect(fnEnv(build(), 'accelerator-runtime-router').PROMPT_ROUTERS_PARAMETER).toBeUndefined();
  });
});
