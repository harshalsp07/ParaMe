/** @jest-environment node */
import { execFileSync } from 'child_process';
import path from 'path';
import { pathToFileURL } from 'url';
jest.mock('better-auth/cookies', () => ({
  getSessionCookie: (req: { headers: { get(name: string): string | null } }) => {
    const cookie = req.headers.get('cookie') || '';
    const match = cookie.match(/(?:^|;\s*)(?:__Secure-)?better-auth\.session_token=([^;]+)/);
    return match ? decodeURIComponent(match[1]) : null;
  },
}));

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

    const res = unwrapRes(await middleware(req));
    expect(res.headers.get('x-middleware-rewrite')).toBe(
      'https://api.example.com/api/personas/harshal?include=bio'
    );
  });

  it('returns 503 JSON error when API_BASE_URL is unset and never falls back to an IP literal', async () => {
    delete process.env.API_BASE_URL;
    const req = new NextRequest('https://app.example.com/api/personas/harshal');

    const res = unwrapRes(await middleware(req));
    expect(res.status).toBe(503);
    expect(res.headers.get('x-middleware-rewrite')).toBeNull();
    const body = await res.json();
    expect(body).toEqual({ error: 'API_BASE_URL_NOT_CONFIGURED' });
  });

  it('returns 503 JSON error when API_BASE_URL is empty whitespace', async () => {
    process.env.API_BASE_URL = '   ';
    const req = new NextRequest('https://app.example.com/api/personas/harshal');

    const res = unwrapRes(await middleware(req));
    expect(res.status).toBe(503);
    expect(res.headers.get('x-middleware-rewrite')).toBeNull();
    const body = await res.json();
    expect(body).toEqual({ error: 'API_BASE_URL_NOT_CONFIGURED' });
  });

  it('returns 503 JSON error when API_BASE_URL is malformed', async () => {
    process.env.API_BASE_URL = 'not-a-url';
    const req = new NextRequest('https://app.example.com/api/personas/harshal');

    const res = unwrapRes(await middleware(req));
    expect(res.status).toBe(503);
    expect(res.headers.get('x-middleware-rewrite')).toBeNull();
    const body = await res.json();
    expect(body).toEqual({ error: 'API_BASE_URL_INVALID' });
  });

  it('rewrites /api/configure instead of bypassing it as /api/config', async () => {
    process.env.API_BASE_URL = 'https://api.example.com';
    const req = new NextRequest('https://app.example.com/api/configure');

    const res = unwrapRes(await middleware(req));
    expect(res.headers.get('x-middleware-rewrite')).toBe('https://api.example.com/api/configure');
  });

  it('does not proxy /api/config even when API_BASE_URL is unset', async () => {
    delete process.env.API_BASE_URL;
    const req = new NextRequest('https://app.example.com/api/config');
    const res = unwrapRes(await middleware(req));
    expect(res.headers.get('x-middleware-rewrite')).toBeNull();
    expect(res.headers.get('x-middleware-next')).toBe('1');
  });

  it('does not proxy Better Auth routes under /api/auth even when API_BASE_URL is unset', async () => {
    delete process.env.API_BASE_URL;
    const req = new NextRequest('https://app.example.com/api/auth/jwks');
    const res = unwrapRes(await middleware(req));
    expect(res.headers.get('x-middleware-rewrite')).toBeNull();
    expect(res.headers.get('x-middleware-next')).toBe('1');
  });
});

describe('middleware Better Auth session guard', () => {
  it('redirects unauthenticated /dashboard requests to /sign-in with next param', async () => {
    const req = new NextRequest('https://app.example.com/dashboard?tab=personality');

    const res = unwrapRes(await middleware(req));
    expect(res.status).toBe(307);
    const location = res.headers.get('location') || '';
    expect(location).toBe(
      'https://app.example.com/sign-in?next=%2Fdashboard%3Ftab%3Dpersonality'
    );
  });

  it('allows /dashboard when a Better Auth session cookie is present', async () => {
    const req = new NextRequest('https://app.example.com/dashboard', {
      headers: {
        cookie: 'better-auth.session_token=test-session-token',
      },
    });

    const res = unwrapRes(await middleware(req));
    expect(res.headers.get('x-middleware-next')).toBe('1');
  });

  it('passes through public /, /about, /docs, /benchmarks, /trust, /embed/harshal, /sign-in, /sign-up, /lab/bench, and public twin assets', async () => {
    for (const p of [
      '/',
      '/about',
      '/docs',
      '/benchmarks',
      '/trust',
      '/robots.txt',
      '/sitemap.xml',
      '/embed/harshal',
      '/p/demo',
      '/stage/demo',
      '/sign-in',
      '/sign-up',
      '/lab/bench?renderer=mesh',
      '/models/default-avatar.glb',
      '/audio/scenes/rain-soft.ogg',
      '/wasm/twin_core_bg.wasm',
      '/headaudio/model-en-mixed.bin',
      '/worklets/pcm-capture-worklet.js',
    ]) {
      const req = new NextRequest(`https://app.example.com${p}`);
      const res = unwrapRes(await middleware(req));
      expect(res.status).toBe(200);
      expect(res.headers.get('x-middleware-next')).toBe('1');
    }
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
