import { betterAuth } from 'better-auth';
import { jwt } from 'better-auth/plugins/jwt';
import { Pool } from '@neondatabase/serverless';

export const DEFAULT_AUTH_URL = 'https://parame.harshalsp.com';

function resolveDatabaseUrl(): string {
  const raw = (process.env.DATABASE_URL || '').trim();
  if (!raw) {
    throw new Error('DATABASE_URL is not configured for authentication.');
  }
  return raw.replace(/^postgresql\+asyncpg:\/\//, 'postgresql://');
}

export function resolveAuthBaseUrl(request?: Request): string {
  const configured = (
    process.env.BETTER_AUTH_URL ||
    process.env.NEXT_PUBLIC_APP_URL ||
    ''
  ).trim();
  if (configured) {
    return configured.replace(/\/$/, '');
  }
  if (request) {
    try {
      return new URL(request.url).origin;
    } catch {
      // fall through to default
    }
  }
  return DEFAULT_AUTH_URL;
}

export function isGoogleAuthConfigured(): boolean {
  const clientId = (process.env.GOOGLE_CLIENT_ID || '').trim();
  const clientSecret = (process.env.GOOGLE_CLIENT_SECRET || '').trim();
  return Boolean(clientId && clientSecret);
}

export function createAuth(request?: Request) {
  const secret = (process.env.BETTER_AUTH_SECRET || '').trim();
  if (!secret) {
    throw new Error('BETTER_AUTH_SECRET is not configured for authentication.');
  }

  const baseURL = resolveAuthBaseUrl(request);
  const pool = new Pool({ connectionString: resolveDatabaseUrl() });
  const googleClientId = (process.env.GOOGLE_CLIENT_ID || '').trim();
  const googleClientSecret = (process.env.GOOGLE_CLIENT_SECRET || '').trim();

  const auth = betterAuth({
    database: pool,
    secret,
    baseURL,
    trustedOrigins: [
      baseURL,
      DEFAULT_AUTH_URL,
      'http://localhost:3000',
      'http://127.0.0.1:3000',
    ],
    emailAndPassword: {
      enabled: true,
      autoSignIn: true,
      minPasswordLength: 8,
    },
    ...(googleClientId && googleClientSecret
      ? {
          socialProviders: {
            google: {
              clientId: googleClientId,
              clientSecret: googleClientSecret,
            },
          },
        }
      : {}),
    session: {
      expiresIn: 60 * 60 * 24 * 14, // 14 days
      updateAge: 60 * 60 * 24,
    },
    advanced: {
      useSecureCookies: baseURL.startsWith('https://'),
    },
    plugins: [
      jwt({
        jwks: {
          keyPairConfig: { alg: 'RS256' },
        },
        jwt: {
          issuer: baseURL,
          expirationTime: '1h',
          definePayload: ({ user }) => ({
            email: user.email,
            name: user.name,
          }),
        },
      }),
    ],
  });

  return { auth, pool };
}
