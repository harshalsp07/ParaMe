/**
 * @jest-environment jsdom
 */
import { api, type JobStreamEvent } from '@/lib/api';

function makeJsonResponse(body: unknown, status = 200): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
    text: async () => JSON.stringify(body),
  } as unknown as Response;
}

describe('api.jobs.track resilient SSE + polling fallback', () => {
  const originalFetch = global.fetch;

  afterEach(() => {
    global.fetch = originalFetch;
    jest.restoreAllMocks();
  });

  it('falls back to polling GET /api/jobs/:id when SSE throws TypeError network error and resolves done', async () => {
    let sseCalls = 0;
    let pollCalls = 0;

    global.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/events')) {
        sseCalls += 1;
        throw new TypeError('Failed to fetch');
      }
      pollCalls += 1;
      if (pollCalls === 1) {
        return makeJsonResponse({
          id: 'job-1',
          persona_id: 'p-1',
          type: 'build_face',
          status: 'running',
          progress: 0.45,
          stage: 'running_lam',
          result: null,
          error: null,
          created_at: null,
          updated_at: null,
        });
      }
      return makeJsonResponse({
        id: 'job-1',
        persona_id: 'p-1',
        type: 'build_face',
        status: 'completed',
        progress: 1,
        stage: 'completed',
        result: { r2_key: 'avatars/harshalsp/v3/head.zip' },
        error: null,
        created_at: null,
        updated_at: null,
      });
    }) as typeof fetch;

    const events: JobStreamEvent[] = [];
    const ac = new AbortController();
    const finalRecord = await api.jobs.track('job-1', (ev) => events.push(ev), ac.signal, {
      maxSseRetries: 0,
      pollIntervalMs: 5,
    });

    expect(sseCalls).toBe(1);
    expect(pollCalls).toBe(2);
    expect(events.some((e) => e.type === 'progress' && e.stage === 'running_lam')).toBe(true);
    expect(events[events.length - 1]).toMatchObject({
      type: 'done',
      job_id: 'job-1',
      status: 'completed',
    });
    expect(finalRecord?.status).toBe('completed');
  });

  it('refreshes bearer token via getToken() on SSE reconnect and poll', async () => {
    const authHeadersSeen: Array<string | null> = [];
    let counter = 0;
    const getToken = jest.fn(async () => `tok-${++counter}`);

    global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const headers = (init?.headers ?? {}) as Record<string, string>;
      authHeadersSeen.push(headers.Authorization ?? null);
      const url = String(input);
      if (url.includes('/events')) {
        throw new TypeError('Network error');
      }
      return makeJsonResponse({
        id: 'job-2',
        persona_id: 'p-1',
        type: 'build_face',
        status: 'completed',
        progress: 1,
        stage: 'completed',
        result: {},
        error: null,
        created_at: null,
        updated_at: null,
      });
    }) as typeof fetch;

    const ac = new AbortController();
    await api.jobs.track('job-2', () => {}, ac.signal, {
      getToken,
      maxSseRetries: 1,
      pollIntervalMs: 5,
    });

    expect(getToken).toHaveBeenCalledTimes(2);
    expect(authHeadersSeen).toEqual(['Bearer tok-1', 'Bearer tok-2']);
  });

  it('propagates allowlisted error_hint on terminal job failure', async () => {
    global.fetch = jest.fn(async (input: RequestInfo | URL) => {
      if (String(input).includes('/events')) {
        throw new TypeError('Network error');
      }
      return makeJsonResponse({
        id: 'job-3',
        persona_id: 'p-1',
        type: 'build_face',
        status: 'failed',
        progress: 0.5,
        stage: 'failed',
        result: null,
        error: 'Job failed.',
        error_code: 'head_zip_over_budget',
        error_hint: 'Generated 3D head exceeded the 6 MB browser budget after pruning.',
        created_at: null,
        updated_at: null,
      });
    }) as typeof fetch;

    const events: JobStreamEvent[] = [];
    const ac = new AbortController();
    await api.jobs.track('job-3', (ev) => events.push(ev), ac.signal, {
      maxSseRetries: 0,
      pollIntervalMs: 5,
    });

    expect(events).toHaveLength(1);
    expect(events[0]).toMatchObject({
      type: 'error',
      error: 'Generated 3D head exceeded the 6 MB browser budget after pruning.',
      error_code: 'head_zip_over_budget',
    });
  });

  it('aborts cleanly without extra fetches when AbortSignal fires', async () => {
    const fetchMock = jest.fn(async () => makeJsonResponse({ status: 'running' }));
    global.fetch = fetchMock as unknown as typeof fetch;
    const ac = new AbortController();
    ac.abort();

    await api.jobs.track('job-4', () => {}, ac.signal, {
      maxSseRetries: 2,
      pollIntervalMs: 5,
    });

    expect(fetchMock).not.toHaveBeenCalled();
  });
});
