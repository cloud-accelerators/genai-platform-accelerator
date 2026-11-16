import config from './config';
import { getToken } from './auth';
import type { UseCase, QueryResult, QueryStatus, Session, SessionSummary } from './types';

interface FetchOptions extends Omit<RequestInit, 'body'> {
  body?: unknown;
}

/** How often, and for how long, to poll for an async runtime's answer. */
export const POLL_INTERVAL_MS = 3000;
const POLL_TIMEOUT_MS = 15 * 60 * 1000;

async function request<T>(
  path: string,
  options: FetchOptions = {},
): Promise<{ status: number; data: T }> {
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
    let message = text;
    try {
      message = (JSON.parse(text) as { error?: string }).error ?? text;
    } catch {
      // not JSON — use the text as it is
    }
    if (resp.status === 403 && message === 'Forbidden') {
      // The deployment limits who may use it (userGroups) and this user isn't in a group that may
      throw new Error("You don't have access to this assistant. Ask an administrator to add you to the right group.");
    }
    throw new Error(`${resp.status}: ${message}`);
  }
  return { status: resp.status, data: (await resp.json()) as T };
}

/** List the active use cases in the registry, by display name. */
export async function listUseCases(): Promise<UseCase[]> {
  const { data } = await request<UseCase[] | { useCases: UseCase[] }>('/registry');
  const items = Array.isArray(data) ? data : data.useCases ?? [];
  return items
    // Inactive use cases, and ones people don't ask directly (userFacing: false), aren't offered
    .filter(uc => uc.active !== false && uc.userFacing !== false)
    .sort((a, b) => (a.displayName ?? a.useCaseId).localeCompare(b.displayName ?? b.useCaseId));
}

const sleep = (ms: number) => new Promise(resolve => setTimeout(resolve, ms));

/**
 * Wait for an async runtime's answer (strands, pipeline) by polling
 * GET /query/{requestId}, which returns 202 until the answer is ready.
 */
async function pollForAnswer(accepted: QueryResult): Promise<QueryResult> {
  const deadline = Date.now() + POLL_TIMEOUT_MS;
  while (Date.now() < deadline) {
    await sleep(POLL_INTERVAL_MS);
    const { status, data } = await request<QueryStatus>(
      `/query/${encodeURIComponent(accepted.requestId)}`,
    );
    if (status === 202) continue;
    if (data.status === 'FAILED') throw new Error(data.error ?? 'The agent run failed');
    return {
      ...accepted,
      answer: data.answer ?? '',
      sources: data.sources ?? [],
      judgeScore: data.judgeScore ?? null,
      cached: false,
      escalated: data.status === 'ESCALATED',
    };
  }
  throw new Error(`No answer after ${POLL_TIMEOUT_MS / 60000} minutes (request ${accepted.requestId})`);
}

/**
 * Send a query to a use case, continuing the session when sessionId is given.
 * Async runtimes answer 202 straight away; this then polls until the answer is ready.
 */
export async function sendQuery(
  useCaseId: string,
  query: string,
  sessionId: string | null,
): Promise<QueryResult> {
  const { status, data } = await request<QueryResult>(
    `/query?useCaseId=${encodeURIComponent(useCaseId)}`,
    {
      method: 'POST',
      body: {
        query,
        useCaseId,
        ...(sessionId ? { sessionId } : {}),
      },
    },
  );
  return status === 202 ? pollForAnswer(data) : data;
}

/** The caller's conversations, most recently used first. */
export async function listSessions(): Promise<SessionSummary[]> {
  const { data } = await request<{ sessions: SessionSummary[] }>('/sessions');
  return data.sessions ?? [];
}

/** One of the caller's conversations, with its turns. */
export async function getSession(sessionId: string): Promise<Session> {
  const { data } = await request<Session>(`/sessions/${encodeURIComponent(sessionId)}`);
  return data;
}

/** Delete one of the caller's conversations, and what the assistant remembered from it. */
export async function deleteSession(sessionId: string): Promise<void> {
  await request(`/sessions/${encodeURIComponent(sessionId)}`, { method: 'DELETE' });
}
