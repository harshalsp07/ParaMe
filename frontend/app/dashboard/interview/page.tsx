'use client';

import React, { useCallback, useEffect, useRef, useState } from 'react';
import Link from 'next/link';
import { useAuth, useUser } from '@/lib/auth-client';
import {
  ArrowRight,
  Check,
  Loader2,
  Mic,
  MicOff,
  Pin,
  RotateCcw,
  Sparkles,
  Trash2,
} from 'lucide-react';
import { Sidebar } from '@/components/dashboard/Sidebar';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Textarea } from '@/components/ui/textarea';
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card';
import {
  api,
  type InterviewChapterMeta,
  type InterviewCoverage,
  type InterviewPrompt,
  type InterviewSession,
  type InterviewSynthesizeResponse,
  type MemCellDraftPayload,
} from '@/lib/api';

type InterviewMode = 'quick' | 'deep' | 'drilldown';

const DEFAULT_CHAPTERS: InterviewChapterMeta[] = [
  { id: 'core_values', label: 'Core values' },
  { id: 'origin', label: 'Origin' },
  { id: 'craft_now', label: 'Craft now' },
  { id: 'stances', label: 'Stances' },
  { id: 'voice', label: 'Voice' },
  { id: 'boundaries', label: 'Boundaries' },
];

