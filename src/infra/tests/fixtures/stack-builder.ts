import * as cdk from 'aws-cdk-lib';
import { AcceleratorFoundationStack } from '../../lib/stacks/foundation';
import { mockConfig } from './mock-config';

export const ACCOUNT  = '123456789012';
export const REGION   = 'eu-west-1';
export const TEST_ENV: cdk.Environment = { account: ACCOUNT, region: REGION };
export const TEST_TAGS = { Environment: 'test', Owner: 'test' };

/** A CDK app for the tests. The VPC comes from the config, so it needs no lookup context. */
export function createTestApp(): cdk.App {
  return new cdk.App();
}

export function buildFoundationStack(
  app: cdk.App,
  config: typeof mockConfig = mockConfig,
): AcceleratorFoundationStack {
  return new AcceleratorFoundationStack(app, 'TestFoundation', {
    config,
    tags: TEST_TAGS,
    env: TEST_ENV,
  });
}
