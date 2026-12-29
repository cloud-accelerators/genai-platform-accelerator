import * as fs from 'fs';
import * as path from 'path';
import * as cdk from 'aws-cdk-lib';
import * as lambda from 'aws-cdk-lib/aws-lambda';
import * as sfn from 'aws-cdk-lib/aws-stepfunctions';
import { Template, Match } from 'aws-cdk-lib/assertions';
import { ALARM_TRIAGE_POINTER, AcceleratorObservabilityStack } from '../lib/stacks/observability';
import { OrchestrationOutputs } from '../lib/stacks/orchestration';
import { mockConfig } from './fixtures/mock-config';
import { AcceleratorConfig } from '../lib/config';
import {
  createTestApp, buildFoundationStack,
  TEST_ENV, TEST_TAGS,
} from './fixtures/stack-builder';

// The observability stack only uses two fields from OrchestrationOutputs:
//   oo.runtimeRouterFn   — Lambda.metricErrors() / metricDuration() / metricInvocations()
//   oo.agentExecutionSfn — StateMachine.metricFailed() / metricStarted()
//
// Everything else (wsApiUrl, appConfigAppId, etc.) is unused in this stack.

function build(configOverrides: Partial<AcceleratorConfig> = {}): Template {
  const app = createTestApp();

  const foundation = buildFoundationStack(app, { ...mockConfig, ...configOverrides });

  // Minimal helper stack — provides the Lambda and SFN that observability metrics depend on.
  const orchHelperStack = new cdk.Stack(app, 'OrchHelper', { env: TEST_ENV });
  const mockRouterFn = new lambda.Function(orchHelperStack, 'RouterFn', {
    runtime:  lambda.Runtime.PYTHON_3_12,
    handler:  'index.handler',
    code:     lambda.Code.fromInline('def handler(e, c): pass'),
  });
  const mockSfn = new sfn.StateMachine(orchHelperStack, 'AgentSfn', {
    definitionBody: sfn.DefinitionBody.fromChainable(
      new sfn.Succeed(orchHelperStack, 'Done'),
    ),
    stateMachineName: 'accelerator-agent-execution',
  });

  const oo: OrchestrationOutputs = {
    runtimeRouterFn:   mockRouterFn,
    agentExecutionSfn: mockSfn,
    // Fields unused by AcceleratorObservabilityStack:
    semanticCacheFn:   {} as any,
    preValidationFn:   {} as any,
    circuitBreakerFn:  {} as any,
    hitlReviewApiFn:   {} as any,
    useCaseRegistryFn: {} as any,
    appConfigAppId:    'mock-app-id',
    appConfigEnvId:    'mock-env-id',
    albDnsName:        undefined,
    wsApiUrl:          'wss://mock.execute-api.eu-west-1.amazonaws.com/live',
    sharedEnv:         {},
  };

  const obsStack = new AcceleratorObservabilityStack(app, 'TestObservability', {
    config: { ...mockConfig, ...configOverrides },
    tags:   TEST_TAGS,
    env:    TEST_ENV,
    foundationOutputs:    foundation.outputs,
    securityOutputs:      { bedrockGuardrailId: 'gr-test' },
    orchestrationOutputs: oo,
  });

  return Template.fromStack(obsStack);
}

