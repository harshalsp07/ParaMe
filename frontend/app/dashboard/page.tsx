'use client';

import React, { Suspense, useCallback, useEffect, useState } from 'react';
import Link from 'next/link';
import { useRouter, useSearchParams } from 'next/navigation';
import { useAuth, useUser } from '@clerk/nextjs';
import {
  Activity,
  ArrowRight,
  Bot,
  Camera,
  Check,
  Code,
  Copy,
  Database,
  ExternalLink,
  Loader2,
  MessageSquare,
  Mic,
  Music2,
  Rocket,
  Send,
  Sliders,
} from 'lucide-react';
import { Sidebar } from '@/components/dashboard/Sidebar';
import { BudgetMeter } from '@/components/dashboard/BudgetMeter';
import { Button } from '@/components/ui/button';
import {
  Card,
  CardContent,
  CardDescription,
  CardFooter,
  CardHeader,
  CardTitle,
} from '@/components/ui/card';
import { Badge } from '@/components/ui/badge';
import { Input } from '@/components/ui/input';
import { Textarea } from '@/components/ui/textarea';
import { Label } from '@/components/ui/label';
import { Slider } from '@/components/ui/slider';
import { Separator } from '@/components/ui/separator';
import {
  api,
  type AvatarVersionsResponse,
  type BudgetMetricsResponse,
  type Persona,
  type PublicMetricsResponse,
  type VoiceModelsResponse,
} from '@/lib/api';

type DashTab = 'overview' | 'personality' | 'channels';

function normalizeTab(raw: string | null): DashTab {
  if (raw === 'personality' || raw === 'channels') return raw;
  return 'overview';
}

