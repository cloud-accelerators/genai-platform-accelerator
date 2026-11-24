import type { BaseAcceleratorConfig } from './config';

const TOKEN_KEY = 'accelerator_id_token';
const VERIFIER_KEY = 'accelerator_pkce_verifier';

function base64url(buffer: ArrayBuffer): string {
  return btoa(String.fromCharCode(...new Uint8Array(buffer)))
    .replace(/\+/g, '-')
    .replace(/\//g, '_')
    .replace(/=/g, '');
}

async function generatePKCE(): Promise<{ verifier: string; challenge: string }> {
  const random = crypto.getRandomValues(new Uint8Array(32));
  const verifier = base64url(random.buffer as ArrayBuffer);
  const hash = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(verifier));
  return { verifier, challenge: base64url(hash) };
}

/** Create Cognito hosted UI sign-in helpers (authorization code flow with PKCE) for an app's config. */
export function createAuth(config: BaseAcceleratorConfig) {
  async function startLogin(): Promise<void> {
    const { verifier, challenge } = await generatePKCE();
    sessionStorage.setItem(VERIFIER_KEY, verifier);
    const url = new URL(`${config.cognitoDomain}/oauth2/authorize`);
    url.searchParams.set('response_type', 'code');
    url.searchParams.set('client_id', config.cognitoClientId);
    url.searchParams.set('redirect_uri', config.redirectUri);
    url.searchParams.set('scope', 'openid email');
    url.searchParams.set('code_challenge', challenge);
    url.searchParams.set('code_challenge_method', 'S256');
    window.location.href = url.toString();
  }

  // A sign-in code can be exchanged only once. React's development mode runs an
  // app's start-up effect twice, so both runs share the first exchange instead of
  // the second being refused and showing a false sign-in error.
  const exchanges = new Map<string, Promise<void>>();

  function handleCallback(code: string): Promise<void> {
    let exchange = exchanges.get(code);
    if (!exchange) {
      exchange = exchangeCode(code);
      exchanges.set(code, exchange);
    }
    return exchange;
  }

  async function exchangeCode(code: string): Promise<void> {
    const verifier = sessionStorage.getItem(VERIFIER_KEY);
    if (!verifier) throw new Error('PKCE verifier missing — try signing in again');
    const resp = await fetch(`${config.cognitoDomain}/oauth2/token`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
      body: new URLSearchParams({
        grant_type: 'authorization_code',
        client_id: config.cognitoClientId,
        code,
        redirect_uri: config.redirectUri,
        code_verifier: verifier,
      }),
    });
    if (!resp.ok) throw new Error(`Token exchange failed: ${resp.status}`);
    const { id_token } = (await resp.json()) as { id_token: string };
    localStorage.setItem(TOKEN_KEY, id_token);
    sessionStorage.removeItem(VERIFIER_KEY);
    window.history.replaceState({}, '', window.location.pathname);
  }

  function getToken(): string | null {
    return localStorage.getItem(TOKEN_KEY);
  }

  function getEmail(): string | null {
    const token = getToken();
    if (!token) return null;
    try {
      const payload = JSON.parse(atob(token.split('.')[1])) as {
        exp: number;
        email?: string;
        'cognito:username'?: string;
      };
      if (payload.exp * 1000 < Date.now()) {
        localStorage.removeItem(TOKEN_KEY);
        return null;
      }
      return payload.email ?? payload['cognito:username'] ?? 'User';
    } catch {
      return null;
    }
  }

  /**
   * The signed-in user's Cognito groups, from the ID token. For showing the right
   * screens only: the API checks every request against the groups itself.
   */
  function getGroups(): string[] {
    const token = getToken();
    if (!token) return [];
    try {
      const payload = JSON.parse(atob(token.split('.')[1])) as { 'cognito:groups'?: string[] };
      return payload['cognito:groups'] ?? [];
    } catch {
      return [];
    }
  }

  /**
   * The signed-in user's ID (the ID token's `sub`), which the API records as the
   * asker of each question. For showing the right screens only, like getGroups.
   */
  function getUserId(): string | null {
    const token = getToken();
    if (!token) return null;
    try {
      const payload = JSON.parse(atob(token.split('.')[1])) as { sub?: string };
      return payload.sub ?? null;
    } catch {
      return null;
    }
  }

  function signOut(): void {
    localStorage.removeItem(TOKEN_KEY);
    const url = new URL(`${config.cognitoDomain}/logout`);
    url.searchParams.set('client_id', config.cognitoClientId);
    url.searchParams.set('logout_uri', config.redirectUri);
    window.location.href = url.toString();
  }

  return { startLogin, handleCallback, getToken, getEmail, getGroups, getUserId, signOut };
}