describe('AcceleratorObservabilityStack', () => {
  let template: Template;

  beforeAll(() => { template = build(); });
  // With the optional settings that add alarms, so the docs tests see every alarm
  let everyAlarm: Template | undefined;
  const withEveryAlarm = () =>
    (everyAlarm ??= build({ rerankModelId: 'amazon.rerank-v1:0', rerankRegion: 'eu-central-1' }));

  describe('SNS alert topic', () => {
    it('creates accelerator-alerts topic', () => {
      template.hasResourceProperties('AWS::SNS::Topic', {
        TopicName: 'accelerator-alerts',
      });
    });

    it('accelerator-alerts has email subscription for alarmEmailAddress', () => {
      template.hasResourceProperties('AWS::SNS::Subscription', {
        Protocol: 'email',
        Endpoint:  mockConfig.alarmEmailAddress,
      });
    });
  });

  describe('Alert topic policy', () => {
    const publishers = () => {
      const policies = Object.values(template.findResources('AWS::SNS::TopicPolicy'));
      expect(policies).toHaveLength(1);
      return policies[0].Properties.PolicyDocument.Statement as any[];
    };
    const statementFor = (service: string) => {
      const found = publishers().filter(s => s.Effect === 'Allow' && s.Principal?.Service === service);
      expect(found).toHaveLength(1);
      expect(found[0].Action).toBe('sns:Publish');
      return found[0];
    };

    it('refuses publishing without TLS', () => {
      const deny = publishers().filter(s => s.Effect === 'Deny');
      expect(deny).toEqual([expect.objectContaining({ Condition: { Bool: { 'aws:SecureTransport': 'false' } } })]);
    });

    it("lets only this deployment's CloudWatch alarms publish", () => {
      const { Condition: condition } = statementFor('cloudwatch.amazonaws.com');
      expect(condition.StringEquals['aws:SourceAccount']).toEqual(TEST_ENV.account);
      expect(JSON.stringify(condition.ArnLike['aws:SourceArn']))
        .toContain(`:cloudwatch:${TEST_ENV.region}:${TEST_ENV.account}:alarm:accelerator-*`);
    });

    it('lets only the Bedrock health rule publish through EventBridge', () => {
      const { Condition: condition } = statementFor('events.amazonaws.com');
      expect(condition.StringEquals['aws:SourceAccount']).toEqual(TEST_ENV.account);
      const rule = Object.keys(template.findResources('AWS::Events::Rule', {
        Properties: { Name: 'accelerator-bedrock-health' },
      }));
      expect(rule).toHaveLength(1);
      expect(condition.ArnEquals['aws:SourceArn']).toEqual({ 'Fn::GetAtt': [rule[0], 'Arn'] });
    });

    it('limits every service that may publish to this account and a source ARN', () => {
      const services = publishers().filter(s => s.Principal?.Service);
      expect(services.length).toBeGreaterThan(0);
      for (const { Condition: condition } of services) {
        expect(condition?.StringEquals?.['aws:SourceAccount']).toEqual(TEST_ENV.account);
        expect(condition?.ArnLike?.['aws:SourceArn'] ?? condition?.ArnEquals?.['aws:SourceArn']).toBeDefined();
      }
    });

    it('covers every alarm that emails the topic, by name', () => {
      const alarms = Object.values(template.findResources('AWS::CloudWatch::Alarm'))
        .filter(a => a.Properties.AlarmActions?.length);
      expect(alarms.length).toBeGreaterThan(0);
      for (const alarm of alarms) expect(alarm.Properties.AlarmName).toMatch(/^accelerator-/);
    });
  });

  describe('Evaluation Lambda', () => {
    it('creates accelerator-model-eval', () => {
      template.hasResourceProperties('AWS::Lambda::Function', {
        FunctionName: 'accelerator-model-eval',
      });
    });

    it('accelerator-model-eval has EVALUATION_MODE env var', () => {
      template.hasResourceProperties('AWS::Lambda::Function', {
        FunctionName: 'accelerator-model-eval',
        Environment: {
          Variables: Match.objectLike({ EVALUATION_MODE: 'ragas' }),
        },
      });
    });

    it('cannot start Bedrock evaluation jobs', () => {
      expect(JSON.stringify(template.findResources('AWS::IAM::Policy'))).not.toContain('EvaluationJob');
    });

    it('accelerator-model-eval has BEDROCK_MODEL_ID matching config', () => {
      template.hasResourceProperties('AWS::Lambda::Function', {
        FunctionName: 'accelerator-model-eval',
        Environment: {
          Variables: Match.objectLike({
            BEDROCK_MODEL_ID: mockConfig.bedrockModelId,
          }),
        },
      });
    });

    it('has the embedding model, which answer relevancy needs', () => {
      template.hasResourceProperties('AWS::Lambda::Function', {
        FunctionName: 'accelerator-model-eval',
        Environment: {
          Variables: Match.objectLike({ EMBEDDING_MODEL_ID: mockConfig.embeddingModelId }),
        },
      });
    });

    it('gets the thresholds and cost-budgets table it needs', () => {
      template.hasResourceProperties('AWS::Lambda::Function', {
        FunctionName: 'accelerator-model-eval',
        Environment: {
          Variables: Match.objectLike({
            EVAL_THRESHOLDS: JSON.stringify({
              faithfulness: 0.75, answer_relevancy: 0.45, context_precision: 0.65, context_recall: 0.65,
            }),
            COST_BUDGET_TABLE: Match.anyValue(),
          }),
        },
      });
    });

    it('can count model failures in the cost-budgets table, for the circuit breaker', () => {
      const statements = Object.values(template.findResources('AWS::IAM::Policy'))
        .filter((p: any) => JSON.stringify(p.Properties.Roles).includes('ModelEvalFn'))
        .flatMap((p: any) => p.Properties.PolicyDocument.Statement);
      expect(statements.some((s: any) => JSON.stringify(s.Action).includes('dynamodb:UpdateItem')
        && JSON.stringify(s.Resource).includes('CostBudget'))).toBe(true);
    });

    it('uses evaluationThresholds for its emails and alarms alike', () => {
      const t = build({ evaluationThresholds: { answerRelevancy: 0.3 } });
      t.hasResourceProperties('AWS::Lambda::Function', {
        FunctionName: 'accelerator-model-eval',
        Environment: { Variables: Match.objectLike({ EVAL_THRESHOLDS: Match.stringLikeRegexp('"answer_relevancy":0.3') }) },
      });
      t.hasResourceProperties('AWS::CloudWatch::Alarm', {
        AlarmName: 'accelerator-eval-answerrelevancy-degraded', Threshold: 0.3,
      });
      t.hasResourceProperties('AWS::CloudWatch::Alarm', {
        AlarmName: 'accelerator-eval-faithfulness-degraded', Threshold: 0.75,
      });
    });

    it('asks use cases with the settings the router gives them', () => {
      template.hasResourceProperties('AWS::Lambda::Function', {
        FunctionName: 'accelerator-model-eval',
        Environment: { Variables: Match.objectLike({
          RUNTIME_SIMPLE_RAG_FN: 'accelerator-runtime-simple-rag',
          CIRCUIT_BREAKER_FN: 'accelerator-circuit-breaker',
          USE_CASE_GUARDRAIL_ID: 'gr-test',
          RAG_TOP_K: Match.anyValue(), MAX_TOKENS: Match.anyValue(),
          FALLBACK_MODEL_ID: Match.anyValue(), JUDGE_FALLBACK_MODEL_ID: Match.anyValue(),
          ALLOWED_MODEL_IDS: Match.anyValue(), USE_CASE_REGISTRY_TABLE: Match.anyValue(),
        }) },
      });
    });

    it('no longer reads one dataset for the whole deployment, and puts no guardrail on its own calls', () => {
      const fn = Object.values(template.findResources('AWS::Lambda::Function'))
        .find((f: any) => f.Properties.FunctionName === 'accelerator-model-eval') as any;
      expect(fn.Properties.Environment.Variables.EVAL_DATASET_S3_KEY).toBeUndefined();
      // invoke_model would apply GUARDRAIL_ID to the judge's calls, which the role can't do
      expect(fn.Properties.Environment.Variables.GUARDRAIL_ID).toBeUndefined();
    });

    it('can invoke the simple-rag runtime, the circuit breaker and itself, by name', () => {
      const statement = Object.values(template.findResources('AWS::IAM::Policy'))
        .filter((p: any) => JSON.stringify(p.Properties.Roles).includes('ModelEvalFn'))
        .flatMap((p: any) => p.Properties.PolicyDocument.Statement)
        .find((s: any) => s.Sid === 'AskUseCasesAndReadFlags');
      const resources = JSON.stringify(statement.Resource);
      expect(statement.Action).toBe('lambda:InvokeFunction');
      for (const name of ['accelerator-runtime-simple-rag', 'accelerator-circuit-breaker', 'accelerator-model-eval']) {
        expect(resources).toContain(`function:${name}`);
      }
    });

    it('can save each run\'s result beside the dataset, and nothing else', () => {
      const puts = Object.values(template.findResources('AWS::IAM::Policy'))
        .filter((p: any) => JSON.stringify(p.Properties.Roles).includes('ModelEvalFn'))
        .flatMap((p: any) => p.Properties.PolicyDocument.Statement)
        .filter((s: any) => JSON.stringify(s.Action).includes('s3:PutObject'));
      expect(puts).toHaveLength(1);
      expect(JSON.stringify(puts[0].Resource)).toContain('/eval/*/last-result.json');
    });

    it("doesn't repeat a failed run, and alarms on it instead", () => {
      template.hasResourceProperties('AWS::Lambda::EventInvokeConfig', { MaximumRetryAttempts: 0 });
      template.hasResourceProperties('AWS::CloudWatch::Alarm', {
        AlarmName: 'accelerator-eval-errors', MetricName: 'Errors', Threshold: 1,
        AlarmActions: Match.anyValue(),
      });
    });

    it('can publish its scores, to the evaluation namespace only', () => {
      template.hasResourceProperties('AWS::IAM::Policy', {
        PolicyDocument: {
          Statement: Match.arrayWith([Match.objectLike({
            Sid: 'PublishEvaluationScores',
            Action: 'cloudwatch:PutMetricData',
            Condition: { StringEquals: { 'cloudwatch:namespace': 'GenAIAccelerator/Evaluation' } },
          })]),
        },
      });
    });
  });

  describe('EventBridge scheduled rule', () => {
    it('creates accelerator-nightly-model-eval rule', () => {
      template.hasResourceProperties('AWS::Events::Rule', {
        Name: 'accelerator-nightly-model-eval',
        ScheduleExpression: mockConfig.evaluationSchedule,
      });
    });
  });

  describe('Model lifecycle alerts', () => {
    const lifecycleFn = () => {
      const fns = template.findResources('AWS::Lambda::Function', {
        Properties: { FunctionName: 'accelerator-model-lifecycle' },
      });
      expect(Object.keys(fns)).toHaveLength(1);
      return Object.values(fns)[0];
    };

    it('gets every model setting, each from its own field', () => {
      const env = lifecycleFn().Properties.Environment.Variables;
      expect(env.BEDROCK_MODEL_ID).toBe(mockConfig.bedrockModelId);
      expect(env.JUDGE_MODEL_ID).toBe(mockConfig.judgeModelId);
      expect(env.FALLBACK_MODEL_ID).toBe(mockConfig.fallbackModelId);
      expect(env.JUDGE_FALLBACK_MODEL_ID).toBe(mockConfig.judgeFallbackModelId);
      // It reads the AppConfig flags, where models can change without a deploy
      expect(env.CIRCUIT_BREAKER_FN).toBe('accelerator-circuit-breaker');
      expect(env.ALLOWED_MODEL_IDS).toBe('[]');
      expect(env.EMBEDDING_MODEL_ID).toBe(mockConfig.embeddingModelId);
      // Bedrock's default parser needs no model
      expect(env.KNOWLEDGE_BASE_PARSING_MODEL_ID).toBe('');
      expect(env.USE_CASE_REGISTRY_TABLE).toBeDefined();
      expect(env.ALERT_TOPIC_ARN).toBeDefined();
    });

    it("checks the Knowledge Base's parsing model when it is set", () => {
      const t = build({ vectorStoreBackend: 'bedrock-kb', knowledgeBaseParsingModelId: 'eu.amazon.nova-lite-v1:0' });
      const fn = Object.values(t.findResources('AWS::Lambda::Function'))
        .find((f: any) => f.Properties.Environment?.Variables?.KNOWLEDGE_BASE_PARSING_MODEL_ID !== undefined) as any;
      expect(fn.Properties.Environment.Variables.KNOWLEDGE_BASE_PARSING_MODEL_ID).toBe('eu.amazon.nova-lite-v1:0');
    });

    const knowledgeBaseAccess = (t: Template) => Object.values(t.findResources('AWS::IAM::Policy'))
      .filter(p => JSON.stringify(p.Properties.Roles).includes('ModelLifecycleFn'))
      .flatMap(p => p.Properties.PolicyDocument.Statement as any[])
      .filter(s => [s.Action].flat().includes('bedrock:GetKnowledgeBase'));
    const knowledgeBaseEnv = (t: Template) => {
      const fns = t.findResources('AWS::Lambda::Function', { Properties: { FunctionName: 'accelerator-model-lifecycle' } });
      const env = Object.values(fns)[0].Properties.Environment.Variables;
      return [env.BEDROCK_KB_ID, env.JUDGE_KB_ID];
    };
    const ownKnowledgeBase: Partial<AcceleratorConfig> =
      { bedrockKnowledgeBaseId: 'KB123', bedrockKnowledgeBaseDataSourceId: 'DS123', enableBedrockKnowledgeBase: true };

    it('can look up no Knowledge Base when the deployment has none', () => {
      expect(knowledgeBaseEnv(template)).toEqual(['', '']);
      expect(knowledgeBaseAccess(template)).toEqual([]);
    });

    it("can look up the deployment's Knowledge Base, and no other", () => {
      const t = build(ownKnowledgeBase);
      expect(knowledgeBaseEnv(t)).toEqual(['KB123', '']);
      const statements = knowledgeBaseAccess(t);
      expect(statements).toHaveLength(1);
      expect(statements[0].Action).toBe('bedrock:GetKnowledgeBase');
      expect(JSON.stringify(statements[0].Resource)).toMatch(/:knowledge-base\/KB123"/);
      expect(JSON.stringify(statements[0].Resource)).not.toContain('*');
    });

    it("can look up the judge's Knowledge Base only when the judge searches it", () => {
      const judged = build({ ...ownKnowledgeBase, judgeGroundingSource: 'bedrock-kb', judgeKnowledgeBaseId: 'JKB1' });
      expect(knowledgeBaseEnv(judged)).toEqual(['KB123', 'JKB1']);
      expect(knowledgeBaseAccess(judged)[0].Resource).toHaveLength(2);
      expect(knowledgeBaseEnv(build({ judgeKnowledgeBaseId: 'JKB1' }))).toEqual(['', '']);
    });

    it('uses fallbackModelId when it is set', () => {
      const t = build({ fallbackModelId: 'eu.anthropic.claude-haiku-4-5-20251001-v1:0' });
      t.hasResourceProperties('AWS::Lambda::Function', {
        FunctionName: 'accelerator-model-lifecycle',
        Environment: { Variables: Match.objectLike({ FALLBACK_MODEL_ID: 'eu.anthropic.claude-haiku-4-5-20251001-v1:0' }) },
      });
    });

    it('runs daily', () => {
      template.hasResourceProperties('AWS::Events::Rule', {
        Name: 'accelerator-model-lifecycle',
        ScheduleExpression: 'cron(0 7 * * ? *)',
      });
    });

    it('can read the lifecycle, the registry and publish to the alert topic, and nothing more', () => {
      const policies = JSON.stringify(Object.values(template.findResources('AWS::IAM::Policy'))
        .filter(p => JSON.stringify(p.Properties.Roles).includes('ModelLifecycleFn'))
        .map(p => p.Properties.PolicyDocument.Statement));
      expect(policies).toContain('bedrock:GetFoundationModel');
      expect(policies).toContain('bedrock:GetInferenceProfile');
      expect(policies).toContain('bedrock:GetPromptRouter');
      expect(policies).toContain('sns:Publish');
      expect(policies).toContain('dynamodb:Scan');
      expect(policies).not.toContain('bedrock:InvokeModel');
      expect(policies).not.toContain('dynamodb:PutItem');
    });

    it('alarms on the first day a model is retiring, and when the check fails', () => {
      template.hasResourceProperties('AWS::CloudWatch::Alarm', {
        AlarmName: 'accelerator-models-retiring',
        MetricName: 'ModelsRetiring',
        Dimensions: [{ Name: 'service', Value: 'accelerator' }],
        Threshold: 1,
        Period: 3600,
        AlarmActions: Match.anyValue(),
      });
      template.hasResourceProperties('AWS::CloudWatch::Alarm', {
        AlarmName: 'accelerator-model-lifecycle-errors',
        MetricName: 'Errors',
        AlarmActions: Match.anyValue(),
      });
    });

    it('sends AWS Health events about Bedrock to the alert topic', () => {
      template.hasResourceProperties('AWS::Events::Rule', {
        Name: 'accelerator-bedrock-health',
        EventPattern: { source: ['aws.health'], detail: { service: ['BEDROCK'] } },
        Targets: Match.arrayWith([Match.objectLike({ Arn: Match.anyValue() })]),
      });
      template.hasResourceProperties('AWS::SNS::TopicPolicy', {
        PolicyDocument: Match.objectLike({
          Statement: Match.arrayWith([Match.objectLike({
            Principal: { Service: 'events.amazonaws.com' }, Action: 'sns:Publish',
          })]),
        }),
      });
    });
  });

  describe('Reranking', () => {
    it('alarms on rerank failures only when the deployment reranks', () => {
      const alarm = { AlarmName: 'accelerator-rerank-failures', MetricName: 'RerankFailures' };
      expect(Object.keys(template.findResources('AWS::CloudWatch::Alarm', { Properties: alarm }))).toHaveLength(0);
      withEveryAlarm().hasResourceProperties('AWS::CloudWatch::Alarm', {
        ...alarm, Threshold: 3, Period: 900, AlarmActions: Match.anyValue(),
      });
    });

    it('checks the rerank model in its own Region every day', () => {
      const env = Object.values(withEveryAlarm().findResources('AWS::Lambda::Function', {
        Properties: { FunctionName: 'accelerator-model-lifecycle' },
      }))[0].Properties.Environment.Variables;
      expect([env.RERANK_MODEL_ID, env.RERANK_REGION]).toEqual(['amazon.rerank-v1:0', 'eu-central-1']);
      expect(env.ALLOWED_RERANK_MODEL_IDS).toBe('[]');
    });
  });

  describe('Alarms and metrics guide', () => {
    it('lists every alarm the stack creates', () => {
      const guide = fs.readFileSync(path.join(__dirname, '../../../docs/guides/alarms-and-metrics.md'), 'utf8');
      const names = Object.values(withEveryAlarm().findResources('AWS::CloudWatch::Alarm'))
        .map(a => String(a.Properties.AlarmName).replace(/^accelerator-/, '<appName>-'));
      expect(names.length).toBeGreaterThan(0);
      expect(names.filter(n => !guide.includes(`\`${n}\``))).toEqual([]);
    });
  });

  describe('Alarm triage runbook', () => {
    const runbookPath = path.join(__dirname, '../../../docs/runbooks/alarm-triage.md');

    it('ends every alarm description with a pointer to it', () => {
      expect(fs.existsSync(runbookPath)).toBe(true);
      const alarms = Object.values(withEveryAlarm().findResources('AWS::CloudWatch::Alarm'));
      expect(alarms.filter(a => !String(a.Properties.AlarmDescription).endsWith(ALARM_TRIAGE_POINTER))
        .map(a => a.Properties.AlarmName)).toEqual([]);
    });

    it('has an entry for every alarm the stack creates', () => {
      const runbook = fs.readFileSync(runbookPath, 'utf8');
      const names = Object.values(withEveryAlarm().findResources('AWS::CloudWatch::Alarm'))
        .map(a => String(a.Properties.AlarmName).replace(/^accelerator-/, '<appName>-'))
        .map(n => n.replace(/^<appName>-eval-(faithfulness|answerrelevancy|contextprecision|contextrecall)-degraded$/,
          '<appName>-eval-<metric>-degraded'));
      expect([...new Set(names)].filter(n => !runbook.includes(`\`${n}\``))).toEqual([]);
    });
  });

  describe('CloudWatch dashboard', () => {
    it('creates the accelerator-platform-health CloudWatch dashboard', () => {
      template.hasResourceProperties('AWS::CloudWatch::Dashboard', {
        DashboardName: 'accelerator-platform-health',
      });
    });
  });

  describe('CloudWatch alarms', () => {
    // Powertools adds service=<POWERTOOLS_SERVICE_NAME> to every metric, and an
    // alarm only sees a series whose dimensions match its own exactly
    const service = [{ Name: 'service', Value: 'accelerator' }];

    it.each([
      ['accelerator-high-hitl-rate',        'HitlEscalationCount', 10],
      ['accelerator-high-judge-fail-rate',  'JudgeFailCount',      5],
      ['accelerator-prompt-resolve-failed', 'PromptResolveFailed', 1],
      ['accelerator-budget-blocked-high',   'BudgetBlocked',       10],
      ['accelerator-budget-table-errors',   'BudgetTableErrors',   1],
      ['accelerator-agent-runs-failed',     'AsyncAgentFailed',    1],
      ['accelerator-caller-assertion-not-signed', 'CallerAssertionNotSigned', 1],
      ['accelerator-pii-scrub-failed',      'PiiScrubFailed',      1],
      ['accelerator-cache-entries-skipped', 'CacheEntriesSkipped', 1],
      ['accelerator-guardrail-interventions-high', 'GuardrailIntervened', 10],
    ])('%s watches %s on the service dimension', (alarmName, metricName, threshold) => {
      template.hasResourceProperties('AWS::CloudWatch::Alarm', {
        AlarmName:  alarmName,
        Threshold:  threshold,
        MetricName: metricName,
        Namespace:  'GenAIAccelerator',
        Dimensions: service,
      });
    });

    it('alarms on server errors from any of the API\'s Lambdas, not just router crashes', () => {
      template.hasResourceProperties('AWS::CloudWatch::Alarm', {
        AlarmName:  'accelerator-api-5xx',
        Namespace:  'AWS/ApiGateway',
        MetricName: '5XXError',
        Dimensions: [{ Name: 'ApiName', Value: 'accelerator-api' }],
        Statistic:  'Sum',
        Threshold:  5,
        AlarmActions: Match.anyValue(),
      });
    });

    it('alarms on human reviews that fail or time out', () => {
      template.hasResourceProperties('AWS::CloudWatch::Alarm', {
        AlarmName:  'accelerator-hitl-workflow-failed',
        Namespace:  'AWS/States',
        MetricName: 'ExecutionsFailed',
        Dimensions: [{ Name: 'StateMachineArn', Value: Match.anyValue() }],
        Threshold:  1,
        AlarmActions: Match.anyValue(),
      });
      const [alarm] = Object.values(template.findResources('AWS::CloudWatch::Alarm', {
        Properties: { AlarmName: 'accelerator-hitl-workflow-failed' } }));
      expect(JSON.stringify(alarm.Properties.Dimensions)).toContain(':stateMachine:accelerator-hitl-workflow');
    });

    it.each(['ingestion-dlq', 'feedback-dlq', 'use-case-history-dlq'])('alarms while the %s dead-letter queue holds a message', (queue) => {
      template.hasResourceProperties('AWS::CloudWatch::Alarm', {
        AlarmName:  `accelerator-${queue}-messages`,
        Namespace:  'AWS/SQS',
        MetricName: 'ApproximateNumberOfMessagesVisible',
        Dimensions: [{ Name: 'QueueName', Value: `accelerator-${queue}` }],
        Statistic:  'Maximum',
        Threshold:  1,
        ComparisonOperator: 'GreaterThanOrEqualToThreshold',
        AlarmActions: Match.anyValue(),
      });
    });

    it('no alarm has a 1-day period, so each recovers by itself', () => {
      const periods = Object.values(template.findResources('AWS::CloudWatch::Alarm'))
        .map(a => [a.Properties.AlarmName, a.Properties.Period]);
      expect(periods.filter(([, period]) => period > 3600)).toEqual([]);
    });

    it('creates accelerator-agent-sfn-failed alarm', () => {
      template.hasResourceProperties('AWS::CloudWatch::Alarm', {
        AlarmName: 'accelerator-agent-sfn-failed',
        Threshold: 1,
      });
    });

    it.each([
      ['Faithfulness',     0.75],
      ['AnswerRelevancy',  0.45],
      ['ContextPrecision', 0.65],
      ['ContextRecall',    0.65],
    ])('the %s evaluation alarm watches the lowest environment-wide score, on 0–1', (metricName, threshold) => {
      template.hasResourceProperties('AWS::CloudWatch::Alarm', {
        AlarmName:          `accelerator-eval-${metricName.toLowerCase()}-degraded`,
        Namespace:          'GenAIAccelerator/Evaluation',
        MetricName:         metricName,
        Dimensions:         [{ Name: 'Environment', Value: 'test' }],
        Statistic:          'Minimum',
        Threshold:          threshold,
        ComparisonOperator: 'LessThanThreshold',
        TreatMissingData:   'notBreaching',
      });
    });

    it('evaluation Lambda publishes the Environment the alarms watch', () => {
      template.hasResourceProperties('AWS::Lambda::Function', {
        FunctionName: 'accelerator-model-eval',
        Environment: { Variables: Match.objectLike({ ENVIRONMENT: 'test' }) },
      });
    });

    it.each([
      ['score-drop',       'ScoreDrop',           0.1],
      ['failed-questions', 'FailedQuestionRatio', 0.2],
    ])('the %s evaluation alarm watches the worst environment-wide value', (name, metricName, threshold) => {
      template.hasResourceProperties('AWS::CloudWatch::Alarm', {
        AlarmName:          `accelerator-eval-${name}`,
        Namespace:          'GenAIAccelerator/Evaluation',
        MetricName:         metricName,
        Dimensions:         [{ Name: 'Environment', Value: 'test' }],
        Statistic:          'Maximum',
        Threshold:          threshold,
        ComparisonOperator: 'GreaterThanOrEqualToThreshold',
        TreatMissingData:   'notBreaching',
      });
    });

    it('evaluation Lambda emails at the limits the drop and failed-question alarms use', () => {
      template.hasResourceProperties('AWS::Lambda::Function', {
        FunctionName: 'accelerator-model-eval',
        Environment: { Variables: Match.objectLike({
          EVAL_SCORE_DROP_LIMIT: '0.1', EVAL_FAILED_QUESTION_LIMIT: '0.2' }) },
      });
    });
  });

  describe('CloudWatch dashboard metrics', () => {
    it('SEARCH widgets list the service dimension in their schema', () => {
      const [dashboard] = Object.values(template.findResources('AWS::CloudWatch::Dashboard'));
      const body = JSON.stringify(dashboard.Properties.DashboardBody);
      expect(body).toContain('{GenAIAccelerator,UseCaseId,service}');
      expect(body).not.toContain('{GenAIAccelerator,UseCaseId}');
    });

    it('counts guardrail interventions per caller from both Lambdas that log them', () => {
      const [dashboard] = Object.values(template.findResources('AWS::CloudWatch::Dashboard'));
      const body = JSON.stringify(dashboard.Properties.DashboardBody);
      expect(body).toContain("SOURCE '/aws/lambda/accelerator-runtime-router' | SOURCE '/aws/lambda/accelerator-async-postprocessor'");
      expect(body).toContain('guardrail_intervened');
      expect(body).toContain('by user_id');
    });

    it('shows how many use cases have no golden dataset, and evaluation scores per use case', () => {
      const [dashboard] = Object.values(template.findResources('AWS::CloudWatch::Dashboard'));
      const body = JSON.stringify(dashboard.Properties.DashboardBody);
      expect(body).toContain('UseCasesWithoutGoldenDataset');
      expect(body).toContain('EvaluationRunsStarted');
      expect(body).toContain('{GenAIAccelerator/Evaluation,Environment,UseCaseId}');
    });
  });

  describe('prompt routers (ADR-016)', () => {
    it('alarms when a use case is answered with another model than its own', () => {
      template.hasResourceProperties('AWS::CloudWatch::Alarm', {
        AlarmName: 'accelerator-use-case-model-not-allowed',
        MetricName: 'UseCaseModelNotAllowed',
        Dimensions: [{ Name: 'service', Value: 'accelerator' }],
        Threshold: 1,
      });
    });

    it("shows each router's calls by model only when routers are defined", () => {
      const body = (t: Template) => JSON.stringify(
        Object.values(t.findResources('AWS::CloudWatch::Dashboard'))[0].Properties.DashboardBody);
      expect(body(template)).not.toContain('PromptRouterCalls');
      const routed = build({ promptRouters: { nova: {
        defaultModelId: 'eu.amazon.nova-lite-v1:0', alternateModelId: 'eu.amazon.nova-pro-v1:0', responseQualityDifference: 50 } } });
      expect(body(routed)).toContain('{GenAIAccelerator,InvokedModel,PromptRouter,service}');
    });
  });
});
