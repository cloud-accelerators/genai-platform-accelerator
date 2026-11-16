import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../config', () => ({
  default: {
    apiBase: 'https://api.example.com/v1',
    cognitoDomain: 'https://auth.example.com',
    cognitoClientId: 'test-client',
    redirectUri: 'http://localhost:5174/',
    defaultUseCaseId: 'hr-assistant',
  },
}));

vi.mock('../auth', () => ({ getToken: () => 'id-token' }));

import { listUseCases, sendQuery, listSessions, getSession, deleteSession, POLL_INTERVAL_MS } from '../api';

function reply(status: number, body: unknown) {
  return Promise.resolve(new Response(JSON.stringify(body), { status }));
}

describe('api', () => {
  const fetchMock = vi.fn();

  beforeEach(() => {
    fetchMock.mockReset();
    vi.stubGlobal('fetch', fetchMock);
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it('reads the registry list and keeps active use cases, by display name', async () => {
    fetchMock.mockReturnValueOnce(reply(200, {
      count: 3,
      useCases: [
        { useCaseId: 'b', displayName: 'Zebra', runtime: 'simple-rag', active: true },
        { useCaseId: 'a', displayName: 'Apple', runtime: 'strands', active: true },
        { useCaseId: 'c', displayName: 'Old', runtime: 'simple-rag', active: false },
        { useCaseId: 'd', displayName: 'Step only', runtime: 'simple-rag', active: true, userFacing: false },
      ],
    }));

    const items = await listUseCases();

    // Inactive ones and ones people don't ask directly (userFacing: false) aren't offered
    expect(items.map(uc => uc.useCaseId)).toEqual(['a', 'b']);
    expect(fetchMock.mock.calls[0][0]).toBe('https://api.example.com/v1/registry');
  });

  it('returns a simple-rag answer straight away', async () => {
    fetchMock.mockReturnValueOnce(reply(200, {
      requestId: 'r1', sessionId: 's1', answer: 'Hello', sources: [], judgeScore: 5,
      cached: false, escalated: false,
    }));

    const result = await sendQuery('hr', 'hi', null);

    expect(result.answer).toBe('Hello');
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('polls GET /query/{requestId} after a 202 until the answer is ready', async () => {
    vi.useFakeTimers();
    fetchMock
      .mockReturnValueOnce(reply(202, { requestId: 'r2', sessionId: 's2', status: 'running' }))
      .mockReturnValueOnce(reply(202, { requestId: 'r2', status: 'RUNNING' }))
      .mockReturnValueOnce(reply(200, {
        requestId: 'r2', status: 'COMPLETED', answer: 'Agent answer', sources: ['doc.pdf'], judgeScore: 4,
      }));

    const pending = sendQuery('research', 'question', null);
    await vi.advanceTimersByTimeAsync(POLL_INTERVAL_MS * 2);
    const result = await pending;

    expect(fetchMock.mock.calls[1][0]).toBe('https://api.example.com/v1/query/r2');
    expect(result).toMatchObject({
      requestId: 'r2', sessionId: 's2', answer: 'Agent answer', sources: ['doc.pdf'],
      judgeScore: 4, escalated: false,
    });
  });

  it('marks an escalated async answer', async () => {
    vi.useFakeTimers();
    fetchMock
      .mockReturnValueOnce(reply(202, { requestId: 'r3', sessionId: 's3', status: 'running' }))
      .mockReturnValueOnce(reply(200, { requestId: 'r3', status: 'ESCALATED', answer: 'Sent for review' }));

    const pending = sendQuery('research', 'question', null);
    await vi.advanceTimersByTimeAsync(POLL_INTERVAL_MS);

    expect(await pending).toMatchObject({ answer: 'Sent for review', escalated: true });
  });

  it('throws the error of a failed async run', async () => {
    vi.useFakeTimers();
    fetchMock
      .mockReturnValueOnce(reply(202, { requestId: 'r4', sessionId: 's4', status: 'running' }))
      .mockReturnValueOnce(reply(200, { requestId: 'r4', status: 'FAILED', error: 'Agent timed out' }));

    const pending = sendQuery('research', 'question', null);
    const check = expect(pending).rejects.toThrow('Agent timed out');
    await vi.advanceTimersByTimeAsync(POLL_INTERVAL_MS);
    await check;
  });

  it("shows the API's error message rather than raw JSON", async () => {
    fetchMock.mockReturnValueOnce(reply(429, { error: 'Daily token budget exceeded' }));

    await expect(sendQuery('hr', 'hi', null)).rejects.toThrow('429: Daily token budget exceeded');
  });

  it('explains a refusal from a deployment that limits who may use it', async () => {
    fetchMock.mockReturnValueOnce(reply(403, { error: 'Forbidden' }));

    await expect(sendQuery('hr', 'hi', null)).rejects.toThrow(/don't have access to this assistant/);
  });

  it("lists, reads and deletes the caller's conversations", async () => {
    fetchMock
      .mockReturnValueOnce(reply(200, { sessions: [{ sessionId: 's1', title: 'Q' }], count: 1 }))
      .mockReturnValueOnce(reply(200, { sessionId: 's/1', turns: [] }))
      .mockReturnValueOnce(reply(200, { deleted: true }));

    expect((await listSessions()).map(s => s.sessionId)).toEqual(['s1']);
    expect(fetchMock.mock.calls[0][0]).toBe('https://api.example.com/v1/sessions');
    await getSession('s/1');
    expect(fetchMock.mock.calls[1][0]).toBe('https://api.example.com/v1/sessions/s%2F1');
    await deleteSession('s1');
    expect(fetchMock.mock.calls[2][0]).toBe('https://api.example.com/v1/sessions/s1');
    expect(fetchMock.mock.calls[2][1].method).toBe('DELETE');
  });
});
