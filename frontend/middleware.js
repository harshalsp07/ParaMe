import { NextResponse } from 'next/server';
import { clerkMiddleware, createRouteMatcher } from '@clerk/nextjs/server';

// Define public routes that do not require authentication
const isPublicRoute = createRouteMatcher([
  '/',
  '/u/(.*)',
  '/lab/bench(.*)',
  '/sign-in(.*)',
  '/sign-up(.*)',
  '/api/livekit(.*)',
  '/webhooks(.*)',
  '/widget.js',
  '/favicon.svg',
  '/icon.svg'
]);

export default async function middleware(req, evt) {
  const url = req.nextUrl;

  // Proxy /api/* (forwarding Authorization headers) to the backend, where FastAPI verifies Clerk JWTs on mutating endpoints.
  const isConfigRoute = url.pathname === '/api/config' || url.pathname.startsWith('/api/config/');
  if (url.pathname.startsWith('/api/') && !isConfigRoute) {
    const backendBase = process.env.API_BASE_URL?.trim();
    if (!backendBase) {
      return NextResponse.json(
        { error: 'API_BASE_URL_NOT_CONFIGURED' },
        { status: 503 }
      );
    }
    let targetUrl;
    try {
      targetUrl = new URL(url.pathname + url.search, backendBase);
    } catch {
      return NextResponse.json(
        { error: 'API_BASE_URL_INVALID' },
        { status: 503 }
      );
    }
    return NextResponse.rewrite(targetUrl);
  }

  const publishableKey = process.env.NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY;
  const secretKey = process.env.CLERK_SECRET_KEY;
  if (!publishableKey || publishableKey.includes('placeholder') || !secretKey || secretKey.includes('placeholder')) {
    if (process.env.NODE_ENV === 'production' && !isPublicRoute(req)) {
      return NextResponse.json(
        { error: 'AUTH_NOT_CONFIGURED' },
        { status: 503 }
      );
    }
    return NextResponse.next();
  }

  return clerkMiddleware(async (auth, request) => {
    if (!isPublicRoute(request)) {
      await auth.protect();
    }
  })(req, evt);
}

export const config = {
  matcher: [
    // Skip Next.js internals and all static files, unless found in search params
    '/((?!_next|[^?]*\\.(?:html?|css|js(?!on)|jpe?g|webp|png|gif|svg|ttf|woff2?|ico|csv|docx?|xlsx?|zip|webmanifest)).*)',
    // Always run for API routes
    '/(api|trpc)(.*)',
  ],
};
