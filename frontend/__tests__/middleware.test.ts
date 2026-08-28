/** @jest-environment node */
import { execFileSync } from 'child_process';
import path from 'path';
import { pathToFileURL } from 'url';
import { NextRequest } from 'next/server';
import middleware from '@/middleware';

function unwrapRes(value: Response | void | null | undefined): Response {
  expect(value).toBeDefined();
  if (!value) {
    throw new Error('Expected middleware response to be defined');
  }
  return value;
}

describe('middleware API proxy', () => {
  const originalApiBaseUrl = process.env.API_BASE_URL;

  afterEach(() => {
    if (originalApiBaseUrl === undefined) {
      delete process.env.API_BASE_URL;
    } else {
      process.env.API_BASE_URL = originalApiBaseUrl;
    }
  });

  it('rewrites /api/personas/harshal using process.env.API_BASE_URL', async () => {
    process.env.API_BASE_URL = 'https://api.example.com';
    const req = new NextRequest('https://app.example.com/api/personas/harshal?include=bio');

    const res = unwrapRes(await middleware(req, {} as never));
    expect(res.headers.get('x-middleware-rewrite')).toBe(
      'https://api.example.com/api/personas/harshal?include=bio'
    );
  });

  it('returns 503 JSON error when API_BASE_URL is unset and never falls back to an IP literal', async () => {
    delete process.env.API_BASE_URL;
    const req = new NextRequest('https://app.example.com/api/personas/harshal');

    const res = unwrapRes(await middleware(req, {} as never));
    expect(res.status).toBe(503);
    expect(res.headers.get('x-middleware-rewrite')).toBeNull();
    const body = await res.json();
    expect(body).toEqual({ error: 'API_BASE_URL_NOT_CONFIGURED' });
  });

  it('returns 503 JSON error when API_BASE_URL is empty whitespace', async () => {
    process.env.API_BASE_URL = '   ';
    const req = new NextRequest('https://app.example.com/api/personas/harshal');

    const res = unwrapRes(await middleware(req, {} as never));
    expect(res.status).toBe(503);
    expect(res.headers.get('x-middleware-rewrite')).toBeNull();
    const body = await res.json();
    expect(body).toEqual({ error: 'API_BASE_URL_NOT_CONFIGURED' });
  });

  it('returns 503 JSON error when API_BASE_URL is malformed', async () => {
    process.env.API_BASE_URL = 'not-a-url';
    const req = new NextRequest('https://app.example.com/api/personas/harshal');

    const res = unwrapRes(await middleware(req, {} as never));
    expect(res.status).toBe(503);
    expect(res.headers.get('x-middleware-rewrite')).toBeNull();
    const body = await res.json();
    expect(body).toEqual({ error: 'API_BASE_URL_INVALID' });
  });

  it('rewrites /api/configure instead of bypassing it as /api/config', async () => {
    process.env.API_BASE_URL = 'https://api.example.com';
    const req = new NextRequest('https://app.example.com/api/configure');

    const res = unwrapRes(await middleware(req, {} as never));
    expect(res.headers.get('x-middleware-rewrite')).toBe('https://api.example.com/api/configure');
  });

  it('does not proxy /api/config even when API_BASE_URL is unset', async () => {
    delete process.env.API_BASE_URL;
    const originalPub = process.env.NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY;
    const originalSec = process.env.CLERK_SECRET_KEY;
    delete process.env.NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY;
    delete process.env.CLERK_SECRET_KEY;
    try {
      const req = new NextRequest('https://app.example.com/api/config');
      const res = unwrapRes(await middleware(req, {} as never));
      expect(res.headers.get('x-middleware-rewrite')).toBeNull();
      expect(res.headers.get('x-middleware-next')).toBe('1');
    } finally {
      if (originalPub === undefined) delete process.env.NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY;
      else process.env.NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY = originalPub;
      if (originalSec === undefined) delete process.env.CLERK_SECRET_KEY;
      else process.env.CLERK_SECRET_KEY = originalSec;
    }
  });
});

describe('middleware Clerk fail-closed guard', () => {
  const env = process.env as Record<string, string | undefined>;
  const originalNodeEnv = env.NODE_ENV;
  const originalPub = env.NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY;
  const originalSec = env.CLERK_SECRET_KEY;

  afterEach(() => {
    if (originalNodeEnv === undefined) delete env.NODE_ENV;
    else env.NODE_ENV = originalNodeEnv;
    if (originalPub === undefined) delete env.NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY;
    else env.NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY = originalPub;
    if (originalSec === undefined) delete env.CLERK_SECRET_KEY;
    else env.CLERK_SECRET_KEY = originalSec;
  });

  it('returns 503 on non-public /dashboard in production when CLERK_SECRET_KEY is missing', async () => {
    env.NODE_ENV = 'production';
    env.NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY = 'pk_test_configured';
    delete env.CLERK_SECRET_KEY;
    const req = new NextRequest('https://app.example.com/dashboard');

    const res = unwrapRes(await middleware(req, {} as never));
    expect(res.status).toBe(503);
    expect(res.headers.get('x-middleware-next')).toBeNull();
    const body = await res.json();
    expect(body).toEqual({ error: 'AUTH_NOT_CONFIGURED' });
  });

  it('passes through public / in production when CLERK_SECRET_KEY is missing', async () => {
    env.NODE_ENV = 'production';
    env.NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY = 'pk_test_configured';
    delete env.CLERK_SECRET_KEY;
    const req = new NextRequest('https://app.example.com/');

    const res = unwrapRes(await middleware(req, {} as never));
    expect(res.headers.get('x-middleware-next')).toBe('1');
  });

  it('passes through public /lab/bench and query params in production when CLERK_SECRET_KEY is missing', async () => {
    env.NODE_ENV = 'production';
    env.NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY = 'pk_test_configured';
    delete env.CLERK_SECRET_KEY;

    const bare = unwrapRes(await middleware(new NextRequest('https://app.example.com/lab/bench'), {} as never));
    expect(bare.status).toBe(200);
    expect(bare.headers.get('x-middleware-next')).toBe('1');

    const withQuery = unwrapRes(
      await middleware(new NextRequest('https://app.example.com/lab/bench?renderer=mesh'), {} as never)
    );
    expect(withQuery.status).toBe(200);
    expect(withQuery.headers.get('x-middleware-next')).toBe('1');
  });
});

describe('next.config.mjs rewrites', () => {
  it('defines no rewrites for /api/:path*', () => {
    const configUrl = pathToFileURL(path.resolve(process.cwd(), 'next.config.mjs')).href;
    const output = execFileSync(
      process.execPath,
      [
        '--input-type=module',
        '-e',
        `import cfg from ${JSON.stringify(configUrl)}; const rules = typeof cfg.rewrites === 'function' ? await cfg.rewrites() : []; console.log(JSON.stringify({ hasRewrites: typeof cfg.rewrites === 'function', rules }));`,
      ],
      { encoding: 'utf8' }
    );
    const { hasRewrites, rules } = JSON.parse(output.trim());
    if (hasRewrites) {
      const apiRules = Array.isArray(rules)
        ? rules.filter((rule: { source?: string }) => String(rule.source).startsWith('/api'))
        : [
            ...(rules.beforeFiles || []),
            ...(rules.afterFiles || []),
            ...(rules.fallback || []),
          ].filter((rule: { source?: string }) => String(rule.source).startsWith('/api'));
      expect(apiRules).toEqual([]);
    } else {
      expect(hasRewrites).toBe(false);
    }
  });
});
