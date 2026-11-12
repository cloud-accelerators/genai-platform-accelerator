import * as fs from 'fs';
import * as path from 'path';
import { appName, checkGatewaySettings, checkNoQuotedBooleans, evaluationThresholds, serviceNetwork, stackTags } from '../lib/config';
import { lambdaNetwork } from '../lib/lambda-network';
import * as cdk from 'aws-cdk-lib';
import * as ec2 from 'aws-cdk-lib/aws-ec2';

describe('appName', () => {
  it('defaults to genai-accelerator', () => {
    expect(appName({})).toBe('genai-accelerator');
  });

  it.each(['ab', 'genai', 'acme-genai-2', 'a'.repeat(20)])('accepts %s', (name) => {
    expect(appName({ appName: name })).toBe(name);
  });

  it.each(['', 'a', 'GenAI', '2genai', 'genai-', 'genai_acc', 'gen ai', 'a'.repeat(21)])(
    'refuses "%s"', (name) => {
      expect(() => appName({ appName: name })).toThrow(/appName must be 2–20 characters/);
    });
});

describe('stackTags', () => {
  it('defaults Project to appName and adds Environment', () => {
    expect(stackTags({ appName: 'genai-sandbox', tags: { Owner: 'me' } }, 'dev'))
      .toEqual({ Project: 'genai-sandbox', Owner: 'me', Environment: 'dev' });
  });

  it('keeps a Project set in tags', () => {
    expect(stackTags({ tags: { Project: 'customer-x' } }, 'dev').Project).toBe('customer-x');
  });

  it('always takes Environment from the deploy environment', () => {
    expect(stackTags({ tags: { Environment: 'prod' } }, 'dev').Environment).toBe('dev');
  });

  it('works without a tags block', () => {
    expect(stackTags({} as never, 'dev')).toEqual({ Project: 'genai-accelerator', Environment: 'dev' });
  });
});

describe('serviceNetwork', () => {
  const base = { vpcId: 'vpc-1', networkMode: 'regional-waf', vectorStoreBackend: 's3vectors' } as const;

  it('defaults to vpc', () => {
    expect(serviceNetwork(base)).toBe('vpc');
  });

  it('needs vpcId with vpc', () => {
    expect(() => serviceNetwork({ ...base, vpcId: undefined })).toThrow(/vpcId is required/);
  });

  it('allows public with regional-waf and no vpcId', () => {
    expect(serviceNetwork({ ...base, serviceNetwork: 'public', vpcId: undefined })).toBe('public');
  });

  it.each(['private', 'private-alb-waf'] as const)('refuses public with networkMode %s', (networkMode) => {
    expect(() => serviceNetwork({ ...base, serviceNetwork: 'public', networkMode }))
      .toThrow(/needs networkMode "regional-waf"/);
  });

  it('refuses public with the opensearch backend', () => {
    expect(() => serviceNetwork({ ...base, serviceNetwork: 'public', vectorStoreBackend: 'opensearch' }))
      .toThrow(/can't use vectorStoreBackend "opensearch"/);
  });

  it('refuses agentcoreInVpc true with public, which has no VPC', () => {
    expect(() => serviceNetwork({ ...base, serviceNetwork: 'public', agentcoreInVpc: true }))
      .toThrow(/agentcoreInVpc can't be true/);
  });

  it('allows agentcoreInVpc false with public, and either value with vpc', () => {
    expect(serviceNetwork({ ...base, serviceNetwork: 'public', agentcoreInVpc: false })).toBe('public');
    expect(serviceNetwork({ ...base, agentcoreInVpc: false })).toBe('vpc');
  });

  it('refuses an unknown value', () => {
    expect(() => serviceNetwork({ ...base, serviceNetwork: 'none' as never })).toThrow(/must be "vpc" or "public"/);
  });
});

describe('lambdaNetwork', () => {
  const stack = new cdk.Stack();
  const vpc = new ec2.Vpc(stack, 'Vpc');
  const sg = new ec2.SecurityGroup(stack, 'Sg', { vpc });

  it('is empty without a VPC', () => {
    expect(lambdaNetwork()).toEqual({});
  });

  it('places the Lambda in the private subnets with the security group', () => {
    expect(lambdaNetwork(vpc, sg)).toEqual({
      vpc, vpcSubnets: { subnetType: ec2.SubnetType.PRIVATE_WITH_EGRESS }, securityGroups: [sg],
    });
  });

  it('refuses a VPC without a security group', () => {
    expect(() => lambdaNetwork(vpc)).toThrow(/both the VPC and the security group/);
  });
});

describe('checkNoQuotedBooleans', () => {
  it('refuses a true/false setting written as text, naming it', () => {
    expect(() => checkNoQuotedBooleans({ agentcoreInVpc: 'false' }))
      .toThrow(/agentcoreInVpc is the text "false", not false/);
  });

  it('checks nested settings too', () => {
    expect(() => checkNoQuotedBooleans({ guardrail: { enableGrounding: 'TRUE' } }))
      .toThrow(/guardrail.enableGrounding is the text "TRUE"/);
  });

  it('accepts real true and false, other text, and _comment fields', () => {
    expect(() => checkNoQuotedBooleans({
      agentcoreInVpc: false, enablePiiScrubbing: true, appName: 'genai', tags: { Owner: 'me' },
      _agentcoreInVpc_comment: 'set false to keep the agent off the VPC',
    })).not.toThrow();
  });

  it('accepts the example config', () => {
    const example = JSON.parse(fs.readFileSync(path.join(__dirname, '../config/env.example.json'), 'utf-8'));
    expect(() => checkNoQuotedBooleans(example)).not.toThrow();
  });
});

describe('evaluationThresholds', () => {
  it('fills in the defaults, with answer relevancy at 0.45', () => {
    expect(evaluationThresholds({})).toEqual({
      faithfulness: 0.75, answerRelevancy: 0.45, contextPrecision: 0.65, contextRecall: 0.65,
    });
  });

  it('keeps the defaults for metrics left out', () => {
    expect(evaluationThresholds({ evaluationThresholds: { answerRelevancy: 0.5 } }))
      .toEqual({ faithfulness: 0.75, answerRelevancy: 0.5, contextPrecision: 0.65, contextRecall: 0.65 });
  });

  it('refuses an unknown metric, such as a snake_case name', () => {
    expect(() => evaluationThresholds({ evaluationThresholds: { answer_relevancy: 0.5 } as any }))
      .toThrow(/unknown metric "answer_relevancy"/);
  });

  it.each([-0.1, 1.5, '0.5'])('refuses %p, which is not a number from 0 to 1', (value) => {
    expect(() => evaluationThresholds({ evaluationThresholds: { faithfulness: value as any } }))
      .toThrow(/must be a number from 0 to 1/);
  });
});

describe('checkGatewaySettings', () => {
  it('accepts either Gateway setting, or neither', () => {
    expect(() => checkGatewaySettings({})).not.toThrow();
    expect(() => checkGatewaySettings({ exampleGateway: true })).not.toThrow();
    expect(() => checkGatewaySettings({ agentcoreGatewayId: 'tools-abc123' })).not.toThrow();
  });

  it('refuses both', () => {
    expect(() => checkGatewaySettings({ exampleGateway: true, agentcoreGatewayId: 'tools-abc123' }))
      .toThrow(/not both/);
  });
});