function DashboardInner() {
  const { user, isLoaded } = useUser();
  const { getToken } = useAuth();
  const router = useRouter();
  const searchParams = useSearchParams();

  const [tab, setTab] = useState<DashTab>(() => normalizeTab(searchParams.get('tab')));
  const [persona, setPersona] = useState<Persona | null>(null);
  const [handle, setHandle] = useState<string>('');
  const [missingPersona, setMissingPersona] = useState(false);
  const [loading, setLoading] = useState(true);

  const [budgetData, setBudgetData] = useState<BudgetMetricsResponse | null>(null);
  const [budgetError, setBudgetError] = useState<string | null>(null);
  const [latency, setLatency] = useState<PublicMetricsResponse | null>(null);
  const [avatarInfo, setAvatarInfo] = useState<AvatarVersionsResponse | null>(null);
  const [voiceInfo, setVoiceInfo] = useState<VoiceModelsResponse | null>(null);

  // Personality Lab state
  const [displayName, setDisplayName] = useState('');
  const [bio, setBio] = useState('');
  const [systemPrompt, setSystemPrompt] = useState('');
  const [humor, setHumor] = useState<number[]>([70]);
  const [formality, setFormality] = useState<number[]>([35]);
  const [verbosity, setVerbosity] = useState<number[]>([50]);
  const [saving, setSaving] = useState(false);
  const [saveNotice, setSaveNotice] = useState<{ ok: boolean; text: string } | null>(null);

  // Live Sample Preview state
  const [previewPrompt, setPreviewPrompt] = useState('Introduce yourself in two sentences.');
  const [previewLoading, setPreviewLoading] = useState(false);
  const [previewReply, setPreviewReply] = useState<string | null>(null);
  const [previewMood, setPreviewMood] = useState<string | null>(null);
  const [previewError, setPreviewError] = useState<string | null>(null);

  // Channels state
  const [copiedSnippet, setCopiedSnippet] = useState(false);

  useEffect(() => {
    setTab(normalizeTab(searchParams.get('tab')));
  }, [searchParams]);

  const handleSelectTab = useCallback(
    (next: DashTab) => {
      setTab(next);
      const url = next === 'overview' ? '/dashboard' : `/dashboard?tab=${next}`;
      router.replace(url, { scroll: false });
    },
    [router]
  );

  useEffect(() => {
    let cancelled = false;

    async function load() {
      if (!isLoaded) return;
      if (!user) {
        setLoading(false);
        return;
      }

      setLoading(true);
      setBudgetError(null);
      const token = await getToken();
      if (!token) {
        if (!cancelled) {
          setBudgetData(null);
          setBudgetError('Authentication token unavailable');
          setHandle('');
          setPersona(null);
          setMissingPersona(false);
          setLoading(false);
        }
        return;
      }

      const [budgetRes, pubMetricsRes] = await Promise.all([
        api.getBudgetMetrics(token),
        api.getPublicMetrics(),
      ]);

      if (cancelled) return;
      if (pubMetricsRes.data) setLatency(pubMetricsRes.data);

      if (budgetRes.error || !budgetRes.data) {
        setBudgetData(null);
        setBudgetError(budgetRes.error || 'Failed to load budget metrics');
        setHandle('');
        setPersona(null);
        setMissingPersona(false);
        setLoading(false);
        return;
      }

      setBudgetData(budgetRes.data);
      const resolvedHandle = budgetRes.data.persona_handle;

      if (!resolvedHandle) {
        setHandle('');
        setPersona(null);
        setMissingPersona(true);
        setLoading(false);
        return;
      }

      setHandle(resolvedHandle);
      const personaRes = await api.getPersona(resolvedHandle);
      if (cancelled) return;

      if (!personaRes.data) {
        setPersona(null);
        setMissingPersona(false);
        setLoading(false);
        return;
      }

      const p = personaRes.data;
      setMissingPersona(false);
      setPersona(p);
      setDisplayName(p.display_name || '');
      setBio(p.bio || '');
      setSystemPrompt(p.system_prompt || '');
      const traits = (p.traits || {}) as Record<string, number>;
      setHumor([Math.round((typeof traits.humor === 'number' ? traits.humor : 0.7) * 100)]);
      setFormality([
        Math.round((typeof traits.formality === 'number' ? traits.formality : 0.35) * 100),
      ]);
      setVerbosity([
        Math.round((typeof traits.verbosity === 'number' ? traits.verbosity : 0.5) * 100),
      ]);

      if (token) {
        const [avRes, voRes] = await Promise.all([
          api.avatars.versions(resolvedHandle, token),
          api.voice.listModels(resolvedHandle, token),
        ]);
        if (!cancelled) {
          if (avRes.data) setAvatarInfo(avRes.data);
          if (voRes.data) setVoiceInfo(voRes.data);
        }
      }

      setLoading(false);
    }

    load();
    return () => {
      cancelled = true;
    };
  }, [user, isLoaded, getToken]);

  const handleSavePersonality = async () => {
    if (!persona) return;
    setSaving(true);
    setSaveNotice(null);
    const token = await getToken();
    if (!token) {
      setSaving(false);
      setSaveNotice({ ok: false, text: 'Session expired. Please sign in again.' });
      return;
    }

    const { error } = await api.updatePersona(
      persona.handle,
      {
        display_name: displayName.trim() || persona.display_name,
        bio,
        system_prompt: systemPrompt,
        traits: {
          ...persona.traits,
          humor: Number((humor[0] / 100).toFixed(2)),
          formality: Number((formality[0] / 100).toFixed(2)),
          verbosity: Number((verbosity[0] / 100).toFixed(2)),
        },
      },
      token
    );

    setSaving(false);
    if (error) {
      setSaveNotice({ ok: false, text: `Save failed: ${error}` });
    } else {
      setPersona((prev) =>
        prev
          ? {
              ...prev,
              display_name: displayName.trim() || prev.display_name,
              bio,
              system_prompt: systemPrompt,
              traits: {
                ...prev.traits,
                humor: humor[0] / 100,
                formality: formality[0] / 100,
                verbosity: verbosity[0] / 100,
              },
            }
          : prev
      );
      setSaveNotice({ ok: true, text: 'Personality & system prompt saved.' });
    }
  };

  const handleRunPreview = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!persona || !previewPrompt.trim()) return;
    setPreviewLoading(true);
    setPreviewError(null);
    setPreviewReply(null);
    setPreviewMood(null);

    const token = await getToken();
    const { data, error } = await api.chat(
      {
        persona_handle: persona.handle,
        message: previewPrompt.trim(),
        channel: 'web',
        draft_personality: {
          humor: Number((humor[0] / 100).toFixed(2)),
          formality: Number((formality[0] / 100).toFixed(2)),
          verbosity: Number((verbosity[0] / 100).toFixed(2)),
        },
        draft_system_prompt: systemPrompt,
      },
      token
    );

    setPreviewLoading(false);
    if (error || !data) {
      setPreviewError(error || 'Preview request failed.');
      return;
    }
    setPreviewReply(data.reply);
    setPreviewMood(data.mood);
  };

  const appUrl = process.env.NEXT_PUBLIC_APP_URL || 'https://parame.harshalsp.com';
  const embedScript = `<script src="${appUrl}/widget.js" data-twin="${handle || 'harshal'}"></script>`;

  const copyEmbed = () => {
    navigator.clipboard.writeText(embedScript);
    setCopiedSnippet(true);
    setTimeout(() => setCopiedSnippet(false), 2000);
  };

  if (!isLoaded || loading) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-void text-ink-primary">
        <div className="flex items-center gap-3 font-mono text-xs uppercase tracking-[0.08em] text-ink-secondary">
          <Loader2 className="h-4 w-4 animate-spin text-signal" />
          <span>Loading Operate console…</span>
        </div>
      </div>
    );
  }

  if (!user) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-void p-6 text-ink-primary">
        <Card className="w-full max-w-sm">
          <CardHeader>
            <CardTitle>Sign In Required</CardTitle>
            <CardDescription>
              Authenticate to manage your ParaMe digital twin.
            </CardDescription>
          </CardHeader>
          <CardFooter>
            <Link href="/sign-in" className="caliper-btn-signal w-full">
              <span>Sign In</span>
              <ArrowRight className="h-3.5 w-3.5" />
            </Link>
          </CardFooter>
        </Card>
      </div>
    );
  }

  const activeAvatar = avatarInfo?.versions?.find((v) => v.is_active) ?? null;
  const activeVoiceVer = voiceInfo?.active_voice_version ?? 0;
  const activeVoiceModels = (voiceInfo?.models ?? []).filter((m) => m.active);
  const email = user.primaryEmailAddress?.emailAddress || null;

  return (
    <div className="flex min-h-screen flex-col bg-void text-ink-primary lg:flex-row">
      <Sidebar
        active={tab}
        handle={handle || null}
        email={email}
        onSelectTab={handleSelectTab}
      />

      <div className="flex-1 min-w-0">
        <header className="border-b border-hairline bg-void px-6 py-4">
          <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-3">
            <div>
              <div className="caliper-label">
                Operate / {tab === 'overview' ? 'Overview' : tab === 'personality' ? 'Personality Lab' : 'Channels'}
              </div>
              <h1 className="mt-1 text-xl font-semibold tracking-tight text-ink-primary">
                {persona?.display_name || user.firstName || 'Creator Console'}
              </h1>
            </div>

            <div className="flex items-center gap-2">
              {handle && (
                <Link
                  href={`/u/${handle}`}
                  target="_blank"
                  className="caliper-btn-ghost"
                >
                  <span>Live Twin</span>
                  <ExternalLink className="h-3.5 w-3.5" />
                </Link>
              )}
              <Link href="/dashboard/onboarding" className="caliper-btn-signal">
                <Rocket className="h-3.5 w-3.5" />
                <span>{missingPersona ? 'Create Twin' : 'Onboarding'}</span>
              </Link>
            </div>
          </div>
        </header>

        <main className="mx-auto max-w-6xl space-y-6 p-6">
          {missingPersona && (
            <Card className="border-signal bg-signal-wash">
              <CardHeader>
                <CardTitle>No Digital Twin Yet</CardTitle>
                <CardDescription className="text-ink-primary">
                  Create your persona handle to unlock Face Studio, Voice Studio, Memory Vault, and Personality controls. Starts immediately on default GLB + T3 Edge-TTS.
                </CardDescription>
              </CardHeader>
              <CardFooter>
                <Link href="/dashboard/onboarding" className="caliper-btn-signal">
                  <span>Start Onboarding</span>
                  <ArrowRight className="h-3.5 w-3.5" />
                </Link>
              </CardFooter>
            </Card>
          )}

          {tab === 'overview' && (
            <div className="space-y-6">
              {/* Top KPI row */}
              <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
                <Card>
                  <CardHeader className="pb-2">
                    <div className="flex items-center justify-between">
                      <span className="caliper-label">Conversations</span>
                      <MessageSquare className="h-3.5 w-3.5 text-ink-muted" />
                    </div>
                  </CardHeader>
                  <CardContent>
                    <div className="font-mono text-2xl font-medium tabular-nums text-ink-primary">
                      {budgetData ? budgetData.counts.conversations : '—'}
                    </div>
                    <p className="mt-1 font-mono text-[10px] uppercase tracking-[0.06em] text-ink-muted">
                      Unique sessions
                    </p>
                  </CardContent>
                </Card>

                <Card>
                  <CardHeader className="pb-2">
                    <div className="flex items-center justify-between">
                      <span className="caliper-label">Songs</span>
                      <Music2 className="h-3.5 w-3.5 text-ink-muted" />
                    </div>
                  </CardHeader>
                  <CardContent>
                    <div className="font-mono text-2xl font-medium tabular-nums text-ink-primary">
                      {budgetData ? budgetData.counts.songs : '—'}
                    </div>
                    <Link
                      href="/dashboard/songs"
                      className="mt-1 inline-flex items-center gap-1 font-mono text-[10px] uppercase tracking-[0.06em] text-signal hover:underline"
                    >
                      Open vault <ArrowRight className="h-3 w-3" />
                    </Link>
                  </CardContent>
                </Card>

                <Card>
                  <CardHeader className="pb-2">
                    <div className="flex items-center justify-between">
                      <span className="caliper-label">Memories</span>
                      <Database className="h-3.5 w-3.5 text-ink-muted" />
                    </div>
                  </CardHeader>
                  <CardContent>
                    <div className="font-mono text-2xl font-medium tabular-nums text-ink-primary">
                      {budgetData ? budgetData.counts.memories : '—'}
                    </div>
                    <Link
                      href="/dashboard/memories"
                      className="mt-1 inline-flex items-center gap-1 font-mono text-[10px] uppercase tracking-[0.06em] text-signal hover:underline"
                    >
                      Manage RAG <ArrowRight className="h-3 w-3" />
                    </Link>
                  </CardContent>
                </Card>

                <Card>
                  <CardHeader className="pb-2">
                    <div className="flex items-center justify-between">
                      <span className="caliper-label">Measured Latency</span>
                      <Activity className="h-3.5 w-3.5 text-state-live" />
                    </div>
                  </CardHeader>
                  <CardContent>
                    {latency && latency.p50_ms !== null ? (
                      <>
                        <div className="font-mono text-2xl font-medium tabular-nums text-ink-primary">
                          {Math.round(latency.p50_ms)} ms
                        </div>
                        <p className="mt-1 font-mono text-[10px] uppercase tracking-[0.06em] text-ink-muted tabular-nums">
                          P95 {latency.p95_ms !== null ? `${Math.round(latency.p95_ms)} ms` : '—'} · N={latency.sample_count}
                        </p>
                      </>
                    ) : (
                      <>
                        <div className="font-mono text-lg font-medium text-ink-secondary">
                          Collecting
                        </div>
                        <p className="mt-1 font-mono text-[10px] uppercase tracking-[0.06em] text-ink-muted tabular-nums">
                          {latency?.sample_count ?? 0}/10 samples (30d)
                        </p>
                      </>
                    )}
                  </CardContent>
                </Card>
              </div>

              {/* Budget + Active Models */}
              <div className="grid gap-4 lg:grid-cols-3">
                <BudgetMeter
                  className="lg:col-span-2"
                  provider={budgetData?.provider || 'modal'}
                  spentCents={budgetData ? budgetData.spent_cents : null}
                  capCents={budgetData ? budgetData.cap_cents : null}
                  restricted={budgetData?.scope === 'restricted'}
                  error={budgetError}
                />

                <Card>
                  <CardHeader>
                    <CardTitle>Active Studio Builds</CardTitle>
                    <CardDescription>Live face &amp; voice versions</CardDescription>
                  </CardHeader>
                  <CardContent className="space-y-4">
                    <div className="flex items-center justify-between gap-2">
                      <div>
                        <div className="caliper-label">Face Version</div>
                        <div className="mt-0.5 font-mono text-xs text-ink-primary">
                          {activeAvatar
                            ? `v${activeAvatar.version} · ${activeAvatar.kind.toUpperCase()}`
                            : 'Default GLB'}
                        </div>
                      </div>
                      <Link href="/dashboard/face" className="caliper-btn-ghost px-3 py-1.5 text-[11px]">
                        <Camera className="h-3.5 w-3.5" />
                        <span>Studio</span>
                      </Link>
                    </div>
                    <Separator />
                    <div className="flex items-center justify-between gap-2">
                      <div>
                        <div className="caliper-label">Voice Version</div>
                        <div className="mt-0.5 font-mono text-xs text-ink-primary">
                          {activeVoiceVer > 0
                            ? `v${activeVoiceVer} · ${activeVoiceModels.length} tier${activeVoiceModels.length === 1 ? '' : 's'}`
                            : 'T3 Edge-TTS'}
                        </div>
                      </div>
                      <Link href="/dashboard/voice" className="caliper-btn-ghost px-3 py-1.5 text-[11px]">
                        <Mic className="h-3.5 w-3.5" />
                        <span>Studio</span>
                      </Link>
                    </div>
                  </CardContent>
                </Card>
              </div>
            </div>
          )}

          {tab === 'personality' && (
            <div className="grid gap-6 lg:grid-cols-5">
              <Card className="lg:col-span-3">
                <CardHeader>
                  <div className="flex items-center justify-between gap-3">
                    <div>
                      <CardTitle className="flex items-center gap-2">
                        <Sliders className="h-4 w-4 text-signal" />
                        Personality Lab
                      </CardTitle>
                      <CardDescription>
                        Tune traits and system prompt. Preview unsaved drafts live before publishing.
                      </CardDescription>
                    </div>
                    <Badge variant="secondary">Draft Live</Badge>
                  </div>
                </CardHeader>
                <CardContent className="space-y-5">
                  <div className="grid gap-4 sm:grid-cols-2">
                    <div className="space-y-2">
                      <Label htmlFor="dash-display-name">Display Name</Label>
                      <Input
                        id="dash-display-name"
                        value={displayName}
                        onChange={(e) => setDisplayName(e.target.value)}
                      />
                    </div>
                    <div className="space-y-2">
                      <Label htmlFor="dash-bio">Public Bio</Label>
                      <Input
                        id="dash-bio"
                        value={bio}
                        onChange={(e) => setBio(e.target.value)}
                      />
                    </div>
                  </div>

                  <Separator />

                  <div className="space-y-4">
                    <div className="space-y-2">
                      <div className="flex justify-between font-mono text-[11px] uppercase tracking-[0.06em]">
                        <Label htmlFor="trait-humor">Humor</Label>
                        <span className="tabular-nums text-signal">{humor[0]}%</span>
                      </div>
                      <Slider
                        id="trait-humor"
                        value={humor}
                        onValueChange={setHumor}
                        min={0}
                        max={100}
                      />
                    </div>
                    <div className="space-y-2">
                      <div className="flex justify-between font-mono text-[11px] uppercase tracking-[0.06em]">
                        <Label htmlFor="trait-formality">Formality</Label>
                        <span className="tabular-nums text-signal">{formality[0]}%</span>
                      </div>
                      <Slider
                        id="trait-formality"
                        value={formality}
                        onValueChange={setFormality}
                        min={0}
                        max={100}
                      />
                    </div>
                    <div className="space-y-2">
                      <div className="flex justify-between font-mono text-[11px] uppercase tracking-[0.06em]">
                        <Label htmlFor="trait-verbosity">Verbosity</Label>
                        <span className="tabular-nums text-signal">{verbosity[0]}%</span>
                      </div>
                      <Slider
                        id="trait-verbosity"
                        value={verbosity}
                        onValueChange={setVerbosity}
                        min={0}
                        max={100}
                      />
                    </div>
                  </div>

                  <div className="space-y-2">
                    <Label htmlFor="dash-system-prompt">System Prompt</Label>
                    <Textarea
                      id="dash-system-prompt"
                      rows={6}
                      className="font-mono leading-relaxed"
                      value={systemPrompt}
                      onChange={(e) => setSystemPrompt(e.target.value)}
                      placeholder="Describe how your twin thinks, speaks, and references memories…"
                    />
                  </div>

                  {saveNotice && (
                    <div
                      className="rounded-control border px-3 py-2 font-mono text-[11px]"
                      style={{
                        borderColor: saveNotice.ok ? 'var(--state-live)' : 'var(--state-error)',
                        color: saveNotice.ok ? 'var(--state-live)' : 'var(--state-error)',
                        backgroundColor: saveNotice.ok
                          ? 'color-mix(in srgb, var(--state-live) 10%, transparent)'
                          : 'color-mix(in srgb, var(--state-error) 10%, transparent)',
                      }}
                    >
                      {saveNotice.text}
                    </div>
                  )}
                </CardContent>
                <CardFooter>
                  <Button
                    onClick={handleSavePersonality}
                    disabled={saving || !persona}
                    className="w-full"
                  >
                    {saving ? <Loader2 className="h-4 w-4 animate-spin" /> : <Check className="h-4 w-4" />}
                    <span>{saving ? 'Saving…' : 'Save Personality'}</span>
                  </Button>
                </CardFooter>
              </Card>

              <Card className="lg:col-span-2 flex flex-col">
                <CardHeader>
                  <CardTitle>Live Sample Preview</CardTitle>
                  <CardDescription>
                    Calls <code className="font-mono text-ink-primary">POST /api/twin/chat</code> with unsaved draft traits. Does not log to analytics.
                  </CardDescription>
                </CardHeader>
                <CardContent className="flex-1 space-y-4">
                  <form onSubmit={handleRunPreview} className="space-y-3">
                    <div className="space-y-2">
                      <Label htmlFor="preview-prompt">Test Message</Label>
                      <Textarea
                        id="preview-prompt"
                        rows={3}
                        value={previewPrompt}
                        onChange={(e) => setPreviewPrompt(e.target.value)}
                        placeholder="Ask your draft twin a question…"
                      />
                    </div>
                    <Button
                      type="submit"
                      variant="ghost"
                      disabled={previewLoading || !persona || !previewPrompt.trim()}
                      className="w-full"
                    >
                      {previewLoading ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                      ) : (
                        <Send className="h-3.5 w-3.5" />
                      )}
                      <span>{previewLoading ? 'Sampling…' : 'Run Draft Preview'}</span>
                    </Button>
                  </form>

                  {previewError && (
                    <div
                      className="rounded-control border p-3 text-xs"
                      style={{
                        borderColor: 'var(--state-error)',
                        color: 'var(--state-error)',
                        backgroundColor: 'color-mix(in srgb, var(--state-error) 10%, transparent)',
                      }}
                    >
                      {previewError}
                    </div>
                  )}

                  {previewReply && (
                    <div className="space-y-2 rounded-control border border-hairline bg-well p-3.5">
                      <div className="flex items-center justify-between">
                        <span className="caliper-label">Draft Reply</span>
                        {previewMood && <Badge variant="default">{previewMood}</Badge>}
                      </div>
                      <p className="text-xs leading-relaxed text-ink-primary">{previewReply}</p>
                    </div>
                  )}
                </CardContent>
              </Card>
            </div>
          )}

          {tab === 'channels' && (
            <div className="space-y-6">
              <Card>
                <CardHeader>
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <div>
                      <CardTitle className="flex items-center gap-2">
                        <Code className="h-4 w-4 text-signal" />
                        Embeddable Web Widget
                      </CardTitle>
                      <CardDescription>
                        Drop your digital twin onto any website with a single script tag.
                      </CardDescription>
                    </div>
                    <Button onClick={copyEmbed} size="sm">
                      {copiedSnippet ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
                      <span>{copiedSnippet ? 'Copied' : 'Copy Script'}</span>
                    </Button>
                  </div>
                </CardHeader>
                <CardContent>
                  <div className="overflow-x-auto rounded-control border border-hairline bg-well p-3.5 font-mono text-xs text-ink-primary">
                    <code>{embedScript}</code>
                  </div>
                </CardContent>
              </Card>

              <div className="grid gap-4 md:grid-cols-2">
                <Card>
                  <CardHeader>
                    <div className="flex items-center justify-between gap-2">
                      <CardTitle className="flex items-center gap-2">
                        <Bot className="h-4 w-4 text-ink-muted" />
                        Telegram &amp; Live Takeover
                      </CardTitle>
                      <Badge variant="success">Active</Badge>
                    </div>
                  </CardHeader>
                  <CardContent>
                    <p className="text-xs leading-relaxed text-ink-secondary">
                      Transcribes incoming voice notes and pings your Telegram with a one-click takeover console link whenever VIP or contract topics arise.
                    </p>
                  </CardContent>
                </Card>

                <Card>
                  <CardHeader>
                    <div className="flex items-center justify-between gap-2">
                      <CardTitle className="flex items-center gap-2">
                        <MessageSquare className="h-4 w-4 text-ink-muted" />
                        WhatsApp Cloud API
                      </CardTitle>
                      <Badge variant="secondary">Configured</Badge>
                    </div>
                  </CardHeader>
                  <CardContent>
                    <p className="text-xs leading-relaxed text-ink-secondary">
                      Responds to inbound service conversations through the Meta Cloud API webhook with full RAG memory recall.
                    </p>
                  </CardContent>
                </Card>
              </div>
            </div>
          )}
        </main>
      </div>
    </div>
  );
}

export default function DashboardPage() {
  return (
    <Suspense
      fallback={
        <div className="flex min-h-screen items-center justify-center bg-void text-ink-primary">
          <Loader2 className="h-5 w-5 animate-spin text-signal" />
        </div>
      }
    >
      <DashboardInner />
    </Suspense>
  );
}
