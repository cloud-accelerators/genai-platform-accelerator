import * as ec2 from "aws-cdk-lib/aws-ec2";

/** The VPC settings of a Lambda function; empty when it runs outside a VPC. */
export interface LambdaNetworkProps {
  vpc?: ec2.IVpc;
  vpcSubnets?: ec2.SubnetSelection;
  securityGroups?: ec2.ISecurityGroup[];
}

/**
 * Lambda VPC settings for the deployment's `serviceNetwork` (ADR-021): the
 * private subnets and shared security group with `vpc`, nothing with `public`,
 * where Foundation creates neither.
 */
export function lambdaNetwork(vpc?: ec2.IVpc, securityGroup?: ec2.ISecurityGroup): LambdaNetworkProps {
  if (!vpc && !securityGroup) return {};
  if (!vpc || !securityGroup) throw new Error("lambdaNetwork needs both the VPC and the security group, or neither");
  return {
    vpc,
    vpcSubnets: { subnetType: ec2.SubnetType.PRIVATE_WITH_EGRESS },
    securityGroups: [securityGroup],
  };
}
