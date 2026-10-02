import config from './config';
import { getToken } from './auth';
import type { UseCase, QueryResult } from './types';

interface FetchOptions extends Omit<RequestInit, 'body'> {
  body?: unknown;
}

async function request<T>(path: string, options: FetchOptions = {}): Promise<T> {
  const { body, ...init } = options;
  const resp = await fetch(`${config.apiBase}${path}`, {
    ...init,
    headers: {
      Authorization: `Bearer ${getToken() ?? ''}`,
      'Content-Type': 'application/json',
      ...(init.headers as Record<string, string> | undefined),
    },
    ...(body !== undefined && { body: JSON.stringify(body) }),
  });

  if (resp.status === 401) {
    localStorage.removeItem('accelerator_id_token');
    window.location.reload();
    throw new Error('Session expired');
  }
  if (!resp.ok) {
    const text = await resp.text().catch(() => resp.statusText);
    throw new Error(`${resp.status}: ${text}`);
  }
  return resp.json() as Promise<T>;
}

/** List registered use cases. */
export async function listUseCases(): Promise<UseCase[]> {
  const data = await request<UseCase[] | { items: UseCase[] }>('/registry');
  return Array.isArray(data) ? data : data.items;
}

/** Send a query to a use case, continuing the session when sessionId is given. */
export function sendQuery(
  useCaseId: string,
  query: string,
  sessionId: string | null,
): Promise<QueryResult> {
  return request<QueryResult>(`/query?useCaseId=${encodeURIComponent(useCaseId)}`, {
    method: 'POST',
    body: {
      query,
      useCaseId,
      ...(sessionId ? { sessionId } : {}),
    },
  });
}
