import { NextResponse } from 'next/server';
import { isGoogleAuthConfigured } from '@/lib/auth';

export const dynamic = 'force-dynamic';

export async function GET() {
  return NextResponse.json(
    { google: isGoogleAuthConfigured() },
    { headers: { 'Cache-Control': 'no-store' } }
  );
}
