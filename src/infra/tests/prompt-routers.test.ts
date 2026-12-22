import * as cdk from 'aws-cdk-lib';
import { Annotations, Match, Template } from 'aws-cdk-lib/assertions';
import { bedrockModelResources } from '../lib/bedrock-iam';
import {
  AcceleratorConfig, checkPromptRouters, promptRouterWarnings, PromptRouterConfig, withRouterModels,
} from '../lib/config';
import { routerSettingsHash } from '../lib/prompt-routers';
import { mockConfig } from './fixtures/mock-config';
import { ACCOUNT, buildFoundationStack, createTestApp, REGION } from './fixtures/stack-builder';

const NOVA: PromptRouterConfig = {
  defaultModelId: 'eu.amazon.nova-lite-v1:0',
  alternateModelId: 'eu.amazon.nova-pro-v1:0',
  responseQualityDifference: 50,
};
const BYO_ARN = `arn:aws:bedrock:${REGION}:${ACCOUNT}:default-prompt-router/amazon.nova:1`;
const base = { region: REGION, bedrockModelId: 'main', judgeModelId: 'judge' };

function check(promptRouters: unknown, extra: Partial<AcceleratorConfig> = {}): () => void {
  return () => checkPromptRouters({ ...base, ...extra, promptRouters } as AcceleratorConfig);
}

