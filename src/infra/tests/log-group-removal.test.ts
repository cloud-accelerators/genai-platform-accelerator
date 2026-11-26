import * as cdk from 'aws-cdk-lib';
import * as lambda from 'aws-cdk-lib/aws-lambda';
import * as logs from 'aws-cdk-lib/aws-logs';
import { Template } from 'aws-cdk-lib/assertions';
import { AcceleratorFunction } from '../lib/constructs/accelerator-function';
import { LogGroupRemovalPolicy } from '../lib/log-group-removal';
import { TEST_ENV, createTestApp } from './fixtures/stack-builder';

// One AcceleratorFunction log group plus a plain log group that asks for the
// opposite policy, so the test shows the aspect wins for both.
function build(retain: boolean): Template {
  const app = createTestApp();
  const stack = new cdk.Stack(app, 'LogGroupRemovalTest', { env: TEST_ENV });
  new AcceleratorFunction(stack, 'Fn', {
    functionName: 'accelerator-test-fn',
    runtime: lambda.Runtime.PYTHON_3_12,
    handler: 'index.handler',
    code: lambda.Code.fromInline('def handler(event, context):\n    return {}'),
    logGroupRetention: logs.RetentionDays.ONE_WEEK,
  });
  new logs.LogGroup(stack, 'Other', {
    logGroupName: '/accelerator/test-other',
    removalPolicy: retain ? cdk.RemovalPolicy.DESTROY : cdk.RemovalPolicy.RETAIN,
  });
  cdk.Aspects.of(app).add(new LogGroupRemovalPolicy(retain));
  return Template.fromStack(stack);
}

describe('LogGroupRemovalPolicy', () => {
  test.each([
    [false, 'Delete'],
    [true, 'Retain'],
  ])('retainLogsOnDelete=%s sets every log group to %s', (retain, policy) => {
    const groups = Object.values(build(retain).findResources('AWS::Logs::LogGroup'));
    expect(groups).toHaveLength(2);
    for (const group of groups) {
      expect(group.DeletionPolicy).toBe(policy);
      expect(group.UpdateReplacePolicy).toBe(policy);
    }
  });
});
