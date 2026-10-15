'use client';

import React, { useState } from 'react';
import { Loader2, ShieldCheck, X } from 'lucide-react';
import { Button } from '@/components/ui/button';

export interface ConsolidatePlan {
  dry_run: boolean;
  proposed_scenes: Array<{
    title: string;
    summary: string;
    entity_tags: string[];
    member_count: number;
    member_ids: string[];
  }>;
  duplicate_candidates: Array<{
    keep_id: string;
    duplicate_id: string;
    similarity: number;
    keep_excerpt: string;
    duplicate_excerpt: string;
  }>;
  decay_candidates: Array<{
    id: string;
    memory_type: string;
    retention_score: number;
    salience: number;
    excerpt: string;
  }>;
}

export interface ConsolidateDialogProps {
  open: boolean;
  loading: boolean;
  plan: ConsolidatePlan | null;
  error: string | null;
  onClose: () => void;
  onApply: (payload: {
    apply_clusters: boolean;
    merge_pairs: Array<[string, string]>;
    expire_ids: string[];
  }) => Promise<void>;
}

export function ConsolidateDialog({
  open,
  loading,
  plan,
  error,
  onClose,
  onApply,
}: ConsolidateDialogProps) {
  const [applyClusters, setApplyClusters] = useState(true);
  const [selectedMerges, setSelectedMerges] = useState<Set<string>>(new Set());
  const [selectedExpires, setSelectedExpires] = useState<Set<string>>(new Set());
  const [applying, setApplying] = useState(false);

  if (!open) {
    return null;
  }

  const toggle = (set: Set<string>, key: string, setter: (next: Set<string>) => void) => {
    const next = new Set(set);
    if (next.has(key)) next.delete(key);
    else next.add(key);
    setter(next);
  };

  const handleApply = async () => {
    if (!plan) return;
    setApplying(true);
    try {
      const mergePairs: Array<[string, string]> = [];
      for (const d of plan.duplicate_candidates) {
        const key = `${d.keep_id}:${d.duplicate_id}`;
        if (selectedMerges.has(key)) {
          mergePairs.push([d.keep_id, d.duplicate_id]);
        }
      }
      await onApply({
        apply_clusters: applyClusters && plan.proposed_scenes.length > 0,
        merge_pairs: mergePairs,
        expire_ids: Array.from(selectedExpires),
      });
    } finally {
      setApplying(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-[color-mix(in_srgb,var(--bg-void)_82%,transparent)] p-4 backdrop-blur-sm"
      role="dialog"
      aria-modal="true"
      aria-label="Preview memory consolidation"
    >
      <div className="max-h-[86dvh] w-full max-w-2xl overflow-y-auto rounded-[var(--radius-card)] border border-strong bg-chassis p-6 text-ink-primary">
        <div className="flex items-start justify-between gap-4 border-b border-hairline pb-4">
          <div>
            <h2 className="text-lg font-semibold">Memory consolidation preview</h2>
            <p className="mt-1 text-xs text-ink-secondary">
              Review clusters, duplicates, and fading notes before saving. Pinned core values and
              boundaries stay locked.
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close consolidation preview"
            className="rounded-[8px] border border-hairline bg-well p-1.5 text-ink-secondary hover:border-strong hover:text-ink-primary"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        </div>

        <div className="mt-4 space-y-5">
          {loading ? (
            <div className="flex items-center gap-2 py-8 text-xs text-ink-secondary">
              <Loader2 className="h-4 w-4 animate-spin text-signal" />
              Analyzing memories…
            </div>
          ) : error ? (
            <p className="rounded-[var(--radius-control)] border border-state-error px-3 py-2 text-xs text-state-error">
              {error}
            </p>
          ) : plan ? (
            <>
              <div className="flex items-center gap-2 rounded-[var(--radius-control)] border border-hairline bg-well px-3 py-2 text-xs text-ink-secondary">
                <ShieldCheck className="h-4 w-4 shrink-0 text-state-live" aria-hidden="true" />
                <span>Pinned core values and boundaries are immune to merging and decay.</span>
              </div>

              <section className="space-y-2">
                <label className="flex cursor-pointer items-center justify-between gap-2 text-sm font-medium">
                  <span>Scene clusters ({plan.proposed_scenes.length})</span>
                  <input
                    type="checkbox"
                    checked={applyClusters}
                    onChange={(e) => setApplyClusters(e.target.checked)}
                    disabled={plan.proposed_scenes.length === 0}
                  />
                </label>
                {plan.proposed_scenes.length === 0 ? (
                  <p className="text-xs text-ink-muted">No new tag clusters found yet.</p>
                ) : (
                  <ul className="divide-y divide-hairline rounded-[var(--radius-control)] border border-hairline bg-well">
                    {plan.proposed_scenes.map((sc, i) => (
                      <li key={i} className="p-3 text-xs">
                        <div className="font-medium text-ink-primary">
                          {sc.title} · {sc.member_count} memories
                        </div>
                        <div className="mt-0.5 text-ink-secondary">{sc.summary}</div>
                      </li>
                    ))}
                  </ul>
                )}
              </section>

              <section className="space-y-2">
                <h3 className="text-sm font-medium">
                  Possible duplicates ({plan.duplicate_candidates.length})
                </h3>
                {plan.duplicate_candidates.length === 0 ? (
                  <p className="text-xs text-ink-muted">No near-duplicate active facts detected.</p>
                ) : (
                  <ul className="space-y-2">
                    {plan.duplicate_candidates.map((dup) => {
                      const key = `${dup.keep_id}:${dup.duplicate_id}`;
                      return (
                        <li
                          key={key}
                          className="rounded-[var(--radius-control)] border border-hairline bg-well p-3 text-xs"
                        >
                          <label className="flex cursor-pointer items-start gap-2.5">
                            <input
                              type="checkbox"
                              checked={selectedMerges.has(key)}
                              onChange={() => toggle(selectedMerges, key, setSelectedMerges)}
                              className="mt-0.5"
                            />
                            <span className="space-y-1">
                              <span className="block font-medium text-ink-primary">
                                Keep: {dup.keep_excerpt}
                              </span>
                              <span className="block text-ink-secondary">
                                Supersede ({Math.round(dup.similarity * 100)}% overlap):{' '}
                                {dup.duplicate_excerpt}
                              </span>
                            </span>
                          </label>
                        </li>
                      );
                    })}
                  </ul>
                )}
              </section>

              <section className="space-y-2">
                <h3 className="text-sm font-medium">
                  Fading temporary notes ({plan.decay_candidates.length})
                </h3>
                {plan.decay_candidates.length === 0 ? (
                  <p className="text-xs text-ink-muted">Nothing stale to archive.</p>
                ) : (
                  <ul className="space-y-2">
                    {plan.decay_candidates.map((item) => (
                      <li
                        key={item.id}
                        className="rounded-[var(--radius-control)] border border-hairline bg-well p-3 text-xs"
                      >
                        <label className="flex cursor-pointer items-start gap-2.5">
                          <input
                            type="checkbox"
                            checked={selectedExpires.has(item.id)}
                            onChange={() => toggle(selectedExpires, item.id, setSelectedExpires)}
                            className="mt-0.5"
                          />
                          <span>
                            <span className="block text-ink-primary">{item.excerpt}</span>
                            <span className="font-mono text-[10px] text-ink-muted">
                              {item.memory_type} · retention {Math.round(item.retention_score * 100)}%
                            </span>
                          </span>
                        </label>
                      </li>
                    ))}
                  </ul>
                )}
              </section>
            </>
          ) : null}
        </div>

        <div className="mt-6 flex items-center justify-end gap-2 border-t border-hairline pt-4">
          <Button variant="ghost" size="sm" onClick={onClose}>
            Cancel
          </Button>
          <Button
            size="sm"
            onClick={() => void handleApply()}
            disabled={loading || applying || !plan}
          >
            {applying && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
            Apply selected
          </Button>
        </div>
      </div>
    </div>
  );
}
