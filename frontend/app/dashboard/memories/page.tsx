'use client';

import React, { useCallback, useEffect, useState } from 'react';
import { useAuth, useUser } from '@/lib/auth-client';
import {
  Database,
  Loader2,
  Plus,
  Search,
  Trash2,
  Upload,
} from 'lucide-react';
import { Sidebar } from '@/components/dashboard/Sidebar';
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
import { api, type MemoryItem } from '@/lib/api';

export default function MemoriesDashboardPage() {
  const { user, isLoaded } = useUser();
  const { getToken } = useAuth();

  const [handle, setHandle] = useState('');
  const [memories, setMemories] = useState<MemoryItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [query, setQuery] = useState('');
  const [searching, setSearching] = useState(false);

  // Create form
  const [narrative, setNarrative] = useState('');
  const [capturedAt, setCapturedAt] = useState('');
  const [photoFile, setPhotoFile] = useState<File | null>(null);
  const [creating, setCreating] = useState(false);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null);

  const loadMemories = useCallback(async (personaHandle: string, q?: string) => {
    const { data, error } = await api.listMemories(personaHandle, q, 50);
    if (error) {
      setNotice({ ok: false, text: `Unable to load memories: ${error}` });
      return;
    }
    setMemories(data?.memories ?? []);
  }, []);

  const userId = user?.id ?? null;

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
      if (budgetRes.error || !budgetRes.data) {
        setNotice({
          ok: false,
          text: `Unable to resolve your persona: ${budgetRes.error || 'Unknown error'}`,
        });
        setLoading(false);
        return;
      }
      const resolvedHandle = budgetRes.data.persona_handle || '';
      setHandle(resolvedHandle);
      if (resolvedHandle) {
        await loadMemories(resolvedHandle);
      }
      if (!cancelled) setLoading(false);
    }
    init();
    return () => {
      cancelled = true;
    };
  }, [userId, isLoaded, getToken, loadMemories]);

  const handleSearch = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!handle) return;
    setSearching(true);
    setNotice(null);
    await loadMemories(handle, query);
    setSearching(false);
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

    let result;
    if (photoFile) {
      const form = new FormData();
      form.append('handle', handle);
      form.append('narrative_text', narrative.trim());
      form.append('source_type', 'manual');
      if (capturedAt) form.append('captured_at', capturedAt);
      form.append('photo', photoFile);
      result = await api.createMemory(form, token);
    } else {
      result = await api.createMemory(
        {
          handle,
          narrative_text: narrative.trim(),
          source_type: 'manual',
          ...(capturedAt ? { captured_at: capturedAt } : {}),
        },
        token
      );
    }

    setCreating(false);
    if (result.error || !result.data) {
      setNotice({ ok: false, text: `Add failed: ${result.error || 'Unknown error'}` });
      return;
    }

    setMemories((prev) => [result.data!, ...prev]);
    setNarrative('');
    setCapturedAt('');
    setPhotoFile(null);
    setNotice({ ok: true, text: 'Memory indexed with embeddings.' });
  };

  const handleDelete = async (id: string) => {
    const token = await getToken();
    if (!token) return;
    setDeletingId(id);
    const { error } = await api.deleteMemory(id, token);
    setDeletingId(null);
    if (error) {
      setNotice({ ok: false, text: `Delete failed: ${error}` });
      return;
    }
    setMemories((prev) => prev.filter((m) => m.id !== id));
  };

  const email = user?.primaryEmailAddress?.emailAddress || null;

  return (
    <div className="flex min-h-screen flex-col bg-void text-ink-primary lg:flex-row">
      <Sidebar active="memories" handle={handle || null} email={email} />

      <div className="flex-1 min-w-0">
        <header className="border-b border-hairline bg-void px-6 py-4">
          <div className="mx-auto flex max-w-6xl items-center justify-between gap-3">
            <div>
              <div className="caliper-label">Operate / Memory Vault</div>
              <h1 className="mt-1 text-xl font-semibold tracking-tight text-ink-primary">
                Autobiographical RAG Archive
              </h1>
            </div>
            <Badge variant="secondary">{memories.length} indexed</Badge>
          </div>
        </header>

        <main className="mx-auto max-w-6xl space-y-6 p-6">
          {notice && (
            <div
              className="rounded-control border px-3.5 py-2.5 font-mono text-[11px]"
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

          <div className="grid gap-6 lg:grid-cols-3">
            <Card className="lg:col-span-1 h-fit">
              <CardHeader>
                <CardTitle className="flex items-center gap-2">
                  <Plus className="h-4 w-4 text-signal" />
                  Add Memory
                </CardTitle>
                <CardDescription>
                  Upload a moment with an optional photo (JPEG, PNG, or WebP, max 10 MB).
                </CardDescription>
              </CardHeader>
              <CardContent>
                <form onSubmit={handleCreate} className="space-y-4">
                  <div className="space-y-2">
                    <Label htmlFor="mem-narrative">Memory Narrative</Label>
                    <Textarea
                      id="mem-narrative"
                      required
                      rows={4}
                      value={narrative}
                      onChange={(e) => setNarrative(e.target.value)}
                      placeholder="Built my first real-time audio pipeline during a weekend sprint in Pune…"
                    />
                  </div>
                  <div className="space-y-2">
                    <Label htmlFor="mem-date">Date (Optional)</Label>
                    <Input
                      id="mem-date"
                      type="date"
                      value={capturedAt}
                      onChange={(e) => setCapturedAt(e.target.value)}
                    />
                  </div>
                  <div className="space-y-2">
                    <Label htmlFor="mem-photo">Photo (Optional)</Label>
                    <label
                      htmlFor="mem-photo"
                      className="flex cursor-pointer items-center justify-between rounded-control border border-hairline bg-well px-3.5 py-2.5 text-xs text-ink-secondary transition-colors hover:border-strong hover:text-ink-primary"
                    >
                      <span className="truncate">
                        {photoFile ? photoFile.name : 'Choose image file'}
                      </span>
                      <Upload className="h-3.5 w-3.5 shrink-0 text-signal" />
                    </label>
                    <input
                      id="mem-photo"
                      type="file"
                      accept="image/jpeg,image/png,image/webp"
                      className="hidden"
                      onChange={(e) => setPhotoFile(e.target.files?.[0] ?? null)}
                    />
                  </div>
                  <Button type="submit" disabled={creating || !handle} className="w-full">
                    {creating ? <Loader2 className="h-4 w-4 animate-spin" /> : <Plus className="h-4 w-4" />}
                    <span>{creating ? 'Indexing…' : 'Save Memory'}</span>
                  </Button>
                </form>
              </CardContent>
            </Card>

            <div className="space-y-4 lg:col-span-2">
              <form onSubmit={handleSearch} className="flex gap-2">
                <Input
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  placeholder="Semantic search memories…"
                  aria-label="Search memories"
                />
                <Button type="submit" variant="ghost" disabled={searching || !handle}>
                  {searching ? <Loader2 className="h-4 w-4 animate-spin" /> : <Search className="h-4 w-4" />}
                  <span>Search</span>
                </Button>
              </form>

              {loading ? (
                <div className="flex items-center justify-center rounded-card border border-hairline bg-chassis p-12">
                  <Loader2 className="h-5 w-5 animate-spin text-signal" />
                </div>
              ) : memories.length === 0 ? (
                <Card>
                  <CardContent className="flex flex-col items-center justify-center gap-2 p-12 text-center">
                    <Database className="h-6 w-6 text-ink-muted" />
                    <div className="text-sm font-medium text-ink-primary">No memories found</div>
                    <p className="text-xs text-ink-secondary">
                      {query ? 'Try a different search query.' : 'Add your first memory to ground twin replies.'}
                    </p>
                  </CardContent>
                </Card>
              ) : (
                <div className="grid gap-4 sm:grid-cols-2">
                  {memories.map((mem) => (
                    <Card key={mem.id} className="flex flex-col overflow-hidden">
                      {(mem.image_url || mem.media_url) && (
                        <div className="aspect-video w-full overflow-hidden border-b border-hairline bg-well">
                          <img
                            src={mem.image_url || mem.media_url || ''}
                            alt={mem.caption || 'Memory photo'}
                            className="h-full w-full object-cover"
                          />
                        </div>
                      )}
                      <CardContent className="flex flex-1 flex-col justify-between gap-3 p-4">
                        <div className="space-y-2">
                          <div className="flex items-center justify-between gap-2">
                            <Badge variant="secondary">{mem.source_type || 'manual'}</Badge>
                            {mem.date && (
                              <span className="font-mono text-[10px] text-ink-muted tabular-nums">
                                {mem.date.slice(0, 10)}
                              </span>
                            )}
                          </div>
                          <p className="text-xs leading-relaxed text-ink-primary">
                            {mem.narrative_text || mem.caption}
                          </p>
                        </div>
                        <div className="flex items-center justify-end pt-1">
                          <Button
                            type="button"
                            variant="ghost"
                            size="sm"
                            disabled={deletingId === mem.id}
                            onClick={() => handleDelete(mem.id)}
                          >
                            {deletingId === mem.id ? (
                              <Loader2 className="h-3.5 w-3.5 animate-spin" />
                            ) : (
                              <Trash2 className="h-3.5 w-3.5 text-state-error" />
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
        </main>
      </div>
    </div>
  );
}
