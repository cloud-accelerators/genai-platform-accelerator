import * as cdk from 'aws-cdk-lib';
import * as cxapi from 'aws-cdk-lib/cx-api';
import { AcceleratorFoundationStack } from '../../lib/stacks/foundation';
import { mockConfig } from './mock-config';

export const ACCOUNT  = '123456789012';
export const REGION   = 'eu-west-1';
export const TEST_ENV: cdk.Environment = { account: ACCOUNT, region: REGION };
export const TEST_TAGS = { Environment: 'test', Owner: 'test' };

/**
 * A CDK app for the tests. The VPC comes from the config, so it needs no lookup context.
 *
 * Assets aren't copied into the app's output folder: the tests check templates,
 * and copying them left a temporary cdk.out folder per stack built, about 1 GB
 * a run with the sample documents' upload layer. Pass `stageAssets` for a test
 * that reads the copied files.
 */
export function createTestApp(options: { stageAssets?: boolean } = {}): cdk.App {
  return new cdk.App(options.stageAssets ? {} : { context: { [cxapi.DISABLE_ASSET_STAGING_CONTEXT]: true } });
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
