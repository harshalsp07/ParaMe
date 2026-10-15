'use client';

import React, { useEffect, useState } from 'react';
import { useAuth } from '@/lib/auth-client';
import { api } from '@/lib/api';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';

export interface VisitorInsightsCardProps {
  handle: string;
}

interface InsightsData {
  handle: string;
  window_days: number;
  sessions_total: number;
  messages_total: number;
  channels: Array<{ channel: string; count: number }>;
  song_plays_total: number;
  open_question_gaps: number;
  daily_sessions: Array<{ date: string; count: number }>;
}

export function VisitorInsightsCard({ handle }: VisitorInsightsCardProps) {
  const { getToken } = useAuth();
  const [data, setData] = useState<InsightsData | null>(null);

  useEffect(() => {
    if (!handle) return;
    let cancelled = false;
    void (async () => {
      const token = await getToken();
      if (!token || cancelled) return;
      const res = await api.analytics.insights(handle, token, 14);
      if (!cancelled && res.data) {
        setData(res.data);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [handle, getToken]);

  if (!data) {
    return null;
  }

  const maxDaily = Math.max(1, ...data.daily_sessions.map((d) => d.count));

  return (
    <Card>
      <CardHeader className="pb-3">
        <CardTitle className="text-base">Visitor Insights ({data.window_days}d)</CardTitle>
        <CardDescription>
          Sessions, messages, and channel mix directly from Postgres logs.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="grid grid-cols-2 gap-4 sm:grid-cols-4 font-mono">
          <div>
            <div className="text-[10px] uppercase tracking-[0.06em] text-ink-muted">Sessions</div>
            <div className="mt-1 text-xl font-medium tabular-nums">{data.sessions_total}</div>
          </div>
          <div>
            <div className="text-[10px] uppercase tracking-[0.06em] text-ink-muted">Messages</div>
            <div className="mt-1 text-xl font-medium tabular-nums">{data.messages_total}</div>
          </div>
          <div>
            <div className="text-[10px] uppercase tracking-[0.06em] text-ink-muted">Song Plays</div>
            <div className="mt-1 text-xl font-medium tabular-nums">{data.song_plays_total}</div>
          </div>
          <div>
            <div className="text-[10px] uppercase tracking-[0.06em] text-ink-muted">Open Gaps</div>
            <div className="mt-1 text-xl font-medium tabular-nums text-state-warn">{data.open_question_gaps}</div>
          </div>
        </div>

        {data.daily_sessions.length > 0 && (
          <div className="space-y-1.5 border-t border-hairline pt-4">
            <span className="caliper-label block">Daily sessions</span>
            <div className="flex h-20 items-end gap-1 pt-2">
              {data.daily_sessions.slice(-14).map((d) => (
                <div
                  key={d.date}
                  title={`${d.date}: ${d.count} session${d.count === 1 ? '' : 's'}`}
                  className="flex-1 rounded-t-[2px]"
                  style={{
                    height: `${Math.max(8, Math.round((d.count / maxDaily) * 100))}%`,
                    backgroundColor: d.count > 0 ? 'var(--accent-signal)' : 'var(--bg-well)',
                  }}
                />
              ))}
            </div>
          </div>
        )}

        {data.channels.length > 0 && (
          <div className="divide-y divide-hairline border-t border-hairline pt-2 text-xs">
            {data.channels.map((c) => (
              <div key={c.channel} className="flex items-center justify-between py-2">
                <span className="font-mono uppercase tracking-[0.06em] text-ink-secondary">
                  {c.channel}
                </span>
                <span className="font-mono tabular-nums text-ink-primary">{c.count}</span>
              </div>
            ))}
          </div>
        )}
      </CardContent>
    </Card>
  );
}
