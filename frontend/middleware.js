import { NextResponse } from 'next/server';
import { getSessionCookie } from 'better-auth/cookies';

// Public routes accessible without a Better Auth session cookie.
const PUBLIC_PREFIXES = [
  '/about',
  '/benchmarks',
  '/docs',
  '/embed/',
  '/p/',
  '/stage/',
  '/trust',
  '/u/',
  '/lab/bench',
  '/sign-in',
  '/sign-up',
  '/api/config',
  '/api/auth',
  '/api/livekit',
  '/webhooks',
  '/wasm/',
  '/headaudio/',
  '/images/',
  '/models/',
  '/audio/',
  '/worklets/',
];

const PUBLIC_EXACT = new Set([
  '/',
  '/widget.js',
  '/favicon.svg',
  '/icon.svg',
  '/robots.txt',
  '/sitemap.xml',
]);

function isPublicPath(pathname) {
  if (PUBLIC_EXACT.has(pathname)) {
    return true;
  }
  return PUBLIC_PREFIXES.some(
    (prefix) =>
      pathname === prefix ||
      pathname.startsWith(prefix.endsWith('/') ? prefix : `${prefix}/`)
  );
}

export default async function middleware(req) {
  const url = req.nextUrl;
  const { pathname } = url;

  // Let Next.js handle /api/config and Better Auth (/api/auth/*) directly.
  const isConfigRoute = pathname === '/api/config' || pathname.startsWith('/api/config/');
  const isAuthRoute = pathname === '/api/auth' || pathname.startsWith('/api/auth/');

  if (pathname.startsWith('/api/') && !isConfigRoute && !isAuthRoute) {
    const backendBase = process.env.API_BASE_URL?.trim();
    if (!backendBase) {
      return NextResponse.json(
        { error: 'API_BASE_URL_NOT_CONFIGURED' },
        { status: 503 }
      );
    }
    let targetUrl;
    try {
      targetUrl = new URL(pathname + url.search, backendBase);
    } catch {
      return NextResponse.json(
        { error: 'API_BASE_URL_INVALID' },
        { status: 503 }
      );
    }
    return NextResponse.rewrite(targetUrl);
  }

  if (isPublicPath(pathname)) {
    return NextResponse.next();
  }

  // Protected routes (/dashboard/*): redirect cleanly to /sign-in when no session cookie exists.
  const sessionCookie = getSessionCookie(req);
  if (!sessionCookie) {
    const signInUrl = new URL('/sign-in', req.url);
    signInUrl.searchParams.set('next', pathname + url.search);
    return NextResponse.redirect(signInUrl);
  }

  return NextResponse.next();
}

export const config = {
  matcher: [
    // Skip Next.js internals and static assets unless matched in search params.
    '/((?!_next|[^?]*\\.(?:html?|css|js(?!on)|mjs|jpe?g|webp|png|gif|svg|ttf|woff2?|ico|csv|docx?|xlsx?|zip|glb|gltf|ply|wasm|ogg|opus|wav|mp3|bin|webmanifest)).*)',
    // Always run for API routes.
    '/(api|trpc)(.*)',
  ],
};
