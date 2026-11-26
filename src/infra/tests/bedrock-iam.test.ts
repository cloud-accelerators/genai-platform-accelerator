import * as cdk from 'aws-cdk-lib';
import { bedrockModelResources } from '../lib/bedrock-iam';
import { TEST_ENV, createTestApp } from './fixtures/stack-builder';

const stack = new cdk.Stack(createTestApp(), 'Iam', { env: TEST_ENV });
const REGION = TEST_ENV.region;
const ACCOUNT = TEST_ENV.account;
const EMBEDDING = 'amazon.titan-embed-text-v2:0';

describe('bedrockModelResources', () => {
  it('allows any model without an allowed list', () => {
    for (const models of [undefined, { embeddingModelId: EMBEDDING }, { allowedModelIds: [], embeddingModelId: EMBEDDING }]) {
      expect(bedrockModelResources(stack, models)).toContain('arn:aws:bedrock:*::foundation-model/*');
    }
  });

  it('grants a profile and the model behind it in every Region', () => {
    const resources = bedrockModelResources(stack, {
      allowedModelIds: ['eu.anthropic.claude-sonnet-4-6'], embeddingModelId: EMBEDDING,
    });
    expect(resources).toEqual(expect.arrayContaining([
      `arn:aws:bedrock:${REGION}:${ACCOUNT}:inference-profile/eu.anthropic.claude-sonnet-4-6`,
      'arn:aws:bedrock:*::foundation-model/anthropic.claude-sonnet-4-6',
      'arn:aws:bedrock:::foundation-model/anthropic.claude-sonnet-4-6',
    ]));
  });

  it('grants an in-Region model directly, and always the embedding model', () => {
    const resources = bedrockModelResources(stack, {
      allowedModelIds: ['amazon.nova-pro-v1:0'], embeddingModelId: EMBEDDING,
    });
    expect(resources).toEqual(expect.arrayContaining([
      `arn:aws:bedrock:${REGION}::foundation-model/amazon.nova-pro-v1:0`,
      `arn:aws:bedrock:${REGION}::foundation-model/${EMBEDDING}`,
    ]));
  });

  it('grants an ARN as it is, such as a prompt router', () => {
    const router = `arn:aws:bedrock:${REGION}:${ACCOUNT}:prompt-router/r1`;
    expect(bedrockModelResources(stack, { allowedModelIds: [router], embeddingModelId: EMBEDDING })).toContain(router);
  });

  it('grants no wildcard with an allowed list', () => {
    const resources = bedrockModelResources(stack, {
      allowedModelIds: ['eu.anthropic.claude-sonnet-4-6', 'amazon.nova-pro-v1:0'], embeddingModelId: EMBEDDING,
    });
    expect(resources.some(r => r.endsWith('/*'))).toBe(false);
  });
});
