import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { createAuth } from '@shared/auth';

const CONFIG = {
  apiBase: 'https://api.example.com/v1',
  cognitoDomain: 'https://auth.example.com',
  cognitoClientId: 'test-client',
  redirectUri: 'http://localhost:5174/',
};

describe('shared sign-in', () => {
  const fetchMock = vi.fn();

  beforeEach(() => {
    fetchMock.mockReset();
    fetchMock.mockImplementation(() =>
      Promise.resolve(new Response(JSON.stringify({ id_token: 'a.b.c' }), { status: 200 })));
    vi.stubGlobal('fetch', fetchMock);
    sessionStorage.setItem('accelerator_pkce_verifier', 'verifier');
  });

  afterEach(() => vi.unstubAllGlobals());

  it('exchanges a sign-in code once, however often start-up runs', async () => {
    // React's development mode runs the start-up effect twice with the same code
    const auth = createAuth(CONFIG);
    await Promise.all([auth.handleCallback('code-1'), auth.handleCallback('code-1')]);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(auth.getToken()).toBe('a.b.c');
  });

  it('exchanges a different code again', async () => {
    const auth = createAuth(CONFIG);
    await auth.handleCallback('code-1');
    sessionStorage.setItem('accelerator_pkce_verifier', 'verifier');
    await auth.handleCallback('code-2');
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});
