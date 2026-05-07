import { clerkMiddleware, createRouteMatcher } from '@clerk/nextjs/server';

// Define public routes that do not require authentication
const isPublicRoute = createRouteMatcher([
  '/',
  '/u/(.*)',
  '/sign-in(.*)',
  '/sign-up(.*)',
  '/api/livekit(.*)',
  '/webhooks(.*)',
  '/widget.js',
  '/favicon.svg',
  '/icon.svg'
]);

import { NextResponse } from 'next/server';

export default async function middleware(req, evt) {
  const url = req.nextUrl;

  // Proxy backend API routes to the configured backend origin
  if (url.pathname.startsWith('/api/') && !url.pathname.startsWith('/api/config')) {
    const backendBase = process.env.API_BASE_URL?.trim();
    if (!backendBase) {
      return NextResponse.json(
        { error: 'API_BASE_URL_NOT_CONFIGURED' },
        { status: 503 }
      );
    }
    const targetUrl = new URL(url.pathname + url.search, backendBase);
    return NextResponse.rewrite(targetUrl);
  }

  const publishableKey = process.env.NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY;
  const secretKey = process.env.CLERK_SECRET_KEY;
  if (!publishableKey || publishableKey.includes('placeholder') || !secretKey || secretKey.includes('placeholder')) {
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
