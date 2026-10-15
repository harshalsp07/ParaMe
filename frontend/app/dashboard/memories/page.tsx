'use client';

import React, { Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import { useAuth, useUser } from '@/lib/auth-client';
import {
  ArchiveRestore,
  Database,
  Download,
  Loader2,
  Pin,
  Plus,
  Search,
  Sparkles,
  Trash2,
  Undo2,
  Upload,
} from 'lucide-react';
import { Sidebar } from '@/components/dashboard/Sidebar';
import { MemoryGraphView } from '@/components/memory/MemoryGraphView';
import {
  ConsolidateDialog,
  type ConsolidatePlan,
} from '@/components/memory/ConsolidateDialog';
import { Button } from '@/components/ui/button';
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card';
import { Badge } from '@/components/ui/badge';
import { Input } from '@/components/ui/input';
import { Textarea } from '@/components/ui/textarea';
import { Label } from '@/components/ui/label';
import {
  api,
  type MemCellDraftPayload,
  type MemoryGraphResponse,
  type MemoryItem,
  type MemoryScene,
  type ReflectResponse,
} from '@/lib/api';

type VaultTab = 'active' | 'scenes' | 'graph' | 'timeline' | 'import';

const MEMORY_TYPES = [
  'world_fact',
  'core_value',
  'experience',
  'stance',
  'boundary',
  'preference',
  'state',
  'episode',
  'qa_pair',
] as const;

function normalizeTab(raw: string | null): VaultTab {
  if (raw === 'scenes' || raw === 'graph' || raw === 'timeline' || raw === 'import') {
    return raw;
  }
  return 'active';
}

function triggerDownload(filename: string, content: string, mime: string) {
  const blob = new Blob([content], { type: mime });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

function MemoriesVaultInner() {
  const { user, isLoaded } = useUser();
  const { getToken } = useAuth();
  const router = useRouter();
  const searchParams = useSearchParams();

  const [tab, setTab] = useState<VaultTab>(() => normalizeTab(searchParams.get('tab')));
  const [handle, setHandle] = useState('');
  const [memories, setMemories] = useState<MemoryItem[]>([]);
  const [scenes, setScenes] = useState<MemoryScene[]>([]);
  const [graphData, setGraphData] = useState<MemoryGraphResponse>({ nodes: [], edges: [] });
  const [loading, setLoading] = useState(true);
  const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null);

  // Search & filters
  const [query, setQuery] = useState('');
  const [typeFilter, setTypeFilter] = useState('');
  const [tagFilter, setTagFilter] = useState('');
  const [includeOwnerOnly, setIncludeOwnerOnly] = useState(true);
  const [includeExpired, setIncludeExpired] = useState(false);
  const [explainMode, setExplainMode] = useState(false);
  const [explainSummary, setExplainSummary] = useState<{
    rewritten_query: string;
    is_low_confidence: boolean;
    max_score: number;
    graph_expanded_count: number;
  } | null>(null);
  const [searching, setSearching] = useState(false);

  // As-of timeline view
  const [asOfDate, setAsOfDate] = useState('');
  const [timelineMemories, setTimelineMemories] = useState<MemoryItem[]>([]);

  // Reflect bar
  const [reflectQuestion, setReflectQuestion] = useState('');
  const [reflecting, setReflecting] = useState(false);
  const [reflectResult, setReflectResult] = useState<ReflectResponse | null>(null);

  // Create form + Extract preview
  const [narrative, setNarrative] = useState('');
  const [memoryType, setMemoryType] = useState<string>('world_fact');
  const [entityTags, setEntityTags] = useState('');
  const [visibility, setVisibility] = useState<'public' | 'owner_only'>('public');
  const [isPinned, setIsPinned] = useState(false);
  const [capturedAt, setCapturedAt] = useState('');
  const [photoFile, setPhotoFile] = useState<File | null>(null);
  const [creating, setCreating] = useState(false);

  const [extractDrafts, setExtractDrafts] = useState<MemCellDraftPayload[]>([]);
  const [extracting, setExtracting] = useState(false);

  // Consolidate preview modal
  const [consolidateOpen, setConsolidateOpen] = useState(false);
  const [consolidateLoading, setConsolidateLoading] = useState(false);
  const [consolidatePlan, setConsolidatePlan] = useState<ConsolidatePlan | null>(null);
  const [consolidateError, setConsolidateError] = useState<string | null>(null);

  // Undo delete toast (6s)
  const [deletedUndo, setDeletedUndo] = useState<MemoryItem | null>(null);
  const undoTimerRef = useRef<number | null>(null);
  const [deletingId, setDeletingId] = useState<string | null>(null);

  const userId = user?.id ?? null;

  useEffect(() => {
    setTab(normalizeTab(searchParams.get('tab')));
  }, [searchParams]);

  const selectTab = useCallback(
    (next: VaultTab) => {
      setTab(next);
      router.replace(next === 'active' ? '/dashboard/memories' : `/dashboard/memories?tab=${next}`, {
        scroll: false,
      });
    },
    [router]
  );

  const loadMemories = useCallback(
    async (
      personaHandle: string,
      opts?: {
        q?: string;
        memory_type?: string;
        tag?: string;
        as_of?: string;
        include_owner_only?: boolean;
        include_expired?: boolean;
        explain?: boolean;
      }
    ) => {
      const token = await getToken();
      const { data, error } = await api.listMemories(personaHandle, {
        q: opts?.q,
        memory_type: opts?.memory_type || undefined,
        tag: opts?.tag || undefined,
        as_of: opts?.as_of || undefined,
        include_owner_only: opts?.include_owner_only ?? includeOwnerOnly,
        include_expired: opts?.include_expired ?? includeExpired,
        explain: opts?.explain ?? explainMode,
        limit: 80,
        token,
      });
      if (error) {
        setNotice({ ok: false, text: `Unable to load memories: ${error}` });
        return;
      }
      if (opts?.as_of) {
        setTimelineMemories(data?.memories ?? []);
      } else {
        setMemories(data?.memories ?? []);
        setExplainSummary(data?.explain_summary ?? null);
      }
    },
    [getToken, includeOwnerOnly, includeExpired, explainMode]
  );

  const loadAux = useCallback(
    async (personaHandle: string) => {
      const token = await getToken();
      const [scenesRes, graphRes] = await Promise.all([
        api.listMemoryScenes(personaHandle),
        token ? api.getMemoryGraph(personaHandle, token) : Promise.resolve({ data: null, error: null }),
      ]);
      if (scenesRes.data?.scenes) setScenes(scenesRes.data.scenes);
      if (graphRes.data) setGraphData(graphRes.data);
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
      await Promise.all([loadMemories(resolvedHandle), loadAux(resolvedHandle)]);
      if (!cancelled) setLoading(false);
    }
    void init();
    return () => {
      cancelled = true;
      if (undoTimerRef.current !== null) {
        window.clearTimeout(undoTimerRef.current);
      }
    };
  }, [userId, isLoaded, getToken, loadMemories, loadAux]);

  const handleSearch = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!handle) return;
    setSearching(true);
    setNotice(null);
    await loadMemories(handle, {
      q: query,
      memory_type: typeFilter,
      tag: tagFilter,
      include_owner_only: includeOwnerOnly,
      include_expired: includeExpired,
      explain: explainMode,
    });
    setSearching(false);
  };

  const handleReflect = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!handle || !reflectQuestion.trim()) return;
    const token = await getToken();
    if (!token) return;
    setReflecting(true);
    setNotice(null);
    const { data, error } = await api.reflectMemories(
      { handle, question: reflectQuestion.trim(), include_owner_only: includeOwnerOnly },
      token
    );
    setReflecting(false);
    if (error || !data) {
      setNotice({ ok: false, text: `Reflection failed: ${error || 'Unknown error'}` });
      return;
    }
    setReflectResult(data);
  };

  const handleExtractPreview = async () => {
    if (!narrative.trim()) return;
    const token = await getToken();
    if (!token) return;
    setExtracting(true);
    const { data, error } = await api.extractMemoryPreview(narrative.trim(), token);
    setExtracting(false);
    if (error || !data) {
      setNotice({ ok: false, text: `Preview failed: ${error || 'Unknown error'}` });
      return;
    }
    setExtractDrafts(data.memcells ?? []);
  };

  const handleSaveExtracted = async () => {
    if (!handle || extractDrafts.length === 0) return;
    const token = await getToken();
    if (!token) return;
    setCreating(true);
    let savedCount = 0;
    for (const draft of extractDrafts) {
      const res = await api.createMemory(
        {
          handle,
          narrative_text: draft.narrative_text,
          memory_type: draft.memory_type || 'world_fact',
          episode_summary: draft.episode_summary ?? undefined,
          foresight_note: draft.foresight_note ?? undefined,
          entity_tags: draft.entity_tags ?? [],
          visibility: draft.visibility || 'public',
          is_pinned: Boolean(draft.is_pinned),
          salience: draft.salience ?? 0.6,
          source_type: 'manual_extract',
        },
        token
      );
      if (res.data) {
        savedCount += 1;
        setMemories((prev) => [res.data!, ...prev]);
      }
    }
    setCreating(false);
    setExtractDrafts([]);
    setNarrative('');
    setNotice({ ok: true, text: `Saved ${savedCount} extracted memory item(s).` });
    void loadAux(handle);
  };

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!handle || !narrative.trim()) return;
    const token = await getToken();
    if (!token) {
      setNotice({ ok: false, text: 'Please sign in again.' });
      return;
    }
    setCreating(true);
    setNotice(null);

    const tags = entityTags
      .split(',')
      .map((t) => t.trim())
      .filter(Boolean);

    let result;
    if (photoFile) {
      const form = new FormData();
      form.append('handle', handle);
      form.append('narrative_text', narrative.trim());
      form.append('source_type', 'manual');
      form.append('memory_type', memoryType);
      form.append('visibility', visibility);
      form.append('is_pinned', String(isPinned));
      if (tags.length) form.append('entity_tags', tags.join(','));
      if (capturedAt) form.append('captured_at', capturedAt);
      form.append('photo', photoFile);
      result = await api.createMemory(form, token);
    } else {
      result = await api.createMemory(
        {
          handle,
          narrative_text: narrative.trim(),
          source_type: 'manual',
          memory_type: memoryType,
          entity_tags: tags,
          visibility,
          is_pinned: isPinned,
          ...(capturedAt ? { captured_at: capturedAt } : {}),
        },
        token
      );
    }

    setCreating(false);
    if (result.error || !result.data) {
      setNotice({ ok: false, text: `Save failed: ${result.error || 'Unknown error'}` });
      return;
    }
    setMemories((prev) => [result.data!, ...prev]);
    setNarrative('');
    setEntityTags('');
    setCapturedAt('');
    setPhotoFile(null);
    setIsPinned(false);
    setNotice({ ok: true, text: 'Memory saved and indexed.' });
    void loadAux(handle);
  };

  const handleTogglePin = async (mem: MemoryItem) => {
    const token = await getToken();
    if (!token) return;
    const { data, error } = await api.updateMemory(
      mem.id,
      { is_pinned: !mem.is_pinned },
      token
    );
    if (error || !data) {
      setNotice({ ok: false, text: `Update failed: ${error || 'Unknown error'}` });
      return;
    }
    setMemories((prev) => prev.map((m) => (m.id === mem.id ? { ...m, ...data } : m)));
  };

  const handleRestoreExpired = async (mem: MemoryItem) => {
    const token = await getToken();
    if (!token) return;
    const { data, error } = await api.updateMemory(mem.id, { restore: true }, token);
    if (error || !data) {
      setNotice({ ok: false, text: `Restore failed: ${error || 'Unknown error'}` });
      return;
    }
    setMemories((prev) => prev.map((m) => (m.id === mem.id ? { ...m, ...data } : m)));
    setNotice({ ok: true, text: 'Restored memory to active recall.' });
  };

  const handleDelete = async (mem: MemoryItem) => {
    const token = await getToken();
    if (!token) return;
    setDeletingId(mem.id);
    const { data, error } = await api.deleteMemory(mem.id, token);
    setDeletingId(null);
    if (error) {
      setNotice({ ok: false, text: `Delete failed: ${error}` });
      return;
    }
    setMemories((prev) => prev.filter((m) => m.id !== mem.id));
    setDeletedUndo(data?.snapshot ?? mem);
    if (undoTimerRef.current !== null) {
      window.clearTimeout(undoTimerRef.current);
    }
    undoTimerRef.current = window.setTimeout(() => {
      setDeletedUndo(null);
    }, 6000);
  };

  const handleUndoDelete = async () => {
    if (!deletedUndo || !handle) return;
    const token = await getToken();
    if (!token) return;
    const snap = deletedUndo;
    setDeletedUndo(null);
    if (undoTimerRef.current !== null) {
      window.clearTimeout(undoTimerRef.current);
    }
    const { data, error } = await api.createMemory(
      {
        handle,
        narrative_text: snap.narrative_text || snap.caption,
        memory_type: snap.memory_type || 'world_fact',
        entity_tags: snap.entity_tags ?? [],
        visibility: snap.visibility === 'owner_only' ? 'owner_only' : 'public',
        is_pinned: Boolean(snap.is_pinned),
        media_url: snap.media_url ?? undefined,
        source_type: snap.source_type || 'manual',
      },
      token
    );
    if (error || !data) {
      setNotice({ ok: false, text: `Undo failed: ${error || 'Unknown error'}` });
      return;
    }
    setMemories((prev) => [data, ...prev]);
    setNotice({ ok: true, text: 'Memory restored.' });
  };

  const openConsolidatePreview = async () => {
    if (!handle) return;
    const token = await getToken();
    if (!token) return;
    setConsolidateOpen(true);
    setConsolidateLoading(true);
    setConsolidateError(null);
    const { data, error } = await api.consolidateMemories(
      { handle, dry_run: true },
      token
    );
    setConsolidateLoading(false);
    if (error || !data) {
      setConsolidateError(error || 'Could not generate preview.');
      return;
    }
    setConsolidatePlan(data);
  };

  const applyConsolidate = async (payload: {
    apply_clusters: boolean;
    merge_pairs: Array<[string, string]>;
    expire_ids: string[];
  }) => {
    if (!handle) return;
    const token = await getToken();
    if (!token) return;
    const { data, error } = await api.consolidateMemories(
      { handle, dry_run: false, ...payload },
      token
    );
    if (error || !data) {
      setConsolidateError(error || 'Apply failed.');
      return;
    }
    setConsolidateOpen(false);
    setNotice({
      ok: true,
      text: `Created ${data.applied.scenes_created} scene(s), merged ${data.applied.merged}, archived ${data.applied.expired}.`,
    });
    await Promise.all([loadMemories(handle), loadAux(handle)]);
  };

  const handleExport = async (format: 'markdown' | 'json') => {
    if (!handle) return;
    const token = await getToken();
    if (!token) return;
    const { content, filename, error } = await api.exportMemoryPack(
      handle,
      format,
      token,
      includeOwnerOnly
    );
    if (error || !content) {
      setNotice({ ok: false, text: `Export failed: ${error || 'Unknown error'}` });
      return;
    }
    triggerDownload(
      filename,
      content,
      format === 'markdown' ? 'text/markdown;charset=utf-8' : 'application/json;charset=utf-8'
    );
    setNotice({ ok: true, text: `Downloaded ${filename}.` });
  };

  const availableTags = useMemo(() => {
    const set = new Set<string>();
    for (const m of memories) {
      for (const t of m.entity_tags ?? []) {
        set.add(t);
      }
    }
    return Array.from(set).sort().slice(0, 12);
  }, [memories]);

  const email = user?.primaryEmailAddress?.emailAddress || null;

  return (
    <div className="flex min-h-screen flex-col bg-void text-ink-primary lg:flex-row">
      <Sidebar active="memories" handle={handle || null} email={email} />

      <div className="min-w-0 flex-1">
        <header className="border-b border-hairline bg-void px-6 py-4">
          <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-3">
            <div>
              <div className="caliper-label">Operate / Memory Vault</div>
              <h1 className="mt-1 text-xl font-semibold tracking-tight text-ink-primary">
                Memory OS archive
              </h1>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <Badge variant="secondary" className="tabular-nums">
                {memories.length} shown
              </Badge>
              <Button
                type="button"
                size="sm"
                variant="ghost"
                disabled={!handle}
                onClick={() => void openConsolidatePreview()}
              >
                <Sparkles className="h-3.5 w-3.5 text-signal" aria-hidden="true" />
                <span>Preview cleanup</span>
              </Button>
            </div>
          </div>

          <div
            role="tablist"
            aria-label="Memory vault views"
            className="mx-auto mt-4 flex max-w-6xl flex-wrap gap-1"
          >
            {(
              [
                ['active', 'Active'],
                ['scenes', `Scenes (${scenes.length})`],
                ['graph', 'Graph'],
                ['timeline', 'Timeline'],
                ['import', 'Import & Export'],
              ] as Array<[VaultTab, string]>
            ).map(([id, label]) => (
              <button
                key={id}
                role="tab"
                type="button"
                aria-selected={tab === id}
                onClick={() => selectTab(id)}
                className="rounded-t-[8px] border-b-2 px-3.5 py-2 text-xs font-medium transition-colors duration-150 ease-detent"
                style={{
                  borderColor: tab === id ? 'var(--accent-signal)' : 'transparent',
                  color: tab === id ? 'var(--ink-primary)' : 'var(--ink-muted)',
                }}
              >
                {label}
              </button>
            ))}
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

          {deletedUndo && (
            <div
              role="status"
              className="flex flex-wrap items-center justify-between gap-3 rounded-control border border-strong bg-raised px-4 py-2.5 text-xs"
            >
              <span>Deleted memory item. Undo is available for 6 seconds.</span>
              <Button size="sm" variant="ghost" onClick={() => void handleUndoDelete()}>
                <Undo2 className="h-3.5 w-3.5 text-signal" aria-hidden="true" />
                <span>Undo delete</span>
              </Button>
            </div>
          )}

          {tab === 'active' && (
            <div className="grid gap-6 lg:grid-cols-12">
              <Card className="h-fit lg:col-span-4">
                <CardHeader>
                  <CardTitle className="flex items-center gap-2 text-base">
                    <Plus className="h-4 w-4 text-signal" aria-hidden="true" />
                    Retain memory
                  </CardTitle>
                  <CardDescription>
                    Save directly or click Extract notes to split a paragraph into typed facts.
                  </CardDescription>
                </CardHeader>
                <CardContent className="space-y-4">
                  <form onSubmit={handleCreate} className="space-y-3.5">
                    <div className="space-y-1.5">
                      <Label htmlFor="mem-narrative">Narrative</Label>
                      <Textarea
                        id="mem-narrative"
                        required
                        rows={4}
                        value={narrative}
                        onChange={(e) => setNarrative(e.target.value)}
                        placeholder="Built a low-latency voice agent during a weekend sprint in Pune…"
                      />
                    </div>
                    <div className="grid gap-3 sm:grid-cols-2">
                      <label className="space-y-1 text-xs">
                        <span className="font-medium text-ink-primary">Type</span>
                        <select
                          value={memoryType}
                          onChange={(e) => setMemoryType(e.target.value)}
                          className="w-full rounded-control border border-hairline bg-well px-2.5 py-2 text-xs text-ink-primary"
                        >
                          {MEMORY_TYPES.map((t) => (
                            <option key={t} value={t}>
                              {t.replace('_', ' ')}
                            </option>
                          ))}
                        </select>
                      </label>
                      <label className="space-y-1 text-xs">
                        <span className="font-medium text-ink-primary">Visibility</span>
                        <select
                          value={visibility}
                          onChange={(e) =>
                            setVisibility(e.target.value === 'owner_only' ? 'owner_only' : 'public')
                          }
                          className="w-full rounded-control border border-hairline bg-well px-2.5 py-2 text-xs text-ink-primary"
                        >
                          <option value="public">Public twin</option>
                          <option value="owner_only">Only you</option>
                        </select>
                      </label>
                    </div>
                    <div className="grid gap-3 sm:grid-cols-2">
                      <div className="space-y-1.5">
                        <Label htmlFor="mem-tags">Tags</Label>
                        <Input
                          id="mem-tags"
                          value={entityTags}
                          onChange={(e) => setEntityTags(e.target.value)}
                          placeholder="audio, pune, values"
                        />
                      </div>
                      <div className="space-y-1.5">
                        <Label htmlFor="mem-date">Date</Label>
                        <Input
                          id="mem-date"
                          type="date"
                          value={capturedAt}
                          onChange={(e) => setCapturedAt(e.target.value)}
                        />
                      </div>
                    </div>
                    <div className="flex items-center justify-between gap-2">
                      <label className="flex cursor-pointer items-center gap-2 text-xs text-ink-primary">
                        <input
                          type="checkbox"
                          checked={isPinned}
                          onChange={(e) => setIsPinned(e.target.checked)}
                        />
                        <Pin className="h-3.5 w-3.5 text-signal" aria-hidden="true" />
                        <span>Pin (immune to decay)</span>
                      </label>
                    </div>
                    <div className="space-y-1.5">
                      <Label htmlFor="mem-photo">Photo (optional, max 10 MB)</Label>
                      <label
                        htmlFor="mem-photo"
                        className="flex cursor-pointer items-center justify-between rounded-control border border-hairline bg-well px-3 py-2 text-xs text-ink-secondary hover:border-strong hover:text-ink-primary"
                      >
                        <span className="truncate">
                          {photoFile ? photoFile.name : 'Choose JPEG, PNG, or WebP'}
                        </span>
                        <Upload className="h-3.5 w-3.5 shrink-0 text-signal" aria-hidden="true" />
                      </label>
                      <input
                        id="mem-photo"
                        type="file"
                        accept="image/jpeg,image/png,image/webp"
                        className="hidden"
                        onChange={(e) => setPhotoFile(e.target.files?.[0] ?? null)}
                      />
                    </div>
                    <div className="flex gap-2">
                      <Button
                        type="button"
                        variant="ghost"
                        disabled={extracting || !narrative.trim()}
                        onClick={() => void handleExtractPreview()}
                        className="flex-1"
                      >
                        {extracting ? (
                          <Loader2 className="h-3.5 w-3.5 animate-spin" />
                        ) : (
                          <Sparkles className="h-3.5 w-3.5 text-oxide" aria-hidden="true" />
                        )}
                        <span>Extract notes</span>
                      </Button>
                      <Button type="submit" disabled={creating || !handle} className="flex-1">
                        {creating ? (
                          <Loader2 className="h-3.5 w-3.5 animate-spin" />
                        ) : (
                          <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                        )}
                        <span>Save memory</span>
                      </Button>
                    </div>
                  </form>

                  {extractDrafts.length > 0 && (
                    <div className="space-y-2 border-t border-hairline pt-3">
                      <div className="caliper-label text-oxide">
                        Preview ({extractDrafts.length} draft cells)
                      </div>
                      <ul className="space-y-2 text-xs">
                        {extractDrafts.map((d, i) => (
                          <li
                            key={i}
                            className="rounded-control border border-hairline bg-well p-2.5"
                          >
                            <div className="font-mono text-[10px] text-ink-muted">
                              {(d.memory_type || 'world_fact').replace('_', ' ')}
                            </div>
                            <p className="mt-1 text-ink-primary">{d.narrative_text}</p>
                          </li>
                        ))}
                      </ul>
                      <Button
                        size="sm"
                        className="w-full"
                        disabled={creating}
                        onClick={() => void handleSaveExtracted()}
                      >
                        Save all drafts
                      </Button>
                    </div>
                  )}
                </CardContent>
              </Card>

              <div className="space-y-4 lg:col-span-8">
                {/* Reflect Bar */}
                <form
                  onSubmit={handleReflect}
                  className="flex flex-col gap-2 rounded-card border border-hairline bg-chassis p-3.5 sm:flex-row"
                >
                  <Input
                    value={reflectQuestion}
                    onChange={(e) => setReflectQuestion(e.target.value)}
                    placeholder="Ask across all memories (e.g., What trade-offs do I repeat?)"
                    aria-label="Reflect across memories"
                  />
                  <Button type="submit" variant="ghost" disabled={reflecting || !handle}>
                    {reflecting ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <Sparkles className="h-3.5 w-3.5 text-signal" aria-hidden="true" />
                    )}
                    <span>Reflect</span>
                  </Button>
                </form>

                {reflectResult && (
                  <Card>
                    <CardHeader className="pb-2">
                      <div className="flex items-center justify-between gap-2">
                        <CardTitle className="text-sm">Reflection</CardTitle>
                        <Badge variant="secondary">
                          {reflectResult.evidence_count} citations
                        </Badge>
                      </div>
                    </CardHeader>
                    <CardContent className="space-y-2 text-xs">
                      <p className="leading-relaxed text-ink-primary">
                        {reflectResult.synthesis}
                      </p>
                      {reflectResult.citations.length > 0 && (
                        <ul className="divide-y divide-hairline border-t border-hairline pt-2 text-ink-secondary">
                          {reflectResult.citations.map((c) => (
                            <li key={c.id} className="py-1.5">
                              {c.snippet}
                            </li>
                          ))}
                        </ul>
                      )}
                    </CardContent>
                  </Card>
                )}

                {/* Search & filters */}
                <form onSubmit={handleSearch} className="space-y-2.5">
                  <div className="flex gap-2">
                    <Input
                      value={query}
                      onChange={(e) => setQuery(e.target.value)}
                      placeholder="Search memories with hybrid vector + keyword recall…"
                      aria-label="Search memories"
                    />
                    <Button type="submit" variant="ghost" disabled={searching || !handle}>
                      {searching ? (
                        <Loader2 className="h-4 w-4 animate-spin" />
                      ) : (
                        <Search className="h-4 w-4" aria-hidden="true" />
                      )}
                      <span>Search</span>
                    </Button>
                  </div>

                  <div className="flex flex-wrap items-center gap-3 text-[11px] text-ink-secondary">
                    <select
                      aria-label="Filter by memory type"
                      value={typeFilter}
                      onChange={(e) => setTypeFilter(e.target.value)}
                      className="rounded-[6px] border border-hairline bg-chassis px-2 py-1 text-xs text-ink-primary"
                    >
                      <option value="">All types</option>
                      {MEMORY_TYPES.map((t) => (
                        <option key={t} value={t}>
                          {t.replace('_', ' ')}
                        </option>
                      ))}
                    </select>
                    {availableTags.length > 0 && (
                      <select
                        aria-label="Filter by tag"
                        value={tagFilter}
                        onChange={(e) => setTagFilter(e.target.value)}
                        className="rounded-[6px] border border-hairline bg-chassis px-2 py-1 text-xs text-ink-primary"
                      >
                        <option value="">All tags</option>
                        {availableTags.map((t) => (
                          <option key={t} value={t}>
                            #{t}
                          </option>
                        ))}
                      </select>
                    )}
                    <label className="flex cursor-pointer items-center gap-1.5">
                      <input
                        type="checkbox"
                        checked={includeOwnerOnly}
                        onChange={(e) => setIncludeOwnerOnly(e.target.checked)}
                      />
                      Only you
                    </label>
                    <label className="flex cursor-pointer items-center gap-1.5">
                      <input
                        type="checkbox"
                        checked={includeExpired}
                        onChange={(e) => setIncludeExpired(e.target.checked)}
                      />
                      Show archived
                    </label>
                    <label className="flex cursor-pointer items-center gap-1.5">
                      <input
                        type="checkbox"
                        checked={explainMode}
                        onChange={(e) => setExplainMode(e.target.checked)}
                      />
                      Explain recall
                    </label>
                  </div>
                </form>

                {explainSummary && (
                  <div className="flex flex-wrap items-center gap-x-4 gap-y-1 rounded-control border border-hairline bg-well px-3 py-2 font-mono text-[10px] text-ink-secondary">
                    <span>query=&quot;{explainSummary.rewritten_query}&quot;</span>
                    <span>max={explainSummary.max_score.toFixed(4)}</span>
                    <span>graph_expanded={explainSummary.graph_expanded_count}</span>
                    <span>
                      {explainSummary.is_low_confidence ? 'low confidence' : 'sufficient'}
                    </span>
                  </div>
                )}

                {loading ? (
                  <div className="flex items-center justify-center rounded-card border border-hairline bg-chassis p-12 text-xs text-ink-secondary">
                    <Loader2 className="mr-2 h-4 w-4 animate-spin text-signal" />
                    Loading memory vault…
                  </div>
                ) : memories.length === 0 ? (
                  <Card>
                    <CardContent className="flex flex-col items-center justify-center gap-2 p-12 text-center">
                      <Database className="h-6 w-6 text-ink-muted" aria-hidden="true" />
                      <div className="text-sm font-medium text-ink-primary">No memories found</div>
                      <p className="text-xs text-ink-secondary">
                        {query
                          ? 'Try a broader phrase or turn off filters.'
                          : 'Add a memory on the left or complete the core-value interview.'}
                      </p>
                    </CardContent>
                  </Card>
                ) : (
                  <div className="grid gap-4 sm:grid-cols-2">
                    {memories.map((mem) => (
                      <Card key={mem.id} className="flex flex-col overflow-hidden">
                        {(mem.image_url || mem.media_url) && (
                          <div className="aspect-video w-full overflow-hidden border-b border-hairline bg-well">
                            {/* eslint-disable-next-line @next/next/no-img-element */}
                            <img
                              src={mem.image_url || mem.media_url || ''}
                              alt={mem.caption || 'Memory photo'}
                              className="h-full w-full object-cover"
                            />
                          </div>
                        )}
                        <CardContent className="flex flex-1 flex-col justify-between gap-3 p-4">
                          <div className="space-y-2">
                            <div className="flex flex-wrap items-center justify-between gap-1.5">
                              <div className="flex flex-wrap items-center gap-1.5">
                                <Badge variant="secondary">
                                  {(mem.memory_type || 'world_fact').replace('_', ' ')}
                                </Badge>
                                {mem.visibility === 'owner_only' && (
                                  <span className="rounded-[6px] border border-strong bg-well px-1.5 py-0.5 font-mono text-[10px] text-oxide">
                                    only you
                                  </span>
                                )}
                                {mem.valid_until && (
                                  <span className="rounded-[6px] border border-hairline bg-well px-1.5 py-0.5 font-mono text-[10px] text-state-warn">
                                    archived
                                  </span>
                                )}
                              </div>
                              {mem.date && (
                                <span className="font-mono text-[10px] text-ink-muted tabular-nums">
                                  {mem.date.slice(0, 10)}
                                </span>
                              )}
                            </div>
                            <p className="text-xs leading-relaxed text-ink-primary">
                              {mem.narrative_text || mem.caption}
                            </p>
                            {(mem.entity_tags?.length ?? 0) > 0 && (
                              <div className="flex flex-wrap gap-1">
                                {mem.entity_tags!.map((tag) => (
                                  <span
                                    key={tag}
                                    className="rounded-[6px] border border-hairline bg-well px-1.5 py-0.5 font-mono text-[10px] text-ink-muted"
                                  >
                                    #{tag}
                                  </span>
                                ))}
                              </div>
                            )}
                            {mem.explain && (
                              <div className="rounded-[6px] border border-hairline bg-well px-2 py-1 font-mono text-[10px] text-ink-muted">
                                vec:{mem.explain.vector_rank ?? '—'} fts:
                                {mem.explain.fts_rank ?? '—'} ret:
                                {Math.round(mem.explain.retention_score * 100)}%
                                {mem.explain.via_edge ? ` · ${mem.explain.via_edge}` : ''}
                              </div>
                            )}
                          </div>
                          <div className="flex items-center justify-between gap-2 border-t border-hairline pt-2.5">
                            <div className="flex items-center gap-1">
                              <Button
                                type="button"
                                variant="ghost"
                                size="sm"
                                onClick={() => void handleTogglePin(mem)}
                                aria-label={mem.is_pinned ? 'Unpin memory' : 'Pin memory'}
                              >
                                <Pin
                                  className="h-3.5 w-3.5"
                                  style={{
                                    color: mem.is_pinned
                                      ? 'var(--accent-signal)'
                                      : 'var(--ink-muted)',
                                  }}
                                  aria-hidden="true"
                                />
                                <span>{mem.is_pinned ? 'Pinned' : 'Pin'}</span>
                              </Button>
                              {mem.valid_until && (
                                <Button
                                  type="button"
                                  variant="ghost"
                                  size="sm"
                                  onClick={() => void handleRestoreExpired(mem)}
                                >
                                  <ArchiveRestore className="h-3.5 w-3.5" aria-hidden="true" />
                                  <span>Restore</span>
                                </Button>
                              )}
                            </div>
                            <Button
                              type="button"
                              variant="ghost"
                              size="sm"
                              disabled={deletingId === mem.id}
                              onClick={() => void handleDelete(mem)}
                            >
                              {deletingId === mem.id ? (
                                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                              ) : (
                                <Trash2 className="h-3.5 w-3.5 text-state-error" aria-hidden="true" />
                              )}
                              <span>Delete</span>
                            </Button>
                          </div>
                        </CardContent>
                      </Card>
                    ))}
                  </div>
                )}
              </div>
            </div>
          )}

          {tab === 'scenes' && (
            <div className="space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <p className="text-sm text-ink-secondary">
                  Grouped memory chapters created automatically when related tags repeat.
                </p>
                <Button size="sm" variant="ghost" onClick={() => void openConsolidatePreview()}>
                  <Sparkles className="h-3.5 w-3.5 text-signal" aria-hidden="true" />
                  <span>Preview clusters</span>
                </Button>
              </div>
              {scenes.length === 0 ? (
                <Card>
                  <CardContent className="p-10 text-center text-xs text-ink-secondary">
                    No scenes yet. Add tagged memories and run Preview clusters to group them.
                  </CardContent>
                </Card>
              ) : (
                <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
                  {scenes.map((sc) => (
                    <Card key={sc.id}>
                      <CardHeader>
                        <CardTitle className="text-base">{sc.title}</CardTitle>
                        <CardDescription>{sc.member_count} linked memories</CardDescription>
                      </CardHeader>
                      <CardContent className="space-y-3 text-xs">
                        <p className="text-ink-secondary">{sc.summary}</p>
                        <div className="flex flex-wrap gap-1">
                          {sc.entity_tags.map((t) => (
                            <span
                              key={t}
                              className="rounded-[6px] border border-hairline bg-well px-1.5 py-0.5 font-mono text-[10px] text-ink-muted"
                            >
                              #{t}
                            </span>
                          ))}
                        </div>
                      </CardContent>
                    </Card>
                  ))}
                </div>
              )}
            </div>
          )}

          {tab === 'graph' && (
            <MemoryGraphView
              nodes={graphData.nodes}
              edges={graphData.edges}
              onSelectNode={() => selectTab('active')}
            />
          )}

          {tab === 'timeline' && (
            <div className="space-y-4">
              <div className="flex flex-wrap items-end gap-3 rounded-card border border-hairline bg-chassis p-4">
                <div className="space-y-1.5">
                  <Label htmlFor="as-of-date">Inspect twin memory as of date</Label>
                  <Input
                    id="as-of-date"
                    type="date"
                    value={asOfDate}
                    onChange={(e) => setAsOfDate(e.target.value)}
                  />
                </div>
                <Button
                  type="button"
                  disabled={!asOfDate || !handle}
                  onClick={() =>
                    void loadMemories(handle, {
                      as_of: `${asOfDate}T23:59:59Z`,
                      include_owner_only: includeOwnerOnly,
                    })
                  }
                >
                  Load snapshot
                </Button>
              </div>
              {timelineMemories.length === 0 ? (
                <Card>
                  <CardContent className="p-8 text-center text-xs text-ink-secondary">
                    Pick a date above to inspect what your twin knew and believed at that point.
                  </CardContent>
                </Card>
              ) : (
                <ul className="divide-y divide-hairline rounded-card border border-hairline bg-chassis">
                  {timelineMemories.map((m) => (
                    <li key={m.id} className="space-y-1 p-4 text-xs">
                      <div className="flex items-center justify-between gap-2 font-mono text-[10px] text-ink-muted">
                        <span>{(m.memory_type || 'world_fact').replace('_', ' ')}</span>
                        <span>{m.valid_from?.slice(0, 10) || '—'}</span>
                      </div>
                      <p className="text-ink-primary">{m.narrative_text || m.caption}</p>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}

          {tab === 'import' && (
            <div className="grid gap-6 md:grid-cols-2">
              <Card>
                <CardHeader>
                  <CardTitle className="flex items-center gap-2 text-base">
                    <Download className="h-4 w-4 text-signal" aria-hidden="true" />
                    Export memory pack
                  </CardTitle>
                  <CardDescription>
                    Download a portable copy of your pinned identity block, scenes, and memories.
                  </CardDescription>
                </CardHeader>
                <CardContent className="flex flex-wrap gap-3">
                  <Button
                    variant="ghost"
                    disabled={!handle}
                    onClick={() => void handleExport('markdown')}
                  >
                    <Download className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>Download Markdown</span>
                  </Button>
                  <Button
                    variant="ghost"
                    disabled={!handle}
                    onClick={() => void handleExport('json')}
                  >
                    <Download className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>Download JSON</span>
                  </Button>
                </CardContent>
              </Card>

              <Card>
                <CardHeader>
                  <CardTitle className="text-base">Memory OS architecture</CardTitle>
                  <CardDescription>
                    Hybrid pgvector + full-text recall, temporal edges, and pinned values.
                  </CardDescription>
                </CardHeader>
                <CardContent>
                  {/* eslint-disable-next-line @next/next/no-img-element */}
                  <img
                    src="/images/diagrams/memory-os-schematic.svg"
                    alt="Schematic of ParaMe Memory OS retention, recall, graph, and reflection flow"
                    className="w-full rounded-control border border-hairline bg-well p-2"
                  />
                </CardContent>
              </Card>
            </div>
          )}
        </main>
      </div>

      <ConsolidateDialog
        open={consolidateOpen}
        loading={consolidateLoading}
        plan={consolidatePlan}
        error={consolidateError}
        onClose={() => setConsolidateOpen(false)}
        onApply={applyConsolidate}
      />
    </div>
  );
}

export default function MemoriesDashboardPage() {
  return (
    <Suspense
      fallback={
        <div className="flex min-h-screen items-center justify-center bg-void text-ink-primary">
          <Loader2 className="h-5 w-5 animate-spin text-signal" />
        </div>
      }
    >
      <MemoriesVaultInner />
    </Suspense>
  );
}
