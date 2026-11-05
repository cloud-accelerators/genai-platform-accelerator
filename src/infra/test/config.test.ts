import { appName, stackTags } from '../lib/config';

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
