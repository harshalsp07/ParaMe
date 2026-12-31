'use client';

import React, { useCallback, useEffect, useState } from 'react';
import Link from 'next/link';
import { useAuth, useUser } from '@/lib/auth-client';
import { Check, Loader2, X } from 'lucide-react';
import { Sidebar } from '@/components/dashboard/Sidebar';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import { Input } from '@/components/ui/input';
import { Card, CardContent } from '@/components/ui/card';
import { api, type FlywheelQuestion } from '@/lib/api';

type StatusTab = 'open' | 'answered' | 'dismissed';

function matchLabel(score: number): string {
  if (score <= 0) return 'No close match';
  if (score < 0.012) return 'Weak recall';
  if (score < 0.38) return 'Partial match';
  return 'Related match';
}

export default function DashboardQuestionsPage() {
  const { user, isLoaded } = useUser();
  const { getToken } = useAuth();

  const [handle, setHandle] = useState('');
  const [statusTab, setStatusTab] = useState<StatusTab>('open');
  const [questions, setQuestions] = useState<FlywheelQuestion[]>([]);
  const [counts, setCounts] = useState({ open: 0, answered: 0, dismissed: 0 });
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [loading, setLoading] = useState(true);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null);

  const userId = user?.id ?? null;

  const loadQuestions = useCallback(
    async (personaHandle: string, nextStatus: StatusTab) => {
      const token = await getToken();
      if (!token) {
        setNotice({ ok: false, text: 'Sign in again to load unanswered questions.' });
        return;
      }
      const { data, error } = await api.flywheel.list(personaHandle, token, nextStatus);
      if (error || !data) {
        setNotice({ ok: false, text: `Unable to load questions: ${error || 'Unknown error'}` });
        return;
      }
      setQuestions(data.questions ?? []);
      setCounts(data.counts ?? { open: 0, answered: 0, dismissed: 0 });
    },
    [getToken]
  );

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
          setNotice({ ok: false, text: 'Session unavailable. Please sign in again.' });
          setLoading(false);
        }
        return;
      }
      const budgetRes = await api.getBudgetMetrics(token);
      if (cancelled) return;
      const resolvedHandle = budgetRes.data?.persona_handle || '';
      if (!resolvedHandle) {
        setNotice({ ok: false, text: 'Create your twin handle first in onboarding.' });
        setLoading(false);
        return;
      }
      setHandle(resolvedHandle);
      await loadQuestions(resolvedHandle, statusTab);
      if (!cancelled) setLoading(false);
    }
    void init();
    return () => {
      cancelled = true;
    };
  }, [userId, isLoaded, getToken, loadQuestions, statusTab]);

  const handleSelectTab = (next: StatusTab) => {
    setStatusTab(next);
    if (handle) {
      setNotice(null);
      void loadQuestions(handle, next);
    }
  };

  const handleAnswer = async (qid: string) => {
    const answerText = (drafts[qid] ?? '').trim();
    if (!answerText || !handle) return;
    const token = await getToken();
    if (!token) return;
    setBusyId(qid);
    setNotice(null);
    const { error } = await api.flywheel.answer(
      qid,
      { persona_handle: handle, answer_text: answerText },
      token
    );
    setBusyId(null);
    if (error) {
      setNotice({ ok: false, text: `Could not save answer: ${error}` });
      return;
    }
    setDrafts((prev) => ({ ...prev, [qid]: '' }));
    setNotice({ ok: true, text: 'Added to Memory Vault — future chats will use this answer.' });
    await loadQuestions(handle, statusTab);
  };

  const handleDismiss = async (qid: string) => {
    if (!handle) return;
    const token = await getToken();
    if (!token) return;
    setBusyId(qid);
    setNotice(null);
    const { error } = await api.flywheel.dismiss(qid, handle, token);
    setBusyId(null);
    if (error) {
      setNotice({ ok: false, text: `Could not dismiss question: ${error}` });
      return;
    }
    await loadQuestions(handle, statusTab);
  };

  const email = user?.primaryEmailAddress?.emailAddress || null;

  return (
    <div className="flex min-h-screen flex-col bg-void text-ink-primary lg:flex-row">
      <Sidebar active="questions" handle={handle || null} email={email} />

      <div className="min-w-0 flex-1">
        <header className="border-b border-hairline bg-void px-6 py-4">
          <div className="mx-auto flex max-w-5xl flex-wrap items-center justify-between gap-3">
            <div>
              <div className="caliper-label">Operate / Unanswered Gaps</div>
              <h1 className="mt-1 text-xl font-semibold tracking-tight text-ink-primary">
                Teach your twin from visitor gaps
              </h1>
            </div>
            <Link href="/dashboard/interview" className="caliper-btn-ghost text-xs">
              Open core interview
            </Link>
          </div>

          <div
            role="tablist"
            aria-label="Question status"
            className="mx-auto mt-4 flex max-w-5xl gap-1"
          >
            {(['open', 'answered', 'dismissed'] as StatusTab[]).map((st) => (
              <button
                key={st}
                role="tab"
                type="button"
                aria-selected={statusTab === st}
                onClick={() => handleSelectTab(st)}
                className="border-b-2 px-3.5 py-2 text-xs font-medium capitalize transition-colors duration-150 ease-detent"
                style={{
                  borderColor: statusTab === st ? 'var(--accent-signal)' : 'transparent',
                  color: statusTab === st ? 'var(--ink-primary)' : 'var(--ink-muted)',
                }}
              >
                {st} ({counts[st]})
              </button>
            ))}
          </div>
        </header>

        <main className="mx-auto max-w-5xl space-y-5 p-6">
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
              Loading questions…
            </div>
          ) : !userId ? (
            <Card>
              <CardContent className="flex flex-wrap items-center justify-between gap-3 p-6 text-xs text-ink-secondary">
                <span>Sign in as the persona owner to review unanswered visitor gaps.</span>
                <Link href="/sign-in" className="caliper-btn-signal">
                  Sign in
                </Link>
              </CardContent>
            </Card>
          ) : questions.length === 0 ? (
            <Card>
              <CardContent className="p-10 text-center text-xs text-ink-secondary">
                {statusTab === 'open'
                  ? 'No open gaps right now. Weak-match visitor questions appear here automatically.'
                  : `No ${statusTab} questions yet.`}
              </CardContent>
            </Card>
          ) : (
            <ul className="space-y-4">
              {questions.map((q) => (
                <li
                  key={q.id}
                  className="rounded-card border border-hairline bg-chassis p-5"
                >
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <p className="text-sm font-medium text-ink-primary">{q.question}</p>
                    <Badge variant="secondary">{matchLabel(q.max_rag_score)}</Badge>
                  </div>
                  {q.status === 'open' ? (
                    <div className="mt-3 flex flex-col gap-2 sm:flex-row">
                      <Input
                        value={drafts[q.id] ?? ''}
                        onChange={(e) =>
                          setDrafts((prev) => ({ ...prev, [q.id]: e.target.value }))
                        }
                        placeholder="Write the answer your twin should remember…"
                        aria-label={`Answer for ${q.question}`}
                      />
                      <div className="flex shrink-0 gap-2">
                        <Button
                          type="button"
                          disabled={busyId === q.id || !(drafts[q.id] ?? '').trim()}
                          onClick={() => void handleAnswer(q.id)}
                        >
                          {busyId === q.id ? (
                            <Loader2 className="h-3.5 w-3.5 animate-spin" />
                          ) : (
                            <Check className="h-3.5 w-3.5" aria-hidden="true" />
                          )}
                          <span>Answer gap</span>
                        </Button>
                        <Button
                          type="button"
                          variant="ghost"
                          disabled={busyId === q.id}
                          onClick={() => void handleDismiss(q.id)}
                        >
                          <X className="h-3.5 w-3.5" aria-hidden="true" />
                          <span>Dismiss</span>
                        </Button>
                      </div>
                    </div>
                  ) : q.answer_text ? (
                    <div className="mt-2.5 space-y-1.5">
                      <p className="text-xs leading-relaxed text-ink-secondary">
                        {q.answer_text}
                      </p>
                      <p className="inline-flex items-center gap-1 font-mono text-[11px] text-state-live">
                        <Check className="h-3 w-3 shrink-0" aria-hidden="true" />
                        <span>Added to Memory Vault — future chats will use this answer</span>
                      </p>
                    </div>
                  ) : null}
                </li>
              ))}
            </ul>
          )}
        </main>
      </div>
    </div>
  );
}
