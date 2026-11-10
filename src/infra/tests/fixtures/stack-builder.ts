import * as cdk from 'aws-cdk-lib';
import { AcceleratorFoundationStack } from '../../lib/stacks/foundation';
import { mockConfig } from './mock-config';

export const ACCOUNT  = '123456789012';
export const REGION   = 'eu-west-1';
export const TEST_ENV: cdk.Environment = { account: ACCOUNT, region: REGION };
export const TEST_TAGS = { Environment: 'test', Owner: 'test' };

const VPC_CONTEXT_KEY =
  `vpc-provider:account=${ACCOUNT}:filter.vpc-id=${mockConfig.vpcId}` +
  `:region=${REGION}:returnAsymmetricSubnets=true`;

export function createTestApp(): cdk.App {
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
        subnets: mockConfig.privateSubnetIds!.map((subnetId, i) => ({
          subnetId,
          availabilityZone: mockConfig.availabilityZones![i],
          routeTableId: ['rtb-aaa111', 'rtb-bbb222'][i],
        })),
      },
    ],
  });
  return app;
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
