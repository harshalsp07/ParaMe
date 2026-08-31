import { createAuth } from '@/lib/auth';

export const dynamic = 'force-dynamic';

async function handleAuthRequest(request: Request): Promise<Response> {
  let pool: { end: () => Promise<void> } | null = null;
  try {
    const instance = createAuth(request);
    pool = instance.pool;
    return await instance.auth.handler(request);
  } catch (err) {
    const message = err instanceof Error ? err.message : 'Authentication handler error';
    if (message.includes('not configured')) {
      return new Response(JSON.stringify({ error: 'AUTH_NOT_CONFIGURED' }), {
        status: 503,
        headers: { 'Content-Type': 'application/json' },
      });
    }
    return new Response(JSON.stringify({ error: 'AUTH_ERROR' }), {
      status: 500,
      headers: { 'Content-Type': 'application/json' },
    });
  } finally {
    if (pool) {
      await pool.end().catch(() => {
        // Ignore pool close errors after response completes.
      });
    }
  }
}

export async function GET(request: Request): Promise<Response> {
  return handleAuthRequest(request);
}

export async function POST(request: Request): Promise<Response> {
  return handleAuthRequest(request);
}