type SpeechRecognitionLike = {
  continuous: boolean;
  interimResults: boolean;
  lang: string;
  onresult: ((ev: { results: ArrayLike<{ 0: { transcript: string } }> }) => void) | null;
  onerror: (() => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
};

export default function InterviewDashboardPage() {
  const { user, isLoaded } = useUser();
  const { getToken } = useAuth();

  const [handle, setHandle] = useState('');
  const [loading, setLoading] = useState(true);
  const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null);

  const [chapters, setChapters] = useState<InterviewChapterMeta[]>(DEFAULT_CHAPTERS);
  const [session, setSession] = useState<InterviewSession | null>(null);
  const [coverage, setCoverage] = useState<InterviewCoverage | null>(null);
  const [activePrompt, setActivePrompt] = useState<InterviewPrompt | null>(null);
  const [pulsePrompt, setPulsePrompt] = useState<InterviewPrompt | null>(null);

  const [answerText, setAnswerText] = useState('');
  const [selectedChoice, setSelectedChoice] = useState<string | null>(null);
  const [visibility, setVisibility] = useState<'public' | 'owner_only'>('public');
  const [isPinned, setIsPinned] = useState(true);
  const [reviewDays, setReviewDays] = useState<string>('');
  const [submitting, setSubmitting] = useState(false);

  const [extractedCells, setExtractedCells] = useState<MemCellDraftPayload[]>([]);
  const [dictating, setDictating] = useState(false);
  const recognitionRef = useRef<SpeechRecognitionLike | null>(null);

  const [synthesizing, setSynthesizing] = useState(false);
  const [diffResult, setDiffResult] = useState<InterviewSynthesizeResponse | null>(null);
  const [editedPrompt, setEditedPrompt] = useState('');
  const [sanityQuestion, setSanityQuestion] = useState(
    'What matters most to you when building something new?'
  );
  const [applying, setApplying] = useState(false);
  const [appliedInfo, setAppliedInfo] = useState<{ count: number } | null>(null);

  const userId = user?.id ?? null;

  const hydratePromptDefaults = useCallback((prompt: InterviewPrompt | null) => {
    setSelectedChoice(null);
    setAnswerText('');
    if (!prompt) return;
    setVisibility(prompt.default_visibility === 'owner_only' ? 'owner_only' : 'public');
    setIsPinned(Boolean(prompt.default_pinned));
    setReviewDays(
      typeof prompt.suggest_review_days === 'number' ? String(prompt.suggest_review_days) : ''
    );
  }, []);

  useEffect(() => {
    let cancelled = false;
    async function init() {
      if (!isLoaded) return;
      if (!userId) {
        setLoading(false);
        return;
      }
      const token = await getToken();
      if (!token) {
        if (!cancelled) {
          setNotice({ ok: false, text: 'Session unavailable. Sign in again to continue.' });
          setLoading(false);
        }
        return;
      }
      const budgetRes = await api.getBudgetMetrics(token);
      if (cancelled) return;
      const resolvedHandle = budgetRes.data?.persona_handle || '';
      if (!resolvedHandle) {
        setNotice({
          ok: false,
          text: 'Create your twin handle first in onboarding.',
        });
        setLoading(false);
        return;
      }
      setHandle(resolvedHandle);

      const [curRes, pulseRes] = await Promise.all([
        api.interview.getCurrent(resolvedHandle, token),
        api.interview.getPulse(resolvedHandle, token),
      ]);
      if (cancelled) return;

      if (curRes.data?.chapters?.length) {
        setChapters(curRes.data.chapters);
      }
      if (curRes.data?.session) {
        setSession(curRes.data.session);
        setCoverage(curRes.data.session.coverage);
        setActivePrompt(curRes.data.session.next_prompt);
        hydratePromptDefaults(curRes.data.session.next_prompt);
      } else if (pulseRes.data?.coverage) {
        setCoverage(pulseRes.data.coverage);
      }
      if (pulseRes.data?.prompt) {
        setPulsePrompt(pulseRes.data.prompt);
      }
      setLoading(false);
    }
    void init();
    return () => {
      cancelled = true;
      recognitionRef.current?.stop();
    };
  }, [userId, isLoaded, getToken, hydratePromptDefaults]);

  const startSession = async (mode: InterviewMode, chapter?: string) => {
    if (!handle) return;
    const token = await getToken();
    if (!token) return;
    setNotice(null);
    setDiffResult(null);
    setAppliedInfo(null);
    const { data, error } = await api.interview.start(
      { persona_handle: handle, mode, ...(chapter ? { chapter } : {}) },
      token
    );
    if (error || !data) {
      setNotice({ ok: false, text: `Could not start interview: ${error || 'Unknown error'}` });
      return;
    }
    if (data.chapters?.length) setChapters(data.chapters);
    setSession(data.session);
    setCoverage(data.session.coverage);
    setActivePrompt(data.session.next_prompt);
    hydratePromptDefaults(data.session.next_prompt);
  };

  const toggleDictation = () => {
    if (dictating) {
      recognitionRef.current?.stop();
      setDictating(false);
      return;
    }
    const w = window as unknown as {
      SpeechRecognition?: new () => SpeechRecognitionLike;
      webkitSpeechRecognition?: new () => SpeechRecognitionLike;
    };
    const Ctor = w.SpeechRecognition || w.webkitSpeechRecognition;
    if (!Ctor) {
      setNotice({
        ok: false,
        text: 'Voice dictation is not supported in this browser. Type your answer instead.',
      });
      return;
    }
    const rec = new Ctor();
    rec.continuous = true;
    rec.interimResults = false;
    rec.lang = 'en-US';
    rec.onresult = (ev) => {
      const parts: string[] = [];
      for (let i = 0; i < ev.results.length; i += 1) {
        const piece = ev.results[i]?.[0]?.transcript?.trim();
        if (piece) parts.push(piece);
      }
      if (parts.length > 0) {
        setAnswerText(parts.join(' '));
      }
    };
    rec.onerror = () => setDictating(false);
    rec.onend = () => setDictating(false);
    recognitionRef.current = rec;
    setDictating(true);
    rec.start();
  };

  const handleSubmitAnswer = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!session || !activePrompt || !handle) return;
    const finalAnswer = [
      selectedChoice ? `Choice: ${selectedChoice}.` : '',
      answerText.trim(),
    ]
      .filter(Boolean)
      .join(' ')
      .trim();
    if (!finalAnswer) {
      setNotice({ ok: false, text: 'Write or dictate a short answer before saving.' });
      return;
    }
    const token = await getToken();
    if (!token) return;
    setSubmitting(true);
    setNotice(null);

    const parsedDays = reviewDays.trim() ? Number.parseInt(reviewDays, 10) : null;
    const { data, error } = await api.interview.submitAnswer(
      session.id,
      {
        persona_handle: handle,
        chapter: activePrompt.chapter,
        question_id: activePrompt.id,
        question_kind: activePrompt.kind,
        question_text: activePrompt.question,
        answer_text: finalAnswer,
        visibility,
        is_pinned: isPinned,
        review_days:
          parsedDays && Number.isFinite(parsedDays) && parsedDays > 0 ? parsedDays : null,
      },
      token
    );
    setSubmitting(false);

    if (error || !data) {
      setNotice({ ok: false, text: `Save failed: ${error || 'Unknown error'}` });
      return;
    }

    if (Array.isArray(data.memcells_preview) && data.memcells_preview.length > 0) {
      setExtractedCells((prev) => [...data.memcells_preview, ...prev]);
    }
    setCoverage(data.coverage);
    setSession((prev) =>
      prev
        ? {
            ...prev,
            coverage: data.coverage,
            answers: [
              ...prev.answers,
              {
                id: data.answer_id,
                chapter: activePrompt.chapter,
                question_id: activePrompt.id,
                question_kind: activePrompt.kind,
                question_text: activePrompt.question,
                answer_text: finalAnswer,
                visibility,
                created_at: new Date().toISOString(),
              },
            ],
            next_prompt: data.next_prompt,
          }
        : prev
    );
    setActivePrompt(data.next_prompt);
    hydratePromptDefaults(data.next_prompt);
    setNotice({
      ok: true,
      text: `Saved answer and queued ${data.memcells_preview?.length ?? 0} draft memory item(s).`,
    });
  };

  const handleNext = async (opts?: { skip?: boolean; preferDilemma?: boolean; chapter?: string }) => {
    if (!session || !handle) return;
    const token = await getToken();
    if (!token) return;
    const { data, error } = await api.interview.nextPrompt(
      session.id,
      {
        persona_handle: handle,
        chapter: opts?.chapter,
        skip_id: opts?.skip ? activePrompt?.id : undefined,
        prefer_dilemma: opts?.preferDilemma,
      },
      token
    );
    if (error || !data) {
      setNotice({ ok: false, text: `Could not load prompt: ${error || 'Unknown error'}` });
      return;
    }
    setActivePrompt(data.next_prompt);
    hydratePromptDefaults(data.next_prompt);
  };

  const handleSynthesize = async (withSample = false) => {
    if (!session || !handle) return;
    const token = await getToken();
    if (!token) return;
    setSynthesizing(true);
    setNotice(null);
    const { data, error } = await api.interview.synthesize(
      session.id,
      {
        persona_handle: handle,
        ...(withSample && sanityQuestion.trim() ? { sample_question: sanityQuestion.trim() } : {}),
      },
      token
    );
    setSynthesizing(false);
    if (error || !data) {
      setNotice({ ok: false, text: `Synthesis failed: ${error || 'Unknown error'}` });
      return;
    }
    setDiffResult(data);
    setEditedPrompt(data.proposed_prompt);
  };

  const handleApply = async () => {
    if (!session || !diffResult || !handle) return;
    const token = await getToken();
    if (!token) return;
    setApplying(true);
    setNotice(null);
    const { data, error } = await api.interview.apply(
      session.id,
      {
        persona_handle: handle,
        proposed_prompt: editedPrompt.trim() || diffResult.proposed_prompt,
        proposed_traits: diffResult.proposed_traits,
        memcells: extractedCells,
      },
      token
    );
    setApplying(false);
    if (error || !data) {
      setNotice({ ok: false, text: `Apply failed: ${error || 'Unknown error'}` });
      return;
    }
    setAppliedInfo({ count: data.count ?? extractedCells.length });
    setNotice({
      ok: true,
      text: `Updated twin prompt and saved ${data.count ?? extractedCells.length} memories.`,
    });
  };

  const updateCell = (index: number, patch: Partial<MemCellDraftPayload>) => {
    setExtractedCells((prev) =>
      prev.map((c, idx) => (idx === index ? { ...c, ...patch } : c))
    );
  };

  const removeCell = (index: number) => {
    setExtractedCells((prev) => prev.filter((_, idx) => idx !== index));
  };

  const email = user?.primaryEmailAddress?.emailAddress || null;

  return (
    <div className="flex min-h-screen flex-col bg-void text-ink-primary lg:flex-row">
      <Sidebar active="interview" handle={handle || null} email={email} />

      <div className="min-w-0 flex-1">
        <header className="border-b border-hairline bg-void px-6 py-4">
          <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-3">
            <div>
              <div className="caliper-label">Operate / Core Interview</div>
              <h1 className="mt-1 text-xl font-semibold tracking-tight text-ink-primary">
                Design your twin&apos;s values and voice
              </h1>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              {coverage && (
                <Badge variant="secondary" className="tabular-nums">
                  {coverage.percent_total}% covered ({coverage.answered_total}/
                  {coverage.prompts_total})
                </Badge>
              )}
              {session && (
                <Button
                  type="button"
                  size="sm"
                  variant="ghost"
                  onClick={() => void handleSynthesize(false)}
                  disabled={synthesizing || session.answers.length === 0}
                >
                  {synthesizing ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Sparkles className="h-3.5 w-3.5 text-signal" />
                  )}
                  <span>Review diff</span>
                </Button>
              )}
            </div>
          </div>
        </header>

        <main className="mx-auto max-w-6xl space-y-6 p-6">
          {notice && (
            <div
              role="status"
              className="rounded-control border px-3.5 py-2.5 text-xs"
              style={{
                borderColor: notice.ok ? 'var(--state-live)' : 'var(--state-error)',
                color: notice.ok ? 'var(--state-live)' : 'var(--state-error)',
                backgroundColor: notice.ok
                  ? 'color-mix(in srgb, var(--state-live) 10%, transparent)'
                  : 'color-mix(in srgb, var(--state-error) 10%, transparent)',
              }}
            >
              {notice.text}
            </div>
          )}

          {loading ? (
            <div className="flex items-center justify-center rounded-card border border-hairline bg-chassis p-12 text-xs text-ink-secondary">
              <Loader2 className="mr-2 h-4 w-4 animate-spin text-signal" />
              Loading interview studio…
            </div>
          ) : !userId ? (
            <Card>
              <CardHeader>
                <CardTitle>Sign in required</CardTitle>
                <CardDescription>
                  Sign in as the persona owner to run your core-value interview.
                </CardDescription>
              </CardHeader>
              <CardContent>
                <Link href="/sign-in" className="caliper-btn-signal inline-flex">
                  Sign in
                </Link>
              </CardContent>
            </Card>
          ) : !handle ? (
            <Card>
              <CardHeader>
                <CardTitle>No twin handle yet</CardTitle>
                <CardDescription>
                  Create your persona first, then come back to lock in core values and boundaries.
                </CardDescription>
              </CardHeader>
              <CardContent>
                <Link href="/dashboard/onboarding" className="caliper-btn-signal inline-flex">
                  Create twin
                  <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
                </Link>
              </CardContent>
            </Card>
          ) : (
            <>
              {/* 6-pillar coverage strip */}
              <section
                aria-label="Identity chapter coverage"
                className="grid gap-2 sm:grid-cols-3 lg:grid-cols-6"
              >
                {chapters.map((ch) => {
                  const stat = coverage?.chapters?.[ch.id];
                  const pct = stat?.percent ?? 0;
                  const isActive = activePrompt?.chapter === ch.id;
                  return (
                    <button
                      key={ch.id}
                      type="button"
                      onClick={() =>
                        session
                          ? void handleNext({ chapter: ch.id })
                          : void startSession('drilldown', ch.id)
                      }
                      className="rounded-control border p-3 text-left transition-colors duration-150 ease-detent hover:border-strong"
                      style={{
                        borderColor: isActive ? 'var(--accent-signal)' : 'var(--border-hairline)',
                        backgroundColor: isActive ? 'var(--accent-signal-wash)' : 'var(--bg-chassis)',
                      }}
                    >
                      <div className="flex items-center justify-between gap-2 text-[11px] font-medium text-ink-primary">
                        <span className="truncate">{ch.label}</span>
                        <span className="font-mono text-[10px] tabular-nums text-ink-muted">
                          {pct}%
                        </span>
                      </div>
                      <div className="mt-2 h-1 w-full overflow-hidden rounded-full bg-well">
                        <div
                          className="h-full bg-signal"
                          style={{ width: `${Math.min(100, Math.max(0, pct))}%` }}
                        />
                      </div>
                      <div className="mt-1.5 font-mono text-[10px] text-ink-muted tabular-nums">
                        {stat?.answered ?? 0}/{stat?.total ?? 0} prompts
                      </div>
                    </button>
                  );
                })}
              </section>

              {!session ? (
                <div className="grid gap-6 lg:grid-cols-12">
                  <Card className="lg:col-span-7">
                    <CardHeader>
                      <CardTitle>Choose an interview pass</CardTitle>
                      <CardDescription>
                        Answers become editable memory drafts. Nothing changes on your live twin
                        until you review the diff and click Apply to twin.
                      </CardDescription>
                    </CardHeader>
                    <CardContent className="grid gap-3 sm:grid-cols-3">
                      <button
                        type="button"
                        onClick={() => void startSession('quick')}
                        className="flex flex-col gap-2 rounded-control border border-strong bg-well p-4 text-left transition-colors hover:border-signal"
                      >
                        <div className="caliper-label text-signal">Quick pass</div>
                        <div className="text-sm font-semibold text-ink-primary">6 prompts</div>
                        <p className="text-xs text-ink-secondary">
                          Fast baseline covering values, origin, current work, and hard limits.
                        </p>
                      </button>
                      <button
                        type="button"
                        onClick={() => void startSession('deep')}
                        className="flex flex-col gap-2 rounded-control border border-hairline bg-well p-4 text-left transition-colors hover:border-signal"
                      >
                        <div className="caliper-label">Deep pass</div>
                        <div className="text-sm font-semibold text-ink-primary">28 prompts</div>
                        <p className="text-xs text-ink-secondary">
                          Full blueprint including dilemma trade-offs, voice cadence, and taste.
                        </p>
                      </button>
                      <button
                        type="button"
                        onClick={() => void startSession('drilldown', 'core_values')}
                        className="flex flex-col gap-2 rounded-control border border-hairline bg-well p-4 text-left transition-colors hover:border-signal"
                      >
                        <div className="caliper-label">Chapter focus</div>
                        <div className="text-sm font-semibold text-ink-primary">Single pillar</div>
                        <p className="text-xs text-ink-secondary">
                          Click any chapter above to sharpen one specific area right away.
                        </p>
                      </button>
                    </CardContent>
                  </Card>

                  <Card className="lg:col-span-5">
                    <CardHeader>
                      <CardTitle>How identity flows</CardTitle>
                      <CardDescription>
                        Answers extract into pinned values, beliefs, and private facts.
                      </CardDescription>
                    </CardHeader>
                    <CardContent className="space-y-4">
                      {/* eslint-disable-next-line @next/next/no-img-element */}
                      <img
                        src="/images/diagrams/interview-blueprint.svg"
                        alt="Diagram showing interview answers flowing into core values, boundaries, and persona prompt"
                        className="w-full rounded-control border border-hairline bg-well p-2"
                      />
                      {pulsePrompt && (
                        <div className="rounded-control border border-hairline bg-well p-3 text-xs">
                          <div className="caliper-label text-oxide">Daily pulse question</div>
                          <p className="mt-1 text-ink-primary">{pulsePrompt.question}</p>
                        </div>
                      )}
                    </CardContent>
                  </Card>
                </div>
              ) : appliedInfo ? (
                <Card>
                  <CardHeader>
                    <CardTitle className="flex items-center gap-2">
                      <Check className="h-5 w-5 text-state-live" aria-hidden="true" />
                      Applied to @{handle}
                    </CardTitle>
                    <CardDescription>
                      Updated your system prompt, traits, and committed {appliedInfo.count} memory
                      item(s) with embeddings.
                    </CardDescription>
                  </CardHeader>
                  <CardContent className="flex flex-wrap gap-3">
                    <Link href="/dashboard/memories" className="caliper-btn-signal">
                      Open Memory Vault
                    </Link>
                    <Link href={`/u/${handle}`} className="caliper-btn-ghost">
                      Test live twin
                    </Link>
                    <Button variant="ghost" onClick={() => void startSession('deep')}>
                      <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                      Start new pass
                    </Button>
                  </CardContent>
                </Card>
              ) : diffResult ? (
                <Card>
                  <CardHeader>
                    <div className="flex flex-wrap items-center justify-between gap-3">
                      <div>
                        <CardTitle>Review prompt and trait changes</CardTitle>
                        <CardDescription>
                          Edit the proposed prompt before applying. Pinned memories below will also
                          save to your vault.
                        </CardDescription>
                      </div>
                      <Button variant="ghost" size="sm" onClick={() => setDiffResult(null)}>
                        Back to prompts
                      </Button>
                    </div>
                  </CardHeader>
                  <CardContent className="space-y-6">
                    {diffResult.changes_summary?.length > 0 && (
                      <ul className="space-y-1 rounded-control border border-hairline bg-well p-3 text-xs text-ink-secondary">
                        {diffResult.changes_summary.map((line, i) => (
                          <li key={i}>• {line}</li>
                        ))}
                      </ul>
                    )}

                    <div className="grid gap-4 lg:grid-cols-2">
                      <div className="space-y-2">
                        <Label htmlFor="diff-current">Current prompt</Label>
                        <Textarea
                          id="diff-current"
                          readOnly
                          rows={10}
                          value={diffResult.current_prompt || 'Not set yet.'}
                          className="font-mono text-xs text-ink-secondary"
                        />
                      </div>
                      <div className="space-y-2">
                        <Label htmlFor="diff-proposed">Proposed prompt (editable)</Label>
                        <Textarea
                          id="diff-proposed"
                          rows={10}
                          value={editedPrompt}
                          onChange={(e) => setEditedPrompt(e.target.value)}
                          className="font-mono text-xs"
                        />
                      </div>
                    </div>

                    <div className="space-y-3 rounded-control border border-hairline bg-well p-4">
                      <div className="flex flex-wrap items-end gap-2">
                        <div className="min-w-[240px] flex-1 space-y-1.5">
                          <Label htmlFor="sanity-question">Sanity test question</Label>
                          <Input
                            id="sanity-question"
                            value={sanityQuestion}
                            onChange={(e) => setSanityQuestion(e.target.value)}
                          />
                        </div>
                        <Button
                          type="button"
                          variant="ghost"
                          disabled={synthesizing}
                          onClick={() => void handleSynthesize(true)}
                        >
                          {synthesizing ? (
                            <Loader2 className="h-3.5 w-3.5 animate-spin" />
                          ) : (
                            <Sparkles className="h-3.5 w-3.5 text-signal" />
                          )}
                          <span>Run sanity test</span>
                        </Button>
                      </div>

                      {diffResult.sanity_test && (
                        <div className="grid gap-3 pt-2 md:grid-cols-2">
                          <div className="rounded-control border border-hairline bg-chassis p-3 text-xs">
                            <div className="caliper-label">Before</div>
                            <p className="mt-1.5 leading-relaxed text-ink-secondary">
                              {diffResult.sanity_test.before}
                            </p>
                          </div>
                          <div className="rounded-control border border-strong bg-chassis p-3 text-xs">
                            <div className="caliper-label text-state-live">After</div>
                            <p className="mt-1.5 leading-relaxed text-ink-primary">
                              {diffResult.sanity_test.after}
                            </p>
                          </div>
                        </div>
                      )}
                    </div>

                    <div className="flex flex-wrap items-center justify-between gap-3 border-t border-hairline pt-4">
                      <span className="text-xs text-ink-secondary">
                        Will commit {extractedCells.length} memory item(s) on apply.
                      </span>
                      <Button onClick={() => void handleApply()} disabled={applying}>
                        {applying ? (
                          <Loader2 className="h-4 w-4 animate-spin" />
                        ) : (
                          <Check className="h-4 w-4" />
                        )}
                        <span>{applying ? 'Applying…' : 'Apply to twin'}</span>
                      </Button>
                    </div>
                  </CardContent>
                </Card>
              ) : (
                <div className="grid gap-6 lg:grid-cols-12">
                  {/* Active Prompt Card */}
                  <Card className="lg:col-span-7">
                    <CardHeader>
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <Badge variant="default">
                          {activePrompt ? activePrompt.chapter.replace('_', ' ') : 'Pass complete'}
                        </Badge>
                        {activePrompt && (
                          <span className="font-mono text-[10px] uppercase tracking-[0.08em] text-ink-muted">
                            {activePrompt.kind}
                          </span>
                        )}
                      </div>
                      <CardTitle className="pt-2 text-lg leading-snug">
                        {activePrompt
                          ? activePrompt.question
                          : 'You finished this pass. Review the diff to apply your updates.'}
                      </CardTitle>
                    </CardHeader>

                    <CardContent className="space-y-4">
                      {activePrompt ? (
                        <form onSubmit={handleSubmitAnswer} className="space-y-4">
                          {activePrompt.kind === 'dilemma' &&
                            activePrompt.option_a &&
                            activePrompt.option_b && (
                              <div className="grid gap-2 sm:grid-cols-2">
                                {[activePrompt.option_a, activePrompt.option_b].map((opt) => {
                                  const active = selectedChoice === opt;
                                  return (
                                    <button
                                      key={opt}
                                      type="button"
                                      onClick={() => setSelectedChoice(opt)}
                                      className="rounded-control border px-3.5 py-3 text-left text-xs font-medium transition-colors duration-150 ease-detent"
                                      style={{
                                        borderColor: active
                                          ? 'var(--accent-signal)'
                                          : 'var(--border-hairline)',
                                        backgroundColor: active
                                          ? 'var(--accent-signal-wash)'
                                          : 'var(--bg-well)',
                                        color: 'var(--ink-primary)',
                                      }}
                                    >
                                      {opt}
                                    </button>
                                  );
                                })}
                              </div>
                            )}

                          <div className="space-y-2">
                            <div className="flex items-center justify-between">
                              <Label htmlFor="interview-answer">Your answer</Label>
                              <button
                                type="button"
                                onClick={toggleDictation}
                                className="inline-flex items-center gap-1 rounded-[6px] border border-hairline bg-well px-2 py-1 text-[11px] font-medium text-ink-secondary hover:border-strong hover:text-ink-primary"
                              >
                                {dictating ? (
                                  <MicOff className="h-3 w-3 text-signal" aria-hidden="true" />
                                ) : (
                                  <Mic className="h-3 w-3 text-oxide" aria-hidden="true" />
                                )}
                                <span>{dictating ? 'Stop mic' : 'Dictate'}</span>
                              </button>
                            </div>
                            <Textarea
                              id="interview-answer"
                              rows={5}
                              value={answerText}
                              onChange={(e) => setAnswerText(e.target.value)}
                              placeholder="Write plainly, like you would explain it to a friend."
                            />
                          </div>

                          <div className="grid gap-3 rounded-control border border-hairline bg-well p-3 sm:grid-cols-3">
                            <label className="space-y-1 text-[11px] text-ink-secondary">
                              <span className="block font-medium text-ink-primary">Visibility</span>
                              <select
                                value={visibility}
                                onChange={(e) =>
                                  setVisibility(
                                    e.target.value === 'owner_only' ? 'owner_only' : 'public'
                                  )
                                }
                                className="w-full rounded-[6px] border border-hairline bg-chassis px-2 py-1 text-xs text-ink-primary"
                              >
                                <option value="public">Public twin</option>
                                <option value="owner_only">Only you</option>
                              </select>
                            </label>
                            <label className="flex cursor-pointer items-center gap-2 self-end pb-1 text-xs text-ink-primary">
                              <input
                                type="checkbox"
                                checked={isPinned}
                                onChange={(e) => setIsPinned(e.target.checked)}
                              />
                              <Pin className="h-3.5 w-3.5 text-signal" aria-hidden="true" />
                              <span>Pin value</span>
                            </label>
                            <label className="space-y-1 text-[11px] text-ink-secondary">
                              <span className="block font-medium text-ink-primary">
                                Review in (days)
                              </span>
                              <Input
                                type="number"
                                min={1}
                                max={365}
                                value={reviewDays}
                                onChange={(e) => setReviewDays(e.target.value)}
                                placeholder="Permanent"
                                className="h-7 text-xs"
                              />
                            </label>
                          </div>

                          <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                            <div className="flex flex-wrap items-center gap-2">
                              <Button
                                type="button"
                                variant="ghost"
                                size="sm"
                                onClick={() => void handleNext({ skip: true })}
                              >
                                Skip prompt
                              </Button>
                              <Button
                                type="button"
                                variant="ghost"
                                size="sm"
                                onClick={() => void handleNext({ preferDilemma: true })}
                              >
                                Ask sharper
                              </Button>
                            </div>
                            <Button type="submit" disabled={submitting}>
                              {submitting ? (
                                <Loader2 className="h-4 w-4 animate-spin" />
                              ) : (
                                <Check className="h-4 w-4" />
                              )}
                              <span>{submitting ? 'Saving…' : 'Save answer'}</span>
                            </Button>
                          </div>
                        </form>
                      ) : (
                        <Button onClick={() => void handleSynthesize(false)} disabled={synthesizing}>
                          <Sparkles className="h-4 w-4" aria-hidden="true" />
                          <span>Review diff</span>
                        </Button>
                      )}
                    </CardContent>
                  </Card>

                  {/* Live Draft Memory Cells Rail */}
                  <Card className="lg:col-span-5">
                    <CardHeader>
                      <CardTitle className="flex items-center justify-between gap-2 text-base">
                        <span>Draft memory cells</span>
                        <Badge variant="secondary" className="tabular-nums">
                          {extractedCells.length}
                        </Badge>
                      </CardTitle>
                      <CardDescription>
                        Edit or delete extracted facts before applying them to your twin.
                      </CardDescription>
                    </CardHeader>
                    <CardContent className="space-y-3">
                      {extractedCells.length === 0 ? (
                        <p className="rounded-control border border-hairline bg-well p-4 text-xs text-ink-secondary">
                          Save your first answer on the left to preview structured memories here.
                        </p>
                      ) : (
                        <ul className="max-h-[460px] space-y-3 overflow-y-auto pr-1">
                          {extractedCells.map((cell, idx) => (
                            <li
                              key={`${idx}-${cell.memory_type ?? 'cell'}`}
                              className="space-y-2 rounded-control border border-hairline bg-well p-3"
                            >
                              <div className="flex items-center justify-between gap-2">
                                <span className="rounded-[6px] border border-strong bg-chassis px-2 py-0.5 font-mono text-[10px] text-ink-secondary">
                                  {(cell.memory_type || 'world_fact').replace('_', ' ')}
                                </span>
                                <div className="flex items-center gap-2">
                                  <button
                                    type="button"
                                    onClick={() =>
                                      updateCell(idx, { is_pinned: !cell.is_pinned })
                                    }
                                    aria-label={cell.is_pinned ? 'Unpin memory' : 'Pin memory'}
                                    className="text-[11px] font-medium"
                                    style={{
                                      color: cell.is_pinned
                                        ? 'var(--accent-signal)'
                                        : 'var(--ink-muted)',
                                    }}
                                  >
                                    <Pin className="h-3.5 w-3.5" aria-hidden="true" />
                                  </button>
                                  <button
                                    type="button"
                                    onClick={() => removeCell(idx)}
                                    aria-label="Remove draft memory"
                                    className="text-ink-muted hover:text-state-error"
                                  >
                                    <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                                  </button>
                                </div>
                              </div>
                              <Textarea
                                rows={2}
                                value={cell.narrative_text}
                                onChange={(e) =>
                                  updateCell(idx, { narrative_text: e.target.value })
                                }
                                className="text-xs"
                              />
                            </li>
                          ))}
                        </ul>
                      )}
                      {session.answers.length > 0 && (
                        <Button
                          className="w-full"
                          variant="ghost"
                          onClick={() => void handleSynthesize(false)}
                          disabled={synthesizing}
                        >
                          <Sparkles className="h-3.5 w-3.5 text-signal" aria-hidden="true" />
                          <span>Synthesize prompt diff</span>
                        </Button>
                      )}
                    </CardContent>
                  </Card>
                </div>
              )}
            </>
          )}
        </main>
      </div>
    </div>
  );
}
