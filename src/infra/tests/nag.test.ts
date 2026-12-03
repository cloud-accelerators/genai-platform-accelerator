import { AwsSolutionsChecks } from 'cdk-nag';
import { addAcceleratorStacks } from '../lib/accelerator-app';
import { AcceleratorConfig } from '../lib/config';
import { createTestApp, TEST_ENV } from './fixtures/stack-builder';
import { mockConfig } from './fixtures/mock-config';

/**
 * cdk-nag's AWS Solutions rules over the options that can't share one config.
 * The CI synth (`npm run synth:ci`) checks env.ci.json: production rules with
 * every optional feature that can be on at once. These cover the rest, each
 * one change from the test config, so a finding in any of them fails here.
 * Acknowledge a deliberate one next to its resource (see lib/nag.ts).
 */
const VARIANTS: [string, Partial<AcceleratorConfig>][] = [
  ['the test config', {}],
  ['authMode api-key', { authMode: 'api-key' }],
  ['authMode iam', { authMode: 'iam' }],
  ['authMode oidc', {
    authMode: 'oidc', oidcIssuerUrl: 'https://login.example.com/tenant/v2.0', oidcAudience: 'api://accelerator',
  }],
  ['deploymentType dev', { deploymentType: 'dev' }],
  ['networkMode private', { networkMode: 'private' }],
  ['networkMode private-alb-waf', {
    networkMode: 'private-alb-waf',
    albCertificateArn: 'arn:aws:acm:eu-west-1:123456789012:certificate/00000000-0000-0000-0000-000000000000',
  }],
  ['serviceNetwork public', { serviceNetwork: 'public' }],
  ['vectorStoreBackend bedrock-kb', { vectorStoreBackend: 'bedrock-kb' }],
  ['vectorStoreBackend opensearch', { vectorStoreBackend: 'opensearch' }],
];

describe('cdk-nag', () => {
  it.each(VARIANTS)('finds nothing unacknowledged with %s', (_label, overrides) => {
    const app = createTestApp();
    addAcceleratorStacks(app, { ...mockConfig, ...overrides } as AcceleratorConfig, 'test', TEST_ENV);
    app.synth();
    const report = new AwsSolutionsChecks().validateScope(app);
    const findings = report.violations.flatMap(v =>
      v.violatingResources.map(r => `${v.ruleName} ${(r as { constructPath?: string }).constructPath}`));
    expect(findings).toEqual([]);
  });
});
