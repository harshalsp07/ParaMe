'use client';

import React, { useState } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { ArrowRight, Eye, EyeOff, Loader2 } from 'lucide-react';
import { authClient, clearCachedAuthToken } from '@/lib/auth-client';
import { BrandWordmark } from '@/components/BrandMark';
import { GoogleAuthButton } from '@/components/auth/GoogleAuthButton';

export default function SignUpPage() {
  const router = useRouter();

  const [name, setName] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    if (password.length < 8) {
      setError('Password must be at least 8 characters.');
      return;
    }
    setSubmitting(true);
    try {
      clearCachedAuthToken();
      const result = await authClient.signUp.email({
        name: name.trim(),
        email: email.trim(),
        password,
      });
      if (result.error) {
        setError(result.error.message || 'Could not create your account. Try another email.');
        return;
      }
      router.push('/dashboard/onboarding');
      router.refresh();
    } catch {
      setError('Unable to reach authentication service. Please try again.');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="min-h-screen bg-void caliper-dot-grid text-ink-primary flex flex-col justify-between px-6 py-8">
      <header className="mx-auto flex w-full max-w-5xl items-center justify-between">
        <Link href="/" className="inline-flex items-center">
          <BrandWordmark markSize={26} />
        </Link>
        <Link
          href="/sign-in"
          className="text-xs font-medium text-ink-secondary transition-colors hover:text-ink-primary"
        >
          Sign in
        </Link>
      </header>

      <main className="mx-auto my-12 w-full max-w-[420px] rounded-[var(--radius-card)] border border-strong bg-chassis p-8 shadow-[var(--shadow-floating)]">
        <div className="space-y-2 mb-7">
          <h1 className="text-2xl font-semibold tracking-tight text-ink-primary">
            Create your ParaMe account
          </h1>
          <p className="text-sm text-ink-secondary">
            Start with a working browser twin, then add your face and voice when ready.
          </p>
        </div>

        <div className="space-y-5">
          <GoogleAuthButton
            callbackURL="/dashboard/onboarding"
            label="Sign up with Google"
            onError={(msg) => setError(msg)}
          />

          <div className="flex items-center gap-3">
            <span className="h-px flex-1 bg-hairline" aria-hidden="true" />
            <span className="font-mono text-[11px] uppercase tracking-[0.08em] text-ink-muted">or</span>
            <span className="h-px flex-1 bg-hairline" aria-hidden="true" />
          </div>

          <form onSubmit={handleSubmit} className="space-y-5">
          <div className="space-y-2">
            <label htmlFor="signup-name" className="block text-xs font-medium text-ink-secondary">
              Name
            </label>
            <input
              id="signup-name"
              name="name"
              type="text"
              autoComplete="name"
              required
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="Your name"
              className="w-full rounded-control border border-hairline bg-well px-3.5 py-2.5 text-sm text-ink-primary placeholder:text-ink-muted transition-colors focus-visible:border-signal focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-signal"
            />
          </div>

          <div className="space-y-2">
            <label htmlFor="signup-email" className="block text-xs font-medium text-ink-secondary">
              Email
            </label>
            <input
              id="signup-email"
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
              htmlFor="signup-password"
              className="block text-xs font-medium text-ink-secondary"
            >
              Password
            </label>
            <div className="relative">
              <input
                id="signup-password"
                name="password"
                type={showPassword ? 'text' : 'password'}
                autoComplete="new-password"
                required
                minLength={8}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="At least 8 characters"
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
                <span>Create account</span>
                <ArrowRight className="h-4 w-4" />
              </>
            )}
          </button>
        </form>
        </div>

        <p className="mt-6 text-center text-xs text-ink-secondary">
          Already have an account?{' '}
          <Link
            href="/sign-in"
            className="font-medium text-signal underline-offset-4 hover:underline"
          >
            Sign in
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
