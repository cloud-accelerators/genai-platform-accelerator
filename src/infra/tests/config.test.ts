import * as fs from 'fs';
import * as path from 'path';
import { accessSettings, appName, capacitySettings, checkAccessSettings, checkAllowedModels, checkConfig, checkEmbeddingModel, checkEvaluationMode, checkKnowledgeBaseParsing, checkModelGeography, checkModelsSet, checkGatewaySettings, checkNoQuotedBooleans, mcpHeaderSecrets, checkRemovedSettings, checkSettingMaximums, wafThreatRulesEnabled, evaluationThresholds, isProduction, kmsEncryptionKey, loadConfig, logRetentionDays, managedAgentSettings, rerankSettings, rerankWarnings, resolveRegion, serviceNetwork, stackTags, strandsMaxTurns } from '../lib/config';
import { lambdaNetwork } from '../lib/lambda-network';
import * as cdk from 'aws-cdk-lib';
import * as ec2 from 'aws-cdk-lib/aws-ec2';


/** env.example.json with its model placeholders filled in, as a deployer would, checked as loadConfig checks it. */
function exampleConfig(region: string) {
  const raw = JSON.parse(fs.readFileSync(path.join(__dirname, '../config/env.example.json'), 'utf-8'));
  const model = 'eu.anthropic.claude-sonnet-4-6';
  return checkConfig({ ...raw, bedrockModelId: model, fallbackModelId: model, judgeModelId: model,
    judgeFallbackModelId: model, allowedModelIds: [model] }, region);
}
describe('region', () => {
  it("uses the config file's region over the AWS setup's", () => {
    expect(resolveRegion('eu-west-1', 'eu-west-2')).toBe('eu-west-1');
  });

  it("falls back to the AWS setup's when the config file leaves it out", () => {
    expect(resolveRegion(undefined, 'eu-west-2')).toBe('eu-west-2');
  });

  it('fails clearly when neither sets one', () => {
    expect(() => resolveRegion(undefined, undefined)).toThrow(/No Region set/);
  });

  it('leaves the example config to the AWS setup', () => {
    expect(exampleConfig('eu-west-3').region).toBe('eu-west-3');
  });
});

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