describe('checkPromptRouters', () => {
  it('accepts no routers, a model pair and a router by arn', () => {
    expect(check(undefined)).not.toThrow();
    expect(check({ nova: NOVA, existing: { arn: BYO_ARN, fallbackModelId: 'main' } })).not.toThrow();
  });

  it('refuses more than three routers', () => {
    expect(check({ a: NOVA, b: NOVA, c: NOVA, d: NOVA })).toThrow(/at most 3/);
  });

  it.each(['Nova', 'nova_saver', '-nova', 'nova-', 'a'.repeat(21)])('refuses the name %s', (name) => {
    expect(check({ [name]: NOVA })).toThrow(/router name/);
  });

  it('refuses both or neither of a model pair and an arn', () => {
    expect(check({ nova: { ...NOVA, arn: BYO_ARN } })).toThrow(/not both/);
    expect(check({ nova: { fallbackModelId: 'main' } })).toThrow(/not neither/);
  });

  it('refuses a missing, repeated or cross-provider model', () => {
    expect(check({ nova: { ...NOVA, alternateModelId: undefined } })).toThrow(/alternateModelId is required/);
    expect(check({ nova: { ...NOVA, alternateModelId: NOVA.defaultModelId } })).toThrow(/must be different/);
    expect(check({ nova: { ...NOVA, alternateModelId: 'eu.anthropic.claude-3-haiku-20240307-v1:0' } }))
      .toThrow(/same provider.*amazon and anthropic/);
  });

  it('refuses a model given as an ARN', () => {
    expect(check({ nova: { ...NOVA, defaultModelId: 'arn:aws:bedrock:eu-west-1::foundation-model/amazon.nova-lite-v1:0' } }))
      .toThrow(/not an ARN/);
  });

  it('refuses the placeholders env.example.json has', () => {
    expect(check({ nova: { ...NOVA, defaultModelId: "<choose the router's default model>" } }))
      .toThrow(/defaultModelId isn't a model ID: replace the <choose/);
    expect(check({ existing: { arn: '<choose the ARN of an existing prompt router>' } }))
      .toThrow(/arn must be the ARN of a prompt router/);
  });

  // Bedrock takes a percentage in steps of 5: 0.5 is refused, as found on dev
  it.each([0.5, 52, -5, 105, '50', undefined])('refuses a responseQualityDifference of %p', (value) => {
    expect(check({ nova: { ...NOVA, responseQualityDifference: value } })).toThrow(/0 to 100 in steps of 5/);
  });

  it.each([0, 5, 50, 100])('accepts a responseQualityDifference of %p', (value) => {
    expect(check({ nova: { ...NOVA, responseQualityDifference: value } })).not.toThrow();
  });

  it('refuses an arn that is not a prompt router in the Region', () => {
    expect(check({ x: { arn: 'arn:aws:bedrock:us-east-1:123456789012:prompt-router/abc' } })).toThrow(/in eu-west-1/);
    expect(check({ x: { arn: 'arn:aws:bedrock:eu-west-1:123456789012:inference-profile/eu.x' } })).toThrow(/ARN of a prompt router/);
  });

  it('refuses an unknown setting, such as a typo', () => {
    expect(check({ nova: { ...NOVA, responseQualityDiference: 50 } })).toThrow(/unknown setting "responseQualityDiference"/);
  });

  it('refuses a router as a fallback', () => {
    expect(check({ nova: { ...NOVA, fallbackModelId: 'prompt-router:other' } })).toThrow(/can't be a router/);
  });

  it.each(['bedrockModelId', 'fallbackModelId', 'judgeModelId', 'judgeFallbackModelId'])(
    'refuses a router as %s, with or without promptRouters', (field) => {
      expect(check(undefined, { [field]: 'prompt-router:nova' })).toThrow(new RegExp(`${field} can't be a prompt router`));
      expect(check(undefined, { [field]: BYO_ARN })).toThrow(/can't be a prompt router/);
    });

  it('refuses a router listed in allowedModelIds, which adds it automatically', () => {
    expect(check(undefined, { allowedModelIds: ['main', BYO_ARN] })).toThrow(/define the router in promptRouters/);
  });
});

describe('promptRouterWarnings', () => {
  it('warns about a model not known to route, and a Region not known to offer routing', () => {
    const warnings = promptRouterWarnings({
      region: 'eu-west-2',
      promptRouters: { nova: { ...NOVA, alternateModelId: 'eu.amazon.nova-2-lite-v1:0' } },
    });
    expect(warnings).toEqual([
      expect.stringMatching(/isn't known to be offered in eu-west-2/),
      expect.stringMatching(/nova-2-lite-v1:0 isn't known to support prompt routing/),
    ]);
  });

  it('asks for the models of a router by arn when allowedModelIds is set', () => {
    expect(promptRouterWarnings({ region: REGION, allowedModelIds: ['main'], promptRouters: { x: { arn: BYO_ARN } } }))
      .toEqual([expect.stringMatching(/list the models behind/)]);
  });

  it('says nothing about a known pair in a known Region', () => {
    expect(promptRouterWarnings({ region: REGION, promptRouters: { nova: NOVA } })).toEqual([]);
  });
});

describe('withRouterModels', () => {
  it('adds each router, its models and its fallback to allowedModelIds', () => {
    const config = withRouterModels({ allowedModelIds: ['main'], promptRouters: { nova: { ...NOVA, fallbackModelId: 'fb' } } });
    expect(config.allowedModelIds).toEqual(
      ['main', 'prompt-router:nova', 'eu.amazon.nova-lite-v1:0', 'eu.amazon.nova-pro-v1:0', 'fb']);
  });

  it('leaves an unset list unset, so any model stays allowed', () => {
    expect(withRouterModels<Pick<AcceleratorConfig, 'allowedModelIds' | 'promptRouters'>>({ promptRouters: { nova: NOVA } }).allowedModelIds).toBeUndefined();
  });
});

describe('bedrockModelResources with routers', () => {
  const stack = new cdk.Stack(undefined, 'S', { env: { account: ACCOUNT, region: REGION } });

  it("grants a created router as any router in the account, since its ARN isn't known yet", () => {
    const resources = bedrockModelResources(stack, {
      allowedModelIds: ['prompt-router:nova'], embeddingModelId: 'e', promptRouters: { nova: NOVA } });
    expect(resources).toContain(`arn:aws:bedrock:${REGION}:${ACCOUNT}:prompt-router/*`);
    expect(resources.some((r) => r.includes('prompt-router:nova'))).toBe(false);
  });

  it('grants a router given by arn as that ARN only', () => {
    const resources = bedrockModelResources(stack, {
      allowedModelIds: ['prompt-router:x'], embeddingModelId: 'e', promptRouters: { x: { arn: BYO_ARN } } });
    expect(resources).toContain(BYO_ARN);
    expect(resources).not.toContain(`arn:aws:bedrock:${REGION}:${ACCOUNT}:prompt-router/*`);
  });
});

describe('Foundation prompt routers', () => {
  function build(promptRouters?: Record<string, PromptRouterConfig>) {
    const stack = buildFoundationStack(createTestApp(), { ...mockConfig, promptRouters } as typeof mockConfig);
    return { stack, template: Template.fromStack(stack) };
  }

  it('creates nothing without routers', () => {
    const { template } = build();
    template.resourceCountIs('AWS::Bedrock::IntelligentPromptRouter', 0);
    template.resourceCountIs('AWS::SSM::Parameter', 0);
  });

  it('creates a router from a model pair, with its default in models too', () => {
    const { template } = build({ nova: NOVA });
    const lite = `arn:aws:bedrock:${REGION}:${ACCOUNT}:inference-profile/eu.amazon.nova-lite-v1:0`;
    template.hasResourceProperties('AWS::Bedrock::IntelligentPromptRouter', {
      // Every setting replaces the router, so its name carries a hash of them
      PromptRouterName: `${mockConfig.appName ?? 'genai-accelerator'}-router-nova-${routerSettingsHash(NOVA)}`,
      Models: [{ ModelArn: lite }, { ModelArn: `arn:aws:bedrock:${REGION}:${ACCOUNT}:inference-profile/eu.amazon.nova-pro-v1:0` }],
      FallbackModel: { ModelArn: lite },
      RoutingCriteria: { ResponseQualityDifference: 50 },
    });
  });

  it('gives a router a new name when its settings change', () => {
    expect(routerSettingsHash(NOVA)).not.toEqual(routerSettingsHash({ ...NOVA, responseQualityDifference: 55 }));
  });

  it('reads the models of a router given by arn, so a missing one fails the deploy', () => {
    const { template } = build({ x: { arn: BYO_ARN } });
    template.resourceCountIs('AWS::Bedrock::IntelligentPromptRouter', 0);
    template.hasResourceProperties('Custom::AWS', {
      Create: Match.stringLikeRegexp('GetPromptRouter'),
    });
  });

  it('writes every router by name to the SSM parameter the Lambdas read', () => {
    const { template } = build({ nova: NOVA, x: { arn: BYO_ARN, fallbackModelId: 'main' } });
    template.hasResourceProperties('AWS::SSM::Parameter', {
      Name: `/${mockConfig.appName ?? 'genai-accelerator'}-prompt-routers`,
      Value: Match.objectLike({ 'Fn::Join': Match.anyValue() }),
    });
  });

  it('refuses a router by arn in another account', () => {
    expect(() => build({ x: { arn: `arn:aws:bedrock:${REGION}:999999999999:prompt-router/abc` } }))
      .toThrow(/in account 999999999999/);
  });

  it('warns at synth about a model not known to route', () => {
    const { stack } = build({ nova: { ...NOVA, alternateModelId: 'eu.amazon.nova-2-lite-v1:0' } });
    Annotations.fromStack(stack).hasWarning('*', Match.stringLikeRegexp("isn't known to support prompt routing"));
  });
});
