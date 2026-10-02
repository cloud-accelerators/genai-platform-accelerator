import * as cdk from 'aws-cdk-lib';
import * as lambda from 'aws-cdk-lib/aws-lambda';
import * as sfn from 'aws-cdk-lib/aws-stepfunctions';
import { Template, Match } from 'aws-cdk-lib/assertions';
import { AcceleratorObservabilityStack } from '../lib/stacks/observability';
import { OrchestrationOutputs } from '../lib/stacks/orchestration';
import { mockConfig } from './fixtures/mock-config';
import {
  createTestApp, buildFoundationStack,
  TEST_ENV, TEST_TAGS,
} from './fixtures/stack-builder';

// The observability stack only uses two fields from OrchestrationOutputs:
//   oo.runtimeRouterFn   — Lambda.metricErrors() / metricDuration() / metricInvocations()
//   oo.agentExecutionSfn — StateMachine.metricFailed() / metricStarted()
//
// Everything else (wsApiUrl, appConfigAppId, etc.) is unused in this stack.

function build(): Template {
  const app = createTestApp();

  const foundation = buildFoundationStack(app);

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
    config: mockConfig,
    tags:   TEST_TAGS,
    env:    TEST_ENV,
    foundationOutputs:    foundation.outputs,
    orchestrationOutputs: oo,
  });

  return Template.fromStack(obsStack);
}

describe('AcceleratorObservabilityStack', () => {
  let template: Template;

  beforeAll(() => { template = build(); });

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
  });

  describe('EventBridge scheduled rule', () => {
    it('creates accelerator-nightly-model-eval rule', () => {
      template.hasResourceProperties('AWS::Events::Rule', {
        Name: 'accelerator-nightly-model-eval',
        ScheduleExpression: mockConfig.evaluationSchedule,
      });
    });
  });

  describe('CloudWatch dashboard', () => {
    it('creates accelerator-cfo-overview dashboard', () => {
      template.hasResourceProperties('AWS::CloudWatch::Dashboard', {
        DashboardName: 'accelerator-cfo-overview',
      });
    });
  });

  describe('CloudWatch alarms', () => {
    it('creates accelerator-high-hitl-rate alarm with threshold 10', () => {
      template.hasResourceProperties('AWS::CloudWatch::Alarm', {
        AlarmName:  'accelerator-high-hitl-rate',
        Threshold:  10,
        MetricName: 'HitlEscalationCount',
        Namespace:  'GenAIAccelerator',
      });
    });

    it('creates accelerator-high-judge-fail-rate alarm', () => {
      template.hasResourceProperties('AWS::CloudWatch::Alarm', {
        AlarmName: 'accelerator-high-judge-fail-rate',
        Threshold: 5,
      });
    });

    it('creates accelerator-agent-sfn-failed alarm', () => {
      template.hasResourceProperties('AWS::CloudWatch::Alarm', {
        AlarmName: 'accelerator-agent-sfn-failed',
        Threshold: 1,
      });
    });

    it('creates accelerator-budget-blocked-high alarm', () => {
      template.hasResourceProperties('AWS::CloudWatch::Alarm', {
        AlarmName: 'accelerator-budget-blocked-high',
        Threshold: 10,
      });
    });

    it('creates 4 RAG evaluation quality alarms', () => {
      const alarmNames = [
        'accelerator-eval-faithfulness-degraded',
        'accelerator-eval-answerrelevancy-degraded',
        'accelerator-eval-contextprecision-degraded',
        'accelerator-eval-contextrecall-degraded',
      ];
      for (const name of alarmNames) {
        template.hasResourceProperties('AWS::CloudWatch::Alarm', {
          AlarmName:           name,
          ComparisonOperator:  'LessThanThreshold',
          TreatMissingData:    'notBreaching',
        });
      }
    });
  });
});