describe('checkEmbeddingModel', () => {
  it.each(['amazon.titan-embed-text-v2:0', 'amazon.titan-embed-text-v1', 'cohere.embed-english-v3',
    'cohere.embed-multilingual-v3'])('accepts %s', (model) => {
    expect(() => checkEmbeddingModel({ embeddingModelId: model })).not.toThrow();
  });

  it('refuses a model the platform cannot call, listing the ones it can', () => {
    expect(() => checkEmbeddingModel({ embeddingModelId: 'cohere.embed-v4:0' }))
      .toThrow(/cohere\.embed-v4:0 isn't supported; use one of amazon\.titan-embed-text-v2:0/);
  });
});

describe('isProduction', () => {
  it('is false only when deploymentType is dev', () => {
    expect(isProduction({ deploymentType: 'dev' })).toBe(false);
    expect(isProduction({ deploymentType: 'prod' })).toBe(true);
    expect(isProduction({})).toBe(true);
  });

  it.each(['production', 'test', 'Dev', '', null, true])('refuses %j, even with the setting it decides set', (value) => {
    const deploymentType = value as unknown as 'dev';
    const error = 'deploymentType must be "dev" or "prod"';
    expect(() => isProduction({ deploymentType })).toThrow(error);
    expect(() => wafThreatRulesEnabled({ deploymentType, enableWafThreatRules: true })).toThrow(error);
  });

  it('is prod in the example config', () => {
    expect(exampleConfig('eu-west-1').deploymentType).toBe('prod');
  });
});

describe('logRetentionDays', () => {
  it('is 90 unless set to another period CloudWatch offers', () => {
    expect(logRetentionDays({})).toBe(90);
    expect(logRetentionDays({ logRetentionDays: 365 })).toBe(365);
  });

  // 9999 is CDK's value for never expiring
  it.each([0, 100, -1, 9999, '90', null])('refuses %j', (value) => {
    expect(() => logRetentionDays({ logRetentionDays: value as unknown as number }))
      .toThrow(/logRetentionDays must be one of 1, 3, 5, 7, 14, 30, 60, 90, .*3653\. Got/);
  });
});

describe('kmsEncryptionKey', () => {
  const region = 'eu-west-1';
  const keyArn = 'arn:aws:kms:eu-west-1:111122223333:key/1234abcd-12ab-34cd-56ef-1234567890ab';

  it('is aws-managed unless set', () => {
    expect(kmsEncryptionKey({ region })).toEqual({ kind: 'aws-managed' });
    expect(kmsEncryptionKey({ region, kmsEncryptionKey: 'aws-managed' })).toEqual({ kind: 'aws-managed' });
  });

  it('creates a key, or uses an existing one in the Region, from another account too', () => {
    expect(kmsEncryptionKey({ region, kmsEncryptionKey: 'create' })).toEqual({ kind: 'create' });
    expect(kmsEncryptionKey({ region, kmsEncryptionKey: keyArn })).toEqual({ kind: 'existing', keyArn });
    const multiRegion = 'arn:aws:kms:eu-west-1:111122223333:key/mrk-1234abcd12ab34cd56ef1234567890ab';
    expect(kmsEncryptionKey({ region, kmsEncryptionKey: multiRegion })).toEqual({ kind: 'existing', keyArn: multiRegion });
  });

  it.each(['managed', 'Create', '', 'alias/my-key', '1234abcd-12ab-34cd-56ef-1234567890ab', true, 1])('refuses %j', (value) => {
    expect(() => kmsEncryptionKey({ region, kmsEncryptionKey: value as unknown as string }))
      .toThrow(/kmsEncryptionKey must be "aws-managed", "create" or the ARN of a KMS key/);
  });

  it("refuses an alias's ARN, which some services don't accept", () => {
    expect(() => kmsEncryptionKey({ region, kmsEncryptionKey: 'arn:aws:kms:eu-west-1:111122223333:alias/data' }))
      .toThrow(/a key's ARN, not an alias's/);
  });

  it('refuses a key in another Region', () => {
    expect(() => kmsEncryptionKey({ region, kmsEncryptionKey: keyArn.replace('eu-west-1', 'eu-west-2') }))
      .toThrow(/a key in the deployment's Region, eu-west-1.*Got a key in eu-west-2/);
  });
});

describe('wafThreatRulesEnabled', () => {
  it('is always on in production, and off in dev unless turned on', () => {
    expect(wafThreatRulesEnabled({ deploymentType: 'prod' })).toBe(true);
    expect(wafThreatRulesEnabled({})).toBe(true);
    expect(wafThreatRulesEnabled({ deploymentType: 'prod', enableWafThreatRules: true })).toBe(true);
    expect(wafThreatRulesEnabled({ deploymentType: 'dev' })).toBe(false);
    expect(wafThreatRulesEnabled({ deploymentType: 'dev', enableWafThreatRules: true })).toBe(true);
    expect(wafThreatRulesEnabled({ deploymentType: 'dev', enableWafThreatRules: false })).toBe(false);
  });

  it.each(['prod', undefined] as const)('refuses false with deploymentType %s', (deploymentType) => {
    expect(() => wafThreatRulesEnabled({ deploymentType, enableWafThreatRules: false }))
      .toThrow('unless deploymentType is "dev"');
  });

  it('refuses a value that is neither true nor false', () => {
    expect(() => wafThreatRulesEnabled({ deploymentType: 'dev', enableWafThreatRules: 'true' as unknown as boolean }))
      .toThrow('true or false');
  });
});

describe('checkRemovedSettings', () => {
  it('refuses goldenDatasetS3Key, saying where datasets go now', () => {
    expect(() => checkRemovedSettings({ goldenDatasetS3Key: 'eval/golden-dataset.jsonl' }))
      .toThrow(/goldenDatasetS3Key was removed.*eval\/<useCaseId>\/golden-dataset\.jsonl/);
  });

  it('refuses useCases, saying use cases are registered at runtime', () => {
    expect(() => checkRemovedSettings({ useCases: [] }))
      .toThrow(/useCases was removed.*POST \/registry/);
  });

  it('refuses exampleGateway, pointing to the ExampleTools stack and agentcoreGatewayId', () => {
    expect(() => checkRemovedSettings({ exampleGateway: true }))
      .toThrow(/exampleGateway was removed.*ExampleTools.*agentcoreGatewayId/);
  });

  it('refuses frontendUrls, pointing to the ExampleFrontends stack and an app client per UI', () => {
    expect(() => checkRemovedSettings({ frontendUrls: ['http://localhost:5173/'] }))
      .toThrow(/frontendUrls was removed.*app client.*ExampleFrontends/);
  });

  it.each([true, false])('refuses enableStreaming: %s, saying to set it on each use case', (value) => {
    expect(() => checkRemovedSettings({ enableStreaming: value }))
      .toThrow(/enableStreaming was removed.*Delete the setting.*set enableStreaming on the use case/);
  });

  it.each([true, false, null])('refuses guardrail.enableGrounding: %s, though it is inside a section', (value) => {
    expect(() => checkRemovedSettings({ guardrail: { deniedTopics: [], enableGrounding: value } }))
      .toThrow(/guardrail\.enableGrounding was removed.*ADR-026.*Delete the setting/);
  });

  it.each([{}, null, 'text'])('copes with a guardrail section of %j', (guardrail) => {
    expect(() => checkRemovedSettings({ guardrail })).not.toThrow();
  });

  it('accepts a config without removed settings', () => {
    expect(() => checkRemovedSettings({ evaluationMode: 'ragas' })).not.toThrow();
  });
});

describe('checkEvaluationMode', () => {
  it.each(['bedrock', 'both'])('refuses the removed mode %s, saying why and what to use instead', (evaluationMode) => {
    expect(() => checkEvaluationMode({ evaluationMode }))
      .toThrow(new RegExp(`"${evaluationMode}" was removed.*didn't test the use case.*"ragas".*"disabled"`));
  });

  it('refuses an unknown mode, which would otherwise run as ragas', () => {
    expect(() => checkEvaluationMode({ evaluationMode: 'off' })).toThrow(/must be "ragas" or "disabled". Got "off"/);
  });

  it.each(['ragas', 'disabled', undefined])('accepts %s', (evaluationMode) => {
    expect(() => checkEvaluationMode({ evaluationMode })).not.toThrow();
  });
});

describe('checkAllowedModels', () => {
  const models = { bedrockModelId: 'main', judgeModelId: 'judge', fallbackModelId: 'main', judgeFallbackModelId: 'judge' };

  it('allows any model when unset', () => {
    expect(() => checkAllowedModels(models)).not.toThrow();
  });

  it("accepts a list with the deployment's own models", () => {
    expect(() => checkAllowedModels({ ...models, allowedModelIds: ['main', 'judge', 'other'] })).not.toThrow();
  });

  it("refuses a list that leaves out one of the deployment's own models, naming it", () => {
    expect(() => checkAllowedModels({ ...models, judgeFallbackModelId: 'judge-backup', allowedModelIds: ['main', 'judge'] }))
      .toThrow(/missing judge-backup \(judgeFallbackModelId\)/);
  });

  it.each([[[]], [['main', '']], ['main']])('refuses %p', (allowed) => {
    expect(() => checkAllowedModels({ ...models, allowedModelIds: allowed as unknown as string[] }))
      .toThrow(/non-empty list/);
  });
});

describe('checkModelGeography', () => {
  const eu = {
    region: 'eu-west-1',
    bedrockModelId: 'eu.anthropic.claude-sonnet-4-6',
    judgeModelId: 'eu.anthropic.claude-haiku-4-5-20251001-v1:0',
  };

  it("accepts the example's eu. profiles in an EU Region", () => {
    expect(() => checkModelGeography(eu)).not.toThrow();
  });

  it('accepts global. profiles, plain model IDs and ARNs anywhere', () => {
    expect(() => checkModelGeography({ region: 'us-east-1', bedrockModelId: 'global.anthropic.claude-sonnet-4-6',
      judgeModelId: 'amazon.nova-lite-v1:0',
      allowedModelIds: ['global.anthropic.claude-sonnet-4-6', 'amazon.nova-lite-v1:0',
        'arn:aws:bedrock:us-east-1:123456789012:application-inference-profile/abc', 'prompt-router:saver'] }))
      .not.toThrow();
  });

  it.each([
    ['us-east-1', 'us.anthropic.claude-sonnet-4-6'],
    ['us-gov-west-1', 'us-gov.anthropic.claude-sonnet-4-6'],
    ['ap-southeast-2', 'apac.anthropic.claude-sonnet-4-6'],
    ['ap-southeast-2', 'au.anthropic.claude-sonnet-4-6'],
    ['ap-northeast-1', 'jp.anthropic.claude-sonnet-4-6'],
  ])("accepts in %s the Region's own geography, %s", (region, id) => {
    expect(() => checkModelGeography({ region, bedrockModelId: id, judgeModelId: id })).not.toThrow();
  });

  it('refuses eu. profiles outside the EU, naming every field and the prefixes to use', () => {
    expect(() => checkModelGeography({ ...eu, region: 'us-east-1' }))
      .toThrow(/eu\.anthropic\.claude-sonnet-4-6 \(bedrockModelId\), eu\.anthropic\.claude-haiku-4-5-20251001-v1:0 \(judgeModelId\)\. Change each prefix to one of us\., global\./);
  });

  it('refuses a us. profile in a GovCloud Region', () => {
    expect(() => checkModelGeography({ region: 'us-gov-west-1', bedrockModelId: 'us.anthropic.claude-sonnet-4-6',
      judgeModelId: 'us-gov.anthropic.claude-sonnet-4-6' })).toThrow(/us\.anthropic\.claude-sonnet-4-6 \(bedrockModelId\)\./);
  });

  it('checks the fallbacks, the allowed list, prompt routers and the parsing model', () => {
    const us = 'us.amazon.nova-lite-v1:0';
    expect(() => checkModelGeography({ ...eu, fallbackModelId: us, judgeFallbackModelId: us, allowedModelIds: [us],
      knowledgeBaseParsingModelId: us,
      promptRouters: { saver: { defaultModelId: us, alternateModelId: 'eu.amazon.nova-pro-v1:0', fallbackModelId: us } } }))
      .toThrow(new RegExp(['fallbackModelId', 'judgeFallbackModelId', 'knowledgeBaseParsingModelId', 'allowedModelIds',
        'promptRouters\\.saver\\.defaultModelId', 'promptRouters\\.saver\\.fallbackModelId'].map((f) => `\\(${f}\\)`).join('.*')));
  });

  it("doesn't check a Region outside the geographies it knows", () => {
    expect(() => checkModelGeography({ ...eu, region: 'ca-central-1' })).not.toThrow();
  });

  it('runs when the config is loaded', () => {
    expect(() => exampleConfig('us-east-1')).toThrow(/inference profiles for another geography/);
  });
});

describe('checkKnowledgeBaseParsing', () => {
  const kb = { vectorStoreBackend: 'bedrock-kb' as const };
  const model = 'eu.anthropic.claude-haiku-4-5-20251001-v1:0';

  it("keeps Bedrock's default parser when unset", () => {
    expect(() => checkKnowledgeBaseParsing(kb)).not.toThrow();
  });

  it('accepts a model for the Knowledge Base the stack creates, on either switch', () => {
    expect(() => checkKnowledgeBaseParsing({ ...kb, knowledgeBaseParsingModelId: model })).not.toThrow();
    expect(() => checkKnowledgeBaseParsing({ vectorStoreBackend: 's3vectors', enableBedrockKnowledgeBase: true,
      knowledgeBaseParsingModelId: model, allowedModelIds: [model] })).not.toThrow();
  });

  it.each(['', '  ', 'prompt-router:saver'])('refuses %p', (id) => {
    expect(() => checkKnowledgeBaseParsing({ ...kb, knowledgeBaseParsingModelId: id }))
      .toThrow(/must be a model or inference profile ID/);
  });

  it('refuses it with a Knowledge Base of your own', () => {
    expect(() => checkKnowledgeBaseParsing({ ...kb, bedrockKnowledgeBaseId: 'KB1', knowledgeBaseParsingModelId: model }))
      .toThrow(/set the parser on your Knowledge Base's data source/);
  });

  it('refuses it without a Knowledge Base', () => {
    expect(() => checkKnowledgeBaseParsing({ vectorStoreBackend: 's3vectors', knowledgeBaseParsingModelId: model }))
      .toThrow(/needs a Knowledge Base/);
  });

  it('refuses a model the allowed list leaves out', () => {
    expect(() => checkKnowledgeBaseParsing({ ...kb, knowledgeBaseParsingModelId: model, allowedModelIds: ['other'] }))
      .toThrow(/allowedModelIds must include knowledgeBaseParsingModelId/);
  });
});

describe('checkModelsSet', () => {
  const models = { bedrockModelId: 'main', fallbackModelId: 'backup', judgeModelId: 'judge', judgeFallbackModelId: 'judge-backup' };

  it('accepts all four models', () => {
    expect(() => checkModelsSet(models)).not.toThrow();
  });

  it.each(['bedrockModelId', 'fallbackModelId', 'judgeModelId', 'judgeFallbackModelId'] as const)(
    'refuses a config without %s, since no model is chosen for you', (name) => {
      const { [name]: _left, ...rest } = models;
      expect(() => checkModelsSet(rest)).toThrow(new RegExp(`${name} is missing`));
    });

  it('names every missing model at once', () => {
    expect(() => checkModelsSet({ bedrockModelId: 'main', judgeModelId: ' ' }))
      .toThrow(/fallbackModelId is missing; judgeModelId is missing; judgeFallbackModelId is missing/);
  });

  it('refuses env.example.json as it is, naming the four models to choose', () => {
    expect(() => loadConfig('example', 'eu-west-1')).toThrow(new RegExp(
      ['bedrockModelId', 'fallbackModelId', 'judgeModelId', 'judgeFallbackModelId']
        .map((name) => `${name} isn't a model ID`).join('.*')));
  });

  it("refuses the example's placeholder and anything that isn't a model ID", () => {
    expect(() => checkModelsSet({ ...models, bedrockModelId: '<choose a model>' }))
      .toThrow(/bedrockModelId isn't a model ID/);
    expect(() => checkModelsSet({ ...models, judgeModelId: 42 })).toThrow(/judgeModelId isn't a model ID/);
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
  const base: Parameters<typeof serviceNetwork>[0] & { availabilityZones: string[]; privateSubnetRouteTableIds: string[] } = {
    vpcId: 'vpc-1', vpcCidrBlock: '10.0.0.0/16',
    privateSubnetIds: ['subnet-a', 'subnet-b'], availabilityZones: ['eu-west-1a', 'eu-west-1b'],
    privateSubnetRouteTableIds: ['rtb-a', 'rtb-b'],
    serviceNetwork: 'vpc', networkMode: 'regional-waf', vectorStoreBackend: 's3vectors',
  };

  it('defaults to public, needing no VPC settings', () => {
    expect(serviceNetwork({ networkMode: 'regional-waf', vectorStoreBackend: 's3vectors' })).toBe('public');
  });

  it.each(['private', 'private-alb-waf'] as const)('says to set vpc when networkMode %s leaves it unset', (networkMode) => {
    expect(() => serviceNetwork({ networkMode, vectorStoreBackend: 's3vectors' }))
      .toThrow(/the default, needs networkMode "regional-waf".*Set serviceNetwork to "vpc"/);
  });

  it('says to set vpc when the opensearch backend leaves it unset', () => {
    expect(() => serviceNetwork({ networkMode: 'regional-waf', vectorStoreBackend: 'opensearch' }))
      .toThrow(/Set serviceNetwork to "vpc"/);
  });

  it('needs vpcId with vpc', () => {
    expect(() => serviceNetwork({ ...base, vpcId: undefined })).toThrow(/vpcId is required/);
  });

  it.each([undefined, '10.0.0.0', 'ten'])('needs a CIDR block with vpc (%s)', (vpcCidrBlock) => {
    expect(() => serviceNetwork({ ...base, vpcCidrBlock })).toThrow(/vpcCidrBlock is required/);
  });

  it('needs at least two subnets with vpc', () => {
    expect(() => serviceNetwork({
      ...base, privateSubnetIds: ['subnet-a'], availabilityZones: ['eu-west-1a'],
      privateSubnetRouteTableIds: ['rtb-a'],
    })).toThrow(/at least two privateSubnetIds/);
  });

  it.each(['availabilityZones', 'privateSubnetRouteTableIds'] as const)(
    'needs one %s entry for each subnet', (field) => {
      expect(() => serviceNetwork({ ...base, [field]: [base[field][0]] }))
        .toThrow(new RegExp(`${field} needs one entry for each of the 2 privateSubnetIds`));
      expect(() => serviceNetwork({ ...base, [field]: undefined })).toThrow(new RegExp(field));
    });

  it('needs the subnets in two Availability Zones', () => {
    expect(() => serviceNetwork({ ...base, availabilityZones: ['eu-west-1a', 'eu-west-1a'] }))
      .toThrow(/at least two different Availability Zones/);
  });

  it('allows public with regional-waf and no VPC settings', () => {
    expect(serviceNetwork({
      serviceNetwork: 'public', networkMode: 'regional-waf', vectorStoreBackend: 's3vectors',
    })).toBe('public');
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
    expect(() => checkNoQuotedBooleans({ guardrail: { nestedSetting: 'TRUE' } }))
      .toThrow(/guardrail.nestedSetting is the text "TRUE"/);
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
  it('accepts no MCP servers', () => {
    expect(() => checkGatewaySettings({})).not.toThrow();
  });

  // Use cases name MCP servers in allowedTools ("mcp:<name>"), so names must tell them apart
  it('refuses two MCP servers with the same name, or one without a name', () => {
    const server = (name: string) => ({ name, url: `https://${name || 'x'}.example.com/sse` });
    expect(() => checkGatewaySettings({ mcpServers: [server('jira'), server('wiki')] })).not.toThrow();
    expect(() => checkGatewaySettings({ mcpServers: [server('jira'), server('jira')] })).toThrow(/named "jira"/);
    expect(() => checkGatewaySettings({ mcpServers: [server('')] })).toThrow(/needs a name/);
  });

  const one = (extra: object) => ({ mcpServers: [{ name: 'rates', url: 'https://rates.example.com/mcp', ...extra }] as any });

  it('accepts either transport, and refuses another', () => {
    expect(() => checkGatewaySettings(one({ transport: 'streamable-http' }))).not.toThrow();
    expect(() => checkGatewaySettings(one({ transport: 'sse' }))).not.toThrow();
    expect(() => checkGatewaySettings(one({ transport: 'websocket' }))).toThrow(/use one of streamable-http, sse/);
  });

  it('refuses a server without an http(s) url', () => {
    expect(() => checkGatewaySettings(one({ url: '' }))).toThrow(/needs a url/);
    expect(() => checkGatewaySettings(one({ url: 'rates.example.com' }))).toThrow(/needs a url/);
  });

  it('accepts text and secret headers, and refuses ${ENV_VAR}, which the container could never expand', () => {
    expect(() => checkGatewaySettings(one({ headers: { 'x-team': 'finance', 'x-api-key': { secret: 'k' } } })))
      .not.toThrow();
    expect(() => checkGatewaySettings(one({ headers: { Authorization: '${API_KEY}' } })))
      .toThrow(/Secrets Manager secret/);
    expect(() => checkGatewaySettings(one({ headers: { 'x-api-key': { secret: '' } } }))).toThrow(/must be text or/);
    expect(() => checkGatewaySettings(one({ headers: { 'x-api-key': { name: 'k' } } }))).toThrow(/must be text or/);
  });
});

describe('mcpHeaderSecrets', () => {
  it('lists each secret named in any server\'s headers once', () => {
    expect(mcpHeaderSecrets({})).toEqual([]);
    expect(mcpHeaderSecrets({ mcpServers: [
      { name: 'a', url: 'https://a/mcp', headers: { 'x-api-key': { secret: 'k1' }, 'x-team': 'x' } },
      { name: 'b', url: 'https://b/mcp', headers: { 'x-api-key': { secret: 'k1' }, 'x-other': { secret: 'k2' } } },
    ] })).toEqual(['k1', 'k2']);
  });
});

describe('accessSettings', () => {
  it('defaults to admins and reviewers, no platform gate, the groups claim and no principals', () => {
    expect(accessSettings({})).toEqual({
      adminGroups: ['admins'], reviewerGroups: ['reviewers'], userGroups: [],
      oidcGroupsClaim: 'groups', principalGroups: {},
    });
  });

  it('keeps settings that are given', () => {
    expect(accessSettings({ adminGroups: ['platform-admins'], oidcGroupsClaim: 'roles' }))
      .toMatchObject({ adminGroups: ['platform-admins'], reviewerGroups: ['reviewers'], oidcGroupsClaim: 'roles' });
  });
});

describe('checkAccessSettings', () => {
  it('accepts the defaults and the example config', () => {
    expect(() => checkAccessSettings({})).not.toThrow();
    const example = JSON.parse(fs.readFileSync(path.join(__dirname, '../config/env.example.json'), 'utf-8'));
    expect(() => checkAccessSettings(example)).not.toThrow();
  });

  it('refuses a deployment with no administrator or reviewer group', () => {
    expect(() => checkAccessSettings({ adminGroups: [] })).toThrow(/adminGroups must name at least one group/);
    expect(() => checkAccessSettings({ reviewerGroups: [] })).toThrow(/reviewerGroups must name at least one group/);
  });

  it('refuses * as a group name, which is reserved for open use cases', () => {
    expect(() => checkAccessSettings({ userGroups: ['*'] })).toThrow(/userGroups can't contain "\*"/);
    expect(() => checkAccessSettings({ principalGroups: { 'api-key:k1': ['*'] } })).toThrow(/principalGroups/);
  });

  it('refuses a group list that is not a list of names', () => {
    expect(() => checkAccessSettings({ adminGroups: 'admins' as unknown as string[] })).toThrow(/list of group names/);
    expect(() => checkAccessSettings({ reviewerGroups: [''] })).toThrow(/list of group names/);
  });

  it('refuses a principalGroups role ARN with a path, which would never match', () => {
    expect(() => checkAccessSettings({
      principalGroups: { 'arn:aws:iam::111122223333:role/service-role/ci-deployer': ['admins'] },
    })).toThrow(/without the path/);
    expect(() => checkAccessSettings({
      principalGroups: { 'arn:aws:iam::111122223333:role/ci-deployer': ['admins'] },
    })).not.toThrow();
  });
});

describe('capacitySettings', () => {
  it('limits ingestion to 5 and reserves nothing for the router by default', () => {
    expect(capacitySettings({})).toEqual({ ingestionMaxConcurrency: 5, routerReservedConcurrency: undefined });
  });

  it('takes the deployment\'s values', () => {
    expect(capacitySettings({ ingestionMaxConcurrency: 1000, routerReservedConcurrency: 1 }))
      .toEqual({ ingestionMaxConcurrency: 1000, routerReservedConcurrency: 1 });
  });

  it.each([1, 1001, 2.5, '5', null])('refuses ingestionMaxConcurrency %p', (value) => {
    expect(() => capacitySettings({ ingestionMaxConcurrency: value as any }))
      .toThrow('ingestionMaxConcurrency must be a whole number from 2 to 1000');
  });

  it.each([0, -1, 10001, 2.5, '50', null])('refuses routerReservedConcurrency %p, as 0 would stop every question', (value) => {
    expect(() => capacitySettings({ routerReservedConcurrency: value as any }))
      .toThrow('routerReservedConcurrency must be a whole number from 1 to 10000');
  });
});

describe('checkSettingMaximums', () => {
  it('accepts values up to each maximum, and settings left out', () => {
    expect(() => checkSettingMaximums({})).not.toThrow();
    expect(() => checkSettingMaximums({ ragTopK: 50, maxTokens: 8192, maxConversationTurns: 50 })).not.toThrow();
  });

  it.each([
    ['ragTopK', 51, 50], ['maxTokens', 8193, 8192], ['maxConversationTurns', 51, 50],
    ['ragTopK', 0, 50], ['maxTokens', '2048', 8192],
  ])('refuses %s: %p', (name, value, maximum) => {
    expect(() => checkSettingMaximums({ [name]: value }))
      .toThrow(`${name} must be a whole number from 1 to ${maximum}`);
  });
});

describe('strandsMaxTurns', () => {
  it('defaults to 20, and takes the deployment\'s value', () => {
    expect(strandsMaxTurns({})).toBe(20);
    expect(strandsMaxTurns({ strandsMaxTurns: 100 })).toBe(100);
  });

  it.each([0, 101, 2.5, '20', null])('refuses %p', (value) => {
    expect(() => strandsMaxTurns({ strandsMaxTurns: value as any }))
      .toThrow(/strandsMaxTurns must be a whole number from 1 to 100/);
  });
});

describe('managedAgentSettings', () => {
  it('defaults to on, 10 tool rounds and 300 seconds', () => {
    expect(managedAgentSettings({})).toEqual({ enabled: true, maxIterations: 10, timeoutSeconds: 300 });
  });

  it('takes the deployment\'s values', () => {
    expect(managedAgentSettings({
      managedAgentRuntime: false, managedAgentMaxIterations: 50, managedAgentTimeoutSeconds: 330,
    })).toEqual({ enabled: false, maxIterations: 50, timeoutSeconds: 330 });
  });

  it.each([0, 51, 2.5, '10'])('refuses managedAgentMaxIterations %p', (value) => {
    expect(() => managedAgentSettings({ managedAgentMaxIterations: value as any }))
      .toThrow(/managedAgentMaxIterations must be a whole number from 1 to 50/);
  });

  it.each([29, 331, '300'])('refuses managedAgentTimeoutSeconds %p', (value) => {
    expect(() => managedAgentSettings({ managedAgentTimeoutSeconds: value as any }))
      .toThrow(/managedAgentTimeoutSeconds must be a whole number from 30 to 330/);
  });
});

describe('rerankSettings', () => {
  const region = 'eu-west-1';

  it('reranks nothing without a model', () => {
    expect(rerankSettings({ region })).toBeUndefined();
  });

  it("calls the model in the deployment's Region by default", () => {
    expect(rerankSettings({ region, rerankModelId: 'amazon.rerank-v1:0' }))
      .toEqual(expect.objectContaining({ modelId: 'amazon.rerank-v1:0', region: 'eu-west-1' }));
  });

  it('calls the model in rerankRegion when set', () => {
    expect(rerankSettings({ region, rerankModelId: 'cohere.rerank-v3-5:0', rerankRegion: 'eu-central-1' }))
      .toEqual(expect.objectContaining({ modelId: 'cohere.rerank-v3-5:0', region: 'eu-central-1' }));
  });

  it('lets use cases choose either known rerank model, and the deployment\'s, without a list', () => {
    expect(rerankSettings({ region, rerankModelId: 'acme.rerank-v9:0' })).toEqual(expect.objectContaining({
      allowedModelIds: [],
      choosableModelIds: ['amazon.rerank-v1:0', 'cohere.rerank-v3-5:0', 'acme.rerank-v9:0'],
    }));
  });

  it('lets use cases choose only the listed rerank models with allowedRerankModelIds', () => {
    const settings = rerankSettings({ region, rerankModelId: 'amazon.rerank-v1:0',
      allowedRerankModelIds: ['amazon.rerank-v1:0', 'amazon.rerank-v1:0'] });
    expect(settings?.allowedModelIds).toEqual(['amazon.rerank-v1:0']);
    expect(settings?.choosableModelIds).toEqual(['amazon.rerank-v1:0']);
  });

  it.each([
    ['an empty list', []],
    ['a string', 'amazon.rerank-v1:0'],
    ['an inference profile', ['amazon.rerank-v1:0', 'eu.cohere.rerank-v3-5:0']],
    ['an empty ID', ['amazon.rerank-v1:0', '']],
  ])('refuses %s as allowedRerankModelIds', (_, allowedRerankModelIds) => {
    expect(() => rerankSettings({ region, rerankModelId: 'amazon.rerank-v1:0',
      allowedRerankModelIds: allowedRerankModelIds as string[] }))
      .toThrow(/allowedRerankModelIds must be a non-empty list of rerank model IDs/);
  });

  it("refuses allowedRerankModelIds without the deployment's own model", () => {
    expect(() => rerankSettings({ region, rerankModelId: 'amazon.rerank-v1:0',
      allowedRerankModelIds: ['cohere.rerank-v3-5:0'] }))
      .toThrow(/allowedRerankModelIds must include the deployment's own rerankModelId \(amazon.rerank-v1:0\)/);
  });

  it('refuses allowedRerankModelIds without a model', () => {
    expect(() => rerankSettings({ region, allowedRerankModelIds: ['amazon.rerank-v1:0'] }))
      .toThrow(/allowedRerankModelIds has no effect without rerankModelId/);
  });

  it.each([
    ['an inference profile', 'eu.amazon.rerank-v1:0'],
    ['a prompt router', 'prompt-router:cheap'],
    ['an ARN', 'arn:aws:bedrock:eu-central-1::foundation-model/amazon.rerank-v1:0'],
    ['an empty string', ''],
    ['a number', 1],
  ])('refuses %s as the model', (_, rerankModelId) => {
    expect(() => rerankSettings({ region, rerankModelId: rerankModelId as string }))
      .toThrow(/rerankModelId must be a rerank model ID/);
  });

  it.each(['eu-central', 'Frankfurt', ''])('refuses %j as the Region', (rerankRegion) => {
    expect(() => rerankSettings({ region, rerankModelId: 'amazon.rerank-v1:0', rerankRegion }))
      .toThrow(/rerankRegion must be a Region name/);
  });

  it('refuses rerankRegion without a model', () => {
    expect(() => rerankSettings({ region, rerankRegion: 'eu-central-1' }))
      .toThrow(/rerankRegion has no effect without rerankModelId/);
  });

  it('warns only for a model it doesn\'t know', () => {
    expect(rerankWarnings({ rerankModelId: 'amazon.rerank-v1:0' })).toEqual([]);
    expect(rerankWarnings({})).toEqual([]);
    expect(rerankWarnings({ rerankModelId: 'acme.rerank-v9:0' })).toEqual([
      expect.stringContaining("acme.rerank-v9:0 isn't a rerank model the platform knows"),
    ]);
    expect(rerankWarnings({ rerankModelId: 'amazon.rerank-v1:0',
      allowedRerankModelIds: ['amazon.rerank-v1:0', 'acme.rerank-v9:0'] })).toEqual([
      expect.stringMatching(/^allowedRerankModelIds: acme.rerank-v9:0 isn't a rerank model/),
    ]);
  });
});
