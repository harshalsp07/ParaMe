'use client';

import React, { useState } from 'react';
import Link from 'next/link';
import { useAuth, useUser } from '@/lib/auth-client';
import {
  ArrowLeft,
  ArrowRight,
  Camera,
  Check,
  Loader2,
  Mic,
  Rocket,
} from 'lucide-react';
import { Button } from '@/components/ui/button';
import {
  Card,
  CardContent,
  CardDescription,
  CardFooter,
  CardHeader,
  CardTitle,
} from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Textarea } from '@/components/ui/textarea';
import { Label } from '@/components/ui/label';
import { Badge } from '@/components/ui/badge';
import { api } from '@/lib/api';

const HANDLE_RE = /^[a-z0-9][a-z0-9_-]{0,49}$/;
const DEFAULT_AVATAR_URL = '/models/default-avatar.glb';

export default function OnboardingPage() {
  const { user } = useUser();
  const { getToken } = useAuth();

  const [handle, setHandle] = useState(user?.username || '');
  const [displayName, setDisplayName] = useState(user?.firstName || '');
  const [bio, setBio] = useState('');
  const [systemPrompt, setSystemPrompt] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [createdHandle, setCreatedHandle] = useState<string | null>(null);

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);

    const cleanHandle = handle.trim().toLowerCase();
    if (!HANDLE_RE.test(cleanHandle)) {
      setError('Handle must be 1–50 lowercase letters, digits, hyphens, or underscores.');
      return;
    }

    const token = await getToken();
    if (!token) {
      setError('Please sign in to create your digital twin.');
      return;
    }

    setSubmitting(true);
    const { data, error: apiError } = await api.createPersona(
      {
        handle: cleanHandle,
        display_name: displayName.trim() || cleanHandle,
        bio: bio.trim(),
        system_prompt:
          systemPrompt.trim() ||
          `You are the authentic AI digital twin of ${displayName.trim() || cleanHandle}.`,
        avatar_glb_url: DEFAULT_AVATAR_URL,
        is_public: true,
      },
      token
    );
    setSubmitting(false);

    if (apiError || !data) {
      setError(apiError || 'Unable to create persona right now.');
      return;
    }

    setCreatedHandle(data.handle || cleanHandle);
  };

  return (
    <div className="min-h-screen bg-void text-ink-primary flex flex-col">
      <header className="border-b border-hairline bg-chassis px-6 py-4">
        <div className="mx-auto flex max-w-2xl items-center justify-between">
          <Link href="/dashboard" className="inline-flex items-center gap-2 font-mono text-[11px] uppercase tracking-[0.06em] text-ink-secondary hover:text-ink-primary">
            <ArrowLeft className="h-3.5 w-3.5" />
            <span>Back to Operate</span>
          </Link>
          <Badge variant="default">Onboarding</Badge>
        </div>
      </header>

      <main className="mx-auto flex w-full max-w-2xl flex-1 flex-col justify-center p-6">
        {createdHandle ? (
          <Card>
            <CardHeader>
              <div className="flex items-center gap-2">
                <span
                  className="inline-flex h-7 w-7 items-center justify-center rounded-control border"
                  style={{
                    borderColor: 'var(--state-live)',
                    color: 'var(--state-live)',
                    backgroundColor: 'color-mix(in srgb, var(--state-live) 12%, transparent)',
                  }}
                >
                  <Check className="h-4 w-4" />
                </span>
                <CardTitle>Twin Created: @{createdHandle}</CardTitle>
              </div>
              <CardDescription>
                Your twin is live on the default GLB avatar and T3 Edge-TTS voice right now. Optionally customize your face and voice in the studios below, or skip straight to the console.
              </CardDescription>
            </CardHeader>
            <CardContent className="grid gap-3 sm:grid-cols-2">
              <Link
                href="/dashboard/interview"
                className="flex flex-col gap-2 rounded-control border border-signal bg-signal-wash p-4 transition-colors hover:border-signal-hover sm:col-span-2"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="text-sm font-semibold text-ink-primary">
                    Start core interview
                  </span>
                  <ArrowRight className="h-4 w-4 text-signal" aria-hidden="true" />
                </div>
                <p className="text-xs text-ink-secondary">
                  Answer 6 quick prompts to lock in your core values, voice cadence, and strict
                  boundaries before publishing.
                </p>
              </Link>
              <Link
                href="/dashboard/face"
                className="flex flex-col gap-2 rounded-control border border-hairline bg-well p-4 transition-colors hover:border-signal"
              >
                <Camera className="h-4 w-4 text-signal" />
                <div className="text-sm font-medium text-ink-primary">Face Studio</div>
                <p className="text-xs text-ink-secondary">
                  Upload a portrait for Gaussian splat reconstruction or link a custom GLB.
                </p>
              </Link>
              <Link
                href="/dashboard/voice"
                className="flex flex-col gap-2 rounded-control border border-hairline bg-well p-4 transition-colors hover:border-signal"
              >
                <Mic className="h-4 w-4 text-signal" />
                <div className="text-sm font-medium text-ink-primary">Consent &amp; Voice Studio</div>
                <p className="text-xs text-ink-secondary">
                  Complete biometric consent verification (ECAPA-TDNN ≥ 0.65) and record guided takes.
                </p>
              </Link>
            </CardContent>
            <CardFooter className="flex flex-wrap justify-between gap-3">
              <Link href={`/u/${createdHandle}`} className="caliper-btn-ghost">
                <span>View /u/{createdHandle}</span>
              </Link>
              <Link href="/dashboard" className="caliper-btn-signal">
                <span>Skip to Operate</span>
                <ArrowRight className="h-3.5 w-3.5" />
              </Link>
            </CardFooter>
          </Card>
        ) : (
          <form onSubmit={handleCreate}>
            <Card>
              <CardHeader>
                <div className="caliper-label">Step 1 · Persona Identity</div>
                <CardTitle className="text-xl">Create Your Digital Twin</CardTitle>
                <CardDescription>
                  Starts immediately with the default GLB avatar and T3 Edge-TTS voice — you can upgrade face and voice later in Face Studio &amp; Voice Studio.
                </CardDescription>
              </CardHeader>

              <CardContent className="space-y-4">
                <div className="grid gap-4 sm:grid-cols-2">
                  <div className="space-y-2">
                    <Label htmlFor="onboarding-handle">Handle</Label>
                    <Input
                      id="onboarding-handle"
                      required
                      value={handle}
                      onChange={(e) => setHandle(e.target.value)}
                      placeholder="harshal"
                    />
                  </div>
                  <div className="space-y-2">
                    <Label htmlFor="onboarding-display-name">Display Name</Label>
                    <Input
                      id="onboarding-display-name"
                      required
                      value={displayName}
                      onChange={(e) => setDisplayName(e.target.value)}
                      placeholder="Harshal"
                    />
                  </div>
                </div>

                <div className="space-y-2">
                  <Label htmlFor="onboarding-bio">Bio</Label>
                  <Textarea
                    id="onboarding-bio"
                    rows={3}
                    value={bio}
                    onChange={(e) => setBio(e.target.value)}
                    placeholder="Short public intro shown on your twin stage…"
                  />
                </div>

                <div className="space-y-2">
                  <Label htmlFor="onboarding-system-prompt">System Prompt (Optional)</Label>
                  <Textarea
                    id="onboarding-system-prompt"
                    rows={4}
                    className="font-mono"
                    value={systemPrompt}
                    onChange={(e) => setSystemPrompt(e.target.value)}
                    placeholder="Describe how your twin speaks, thinks, and greets visitors…"
                  />
                </div>

                <div className="grid gap-2 rounded-control border border-hairline bg-well p-3 sm:grid-cols-2 text-xs text-ink-secondary">
                  <div className="flex items-center gap-2">
                    <Camera className="h-3.5 w-3.5 text-ink-muted" />
                    <span>Default 3D GLB (skip allowed)</span>
                  </div>
                  <div className="flex items-center gap-2">
                    <Mic className="h-3.5 w-3.5 text-ink-muted" />
                    <span>T3 Edge-TTS ready immediately</span>
                  </div>
                </div>

                {error && (
                  <div
                    role="alert"
                    className="rounded-control border px-3 py-2 text-xs"
                    style={{
                      borderColor: 'var(--state-error)',
                      color: 'var(--state-error)',
                      backgroundColor: 'color-mix(in srgb, var(--state-error) 10%, transparent)',
                    }}
                  >
                    {error}
                  </div>
                )}
              </CardContent>

              <CardFooter className="flex items-center justify-between gap-3">
                <Link href="/dashboard" className="caliper-btn-ghost">
                  Cancel
                </Link>
                <Button type="submit" disabled={submitting}>
                  {submitting ? (
                    <Loader2 className="h-4 w-4 animate-spin" />
                  ) : (
                    <Rocket className="h-4 w-4" />
                  )}
                  <span>{submitting ? 'Creating…' : 'Create Twin'}</span>
                </Button>
              </CardFooter>
            </Card>
          </form>
        )}
      </main>
    </div>
  );
}
