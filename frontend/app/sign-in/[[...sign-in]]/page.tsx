'use client';

import React, { Suspense, useState } from 'react';
import Link from 'next/link';
import { useRouter, useSearchParams } from 'next/navigation';
import { ArrowRight, Eye, EyeOff, Loader2 } from 'lucide-react';
import { authClient, clearCachedAuthToken } from '@/lib/auth-client';
import { BrandWordmark } from '@/components/BrandMark';
import { GoogleAuthButton } from '@/components/auth/GoogleAuthButton';

function sanitizeNextPath(raw: string | null): string {
  if (!raw || !raw.startsWith('/') || raw.startsWith('//')) {
    return '/dashboard';
  }
  return raw;
}

function SignInForm() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const nextPath = sanitizeNextPath(searchParams.get('next'));

  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      clearCachedAuthToken();
      const result = await authClient.signIn.email({
        email: email.trim(),
        password,
      });
      if (result.error) {
        setError(result.error.message || 'Check your email and password and try again.');
        return;
      }
      router.push(nextPath);
      router.refresh();
    } catch {
      setError('Unable to reach authentication service. Please try again.');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="space-y-5">
      <GoogleAuthButton callbackURL={nextPath} onError={(msg) => setError(msg)} />

      <div className="flex items-center gap-3">
        <span className="h-px flex-1 bg-hairline" aria-hidden="true" />
        <span className="font-mono text-[11px] uppercase tracking-[0.08em] text-ink-muted">or</span>
        <span className="h-px flex-1 bg-hairline" aria-hidden="true" />
      </div>

      <form onSubmit={handleSubmit} className="space-y-5">
      <div className="space-y-2">
        <label htmlFor="signin-email" className="block text-xs font-medium text-ink-secondary">
          Email
        </label>
        <input
          id="signin-email"
          name="email"
          type="email"
          autoComplete="email"
          spellCheck={false}
          required
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          placeholder="you@domain.com"
          className="w-full rounded-control border border-hairline bg-well px-3.5 py-2.5 text-sm text-ink-primary placeholder:text-ink-muted transition-colors focus-visible:border-signal focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-signal"
        />
      </div>

      <div className="space-y-2">
        <label
          htmlFor="signin-password"
          className="block text-xs font-medium text-ink-secondary"
        >
          Password
        </label>
        <div className="relative">
          <input
            id="signin-password"
            name="password"
            type={showPassword ? 'text' : 'password'}
            autoComplete="current-password"
            required
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            placeholder="Enter your password"
            className="w-full rounded-control border border-hairline bg-well px-3.5 py-2.5 pr-10 text-sm text-ink-primary placeholder:text-ink-muted transition-colors focus-visible:border-signal focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-signal"
          />
          <button
            type="button"
            onClick={() => setShowPassword((prev) => !prev)}
            aria-label={showPassword ? 'Hide password' : 'Show password'}
            className="absolute right-2.5 top-1/2 -translate-y-1/2 rounded-badge p-1 text-ink-muted hover:text-ink-primary"
          >
            {showPassword ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
          </button>
        </div>
      </div>

      {error && (
        <div
          role="alert"
          className="rounded-control border border-[color-mix(in_srgb,var(--state-error)_45%,transparent)] bg-[color-mix(in_srgb,var(--state-error)_10%,transparent)] px-3.5 py-2.5 text-xs text-state-error"
        >
          {error}
        </div>
      )}

      <button
        type="submit"
        disabled={submitting}
        className="caliper-btn-signal w-full py-3 text-sm"
      >
        {submitting ? (
          <Loader2 className="h-4 w-4 animate-spin" />
        ) : (
          <>
            <span>Sign in</span>
            <ArrowRight className="h-4 w-4" />
          </>
        )}
      </button>
    </form>
    </div>
  );
}

export default function SignInPage() {
  return (
    <div className="min-h-screen bg-void caliper-dot-grid text-ink-primary flex flex-col justify-between px-6 py-8">
      <header className="mx-auto flex w-full max-w-5xl items-center justify-between">
        <Link href="/" className="inline-flex items-center">
          <BrandWordmark markSize={26} />
        </Link>
        <Link
          href="/sign-up"
          className="text-xs font-medium text-ink-secondary transition-colors hover:text-ink-primary"
        >
          Create account
        </Link>
      </header>

      <main className="mx-auto my-12 w-full max-w-[420px] rounded-[var(--radius-card)] border border-strong bg-chassis p-8 shadow-[var(--shadow-floating)]">
        <div className="space-y-2 mb-7">
          <h1 className="text-2xl font-semibold tracking-tight text-ink-primary">
            Sign in to ParaMe
          </h1>
          <p className="text-sm text-ink-secondary">
            Manage your digital twin, voice takes, memories, and live channels.
          </p>
        </div>

        <Suspense
          fallback={
            <div className="flex items-center justify-center py-12">
              <Loader2 className="h-5 w-5 animate-spin text-signal" />
            </div>
          }
        >
          <SignInForm />
        </Suspense>

        <p className="mt-6 text-center text-xs text-ink-secondary">
          New to ParaMe?{' '}
          <Link
            href="/sign-up"
            className="font-medium text-signal underline-offset-4 hover:underline"
          >
            Create your account
          </Link>
        </p>
      </main>

      <footer className="mx-auto flex w-full max-w-5xl items-center justify-between text-xs text-ink-muted">
        <span>ParaMe</span>
        <Link href="/u/harshal" className="hover:text-ink-primary transition-colors">
          Try the live twin
        </Link>
      </footer>
    </div>
  );
}
