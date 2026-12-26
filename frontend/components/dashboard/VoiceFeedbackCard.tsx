'use client';

import React, { useEffect, useState } from 'react';
import { Check, Loader2, Sparkles, ThumbsDown, ThumbsUp } from 'lucide-react';
import { useAuth } from '@/lib/auth-client';
import { api } from '@/lib/api';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';

interface FeedbackItem {
  id: string;
  session_id: string | null;
  verdict: 'like_me' | 'ai_slop';
  message_excerpt: string;
  note: string | null;
  created_at: string | null;
}

export function VoiceFeedbackCard({ handle }: { handle: string }) {
  const { getToken } = useAuth();
  const [counts, setCounts] = useState({ like_me: 0, ai_slop: 0 });
  const [items, setItems] = useState<FeedbackItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [promotingId, setPromotingId] = useState<string | null>(null);
  const [promotedIds, setPromotedIds] = useState<Record<string, boolean>>({});
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    if (!handle) return;
    let cancelled = false;
    void (async () => {
      const token = await getToken();
      if (!token || cancelled) {
        if (!cancelled) setLoading(false);
        return;
      }
      const res = await api.listFeedback(handle, token, 15);
      if (!cancelled) {
        if (res.data) {
          setCounts(res.data.counts);
          setItems(res.data.items);
        }
        setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [handle, getToken]);

  const handlePromote = async (item: FeedbackItem) => {
    const token = await getToken();
    if (!token) return;
    setPromotingId(item.id);
    setNotice(null);
    const res = await api.promoteFeedback(item.id, { persona_handle: handle }, token);
    setPromotingId(null);
    if (res.data) {
      setPromotedIds((prev) => ({ ...prev, [item.id]: true }));
      setNotice(`Added to voice examples (${res.data.exemplar_count}/8 active).`);
    } else {
      setNotice(res.error || 'Could not promote feedback entry.');
    }
  };

  return (
    <Card className="lg:col-span-5">
      <CardHeader className="pb-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <CardTitle className="flex items-center gap-2 text-base">
              <Sparkles className="h-4 w-4 text-signal" aria-hidden="true" />
              Voice Likeness Feedback
            </CardTitle>
            <CardDescription>
              Promote &ldquo;sounds like me&rdquo; replies into live cadence examples.
            </CardDescription>
          </div>
          <div className="flex items-center gap-2 font-mono text-xs tabular-nums">
            <Badge variant="success">
              <ThumbsUp className="mr-1 h-3 w-3" aria-hidden="true" />
              {counts.like_me}
            </Badge>
            <Badge variant="warning">
              <ThumbsDown className="mr-1 h-3 w-3" aria-hidden="true" />
              {counts.ai_slop}
            </Badge>
          </div>
        </div>
      </CardHeader>
      <CardContent className="space-y-3">
        {notice && (
          <div className="rounded-control border border-hairline bg-well px-3 py-2 font-mono text-[11px] text-state-live">
            {notice}
          </div>
        )}
        {loading ? (
          <div className="flex items-center gap-2 py-6 text-xs text-ink-muted">
            <Loader2 className="h-3.5 w-3.5 animate-spin text-signal" />
            Loading feedback…
          </div>
        ) : items.length === 0 ? (
          <p className="py-4 text-xs text-ink-secondary">
            No visitor ratings yet. Thumbs-up and thumbs-down votes from /u/{handle} will appear here automatically.
          </p>
        ) : (
          <ul className="divide-y divide-hairline border-t border-hairline">
            {items.slice(0, 6).map((item) => {
              const promoted = Boolean(promotedIds[item.id]);
              return (
                <li key={item.id} className="flex items-start justify-between gap-3 py-3">
                  <div className="min-w-0 flex-1 space-y-1">
                    <div className="flex items-center gap-2 font-mono text-[10px] uppercase tracking-[0.06em]">
                      <span
                        className={
                          item.verdict === 'like_me' ? 'text-state-live' : 'text-state-warn'
                        }
                      >
                        {item.verdict === 'like_me' ? 'Sounds like me' : 'Feels robotic'}
                      </span>
                      {item.created_at && (
                        <span className="text-ink-muted">{item.created_at.slice(0, 10)}</span>
                      )}
                    </div>
                    <p className="text-xs leading-relaxed text-ink-primary">
                      {item.message_excerpt}
                    </p>
                  </div>
                  {item.verdict === 'like_me' && (
                    <Button
                      type="button"
                      size="sm"
                      variant="ghost"
                      disabled={promoted || promotingId === item.id}
                      onClick={() => void handlePromote(item)}
                      className="shrink-0"
                    >
                      {promoted ? (
                        <>
                          <Check className="h-3.5 w-3.5 text-state-live" aria-hidden="true" />
                          <span>Added</span>
                        </>
                      ) : promotingId === item.id ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                      ) : (
                        <span>Use as example</span>
                      )}
                    </Button>
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </CardContent>
    </Card>
  );
}
