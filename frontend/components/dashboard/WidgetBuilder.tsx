'use client';

import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Check, Code, Copy, ExternalLink, Play, Square } from 'lucide-react';
import { Button } from '@/components/ui/button';
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { SCENES, type SceneId } from '@/lib/twin/scenes';

type SnippetTab = 'html' | 'nextjs' | 'api' | 'iframe' | 'mcp';

export interface WidgetBuilderProps {
  handle: string;
  appUrl?: string;
  apiBaseUrl?: string;
}

export function WidgetBuilder({
  handle,
  appUrl = process.env.NEXT_PUBLIC_APP_URL || 'https://parame.harshalsp.com',
  apiBaseUrl = process.env.NEXT_PUBLIC_API_URL || 'https://api.harshalsp.com',
}: WidgetBuilderProps) {
  const safeHandle = handle || 'harshal';
  const cleanAppUrl = appUrl.replace(/\/+$/, '');
  const cleanApiUrl = apiBaseUrl.replace(/\/+$/, '');

  const [position, setPosition] = useState<'bottom-right' | 'bottom-left'>('bottom-right');
  const [theme, setTheme] = useState<'obsidian' | 'ceramic'>('obsidian');
  const [scene, setScene] = useState<SceneId>('warm_atelier');
  const [size, setSize] = useState<'regular' | 'compact'>('regular');
  const [mode, setMode] = useState<'floating' | 'inline' | 'trigger-only'>('floating');
  const [greeting, setGreeting] = useState('');
  const [preloadHover, setPreloadHover] = useState(false);

  const [activeTab, setActiveTab] = useState<SnippetTab>('html');
  const [copied, setCopied] = useState(false);
  const [liveMounted, setLiveMounted] = useState(false);
  const testScriptRef = useRef<HTMLScriptElement | null>(null);

  const snippets = useMemo(() => {
    const attrs = [
      `src="${cleanAppUrl}/widget.js"`,
      `data-twin="${safeHandle}"`,
      `data-domain="${cleanAppUrl}"`,
      position !== 'bottom-right' ? `data-position="${position}"` : '',
      theme !== 'obsidian' ? `data-theme="${theme}"` : '',
      scene !== 'warm_atelier' ? `data-scene="${scene}"` : '',
      size !== 'regular' ? `data-size="${size}"` : '',
      mode !== 'floating' ? `data-mode="${mode}"` : '',
      mode === 'inline' ? `data-target="#parame-embed"` : '',
      greeting.trim()
        ? `data-greeting="${greeting
            .trim()
            .replace(/&/g, '&amp;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')}"`
        : '',
      preloadHover ? `data-preload="hover"` : '',
      'defer',
    ]
      .filter(Boolean)
      .join(' ');

    const embedQs = new URLSearchParams();
    embedQs.set('theme', theme);
    embedQs.set('scene', scene);
    if (size === 'compact') embedQs.set('compact', '1');
    if (greeting.trim()) embedQs.set('greeting', greeting.trim());

    return {
      html:
        mode === 'inline'
          ? `<div id="parame-embed"></div>\n<script ${attrs}></script>`
          : `<script ${attrs}></script>`,
      nextjs: `import Script from 'next/script';\n\n<Script\n  src="${cleanAppUrl}/widget.js"\n  data-twin="${safeHandle}"\n  data-domain="${cleanAppUrl}"\n  data-theme="${theme}"\n  data-scene="${scene}"\n  data-position="${position}"\n  strategy="afterInteractive"\n/>`,
      api: `<button type="button" data-parame-open data-parame-prompt="What are you building?">\n  Ask ${safeHandle}'s twin\n</button>\n\n<script>\n  window.ParaMeWidget?.on('ready', () => console.log('Twin ready'));\n  // Methods: open(), close(), toggle(), ask(text), setScene(id), setTheme(mode), destroy()\n</script>`,
      iframe: `<iframe\n  src="${cleanAppUrl}/embed/${encodeURIComponent(safeHandle)}?${embedQs.toString()}"\n  allow="microphone; autoplay; camera; clipboard-write"\n  title="${safeHandle} AI Twin"\n  style="width: ${size === 'compact' ? '344px' : '392px'}; height: ${size === 'compact' ? '520px' : '600px'}; border: 0; border-radius: 14px;"\n></iframe>`,
      mcp: JSON.stringify(
        {
          mcpServers: {
            [`parame-${safeHandle}`]: {
              url: `${cleanApiUrl}/mcp`,
              headers: {
                'X-Persona-Handle': safeHandle,
              },
            },
          },
        },
        null,
        2
      ),
    };
  }, [cleanAppUrl, cleanApiUrl, safeHandle, position, theme, scene, size, mode, greeting, preloadHover]);

  const unmountTestWidget = () => {
    const w = window as unknown as { ParaMeWidget?: { destroy?: () => void } };
    w.ParaMeWidget?.destroy?.();
    if (testScriptRef.current && testScriptRef.current.parentNode) {
      testScriptRef.current.parentNode.removeChild(testScriptRef.current);
      testScriptRef.current = null;
    }
    setLiveMounted(false);
  };

  useEffect(() => {
    return () => {
      unmountTestWidget();
    };
  }, []);

  const toggleLiveTest = () => {
    if (liveMounted) {
      unmountTestWidget();
      return;
    }
    const script = document.createElement('script');
    script.src = '/widget.js';
    script.setAttribute('data-twin', safeHandle);
    script.setAttribute('data-domain', window.location.origin);
    script.setAttribute('data-position', position);
    script.setAttribute('data-theme', theme);
    script.setAttribute('data-scene', scene);
    script.setAttribute('data-size', size);
    script.setAttribute('data-mode', mode === 'inline' ? 'floating' : mode);
    if (greeting.trim()) script.setAttribute('data-greeting', greeting.trim());
    if (preloadHover) script.setAttribute('data-preload', 'hover');
    document.body.appendChild(script);
    testScriptRef.current = script;
    setLiveMounted(true);
  };

  const handleCopy = () => {
    void navigator.clipboard.writeText(snippets[activeTab]);
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1800);
  };

  return (
    <Card>
      <CardHeader>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <CardTitle className="flex items-center gap-2">
              <Code className="h-4 w-4 text-signal" aria-hidden="true" />
              Embeddable Shadow-DOM widget
            </CardTitle>
            <CardDescription>
              Zero dependencies, lazy iframe (loads 0 KB until clicked), isolated from your site CSS.
            </CardDescription>
          </div>
          <div className="flex items-center gap-2">
            <Button type="button" size="sm" variant="ghost" onClick={toggleLiveTest}>
              {liveMounted ? (
                <Square className="h-3.5 w-3.5 text-signal" aria-hidden="true" />
              ) : (
                <Play className="h-3.5 w-3.5 text-state-live" aria-hidden="true" />
              )}
              <span>{liveMounted ? 'Remove live test' : 'Test live widget'}</span>
            </Button>
            <Button type="button" size="sm" onClick={handleCopy}>
              {copied ? (
                <Check className="h-3.5 w-3.5" aria-hidden="true" />
              ) : (
                <Copy className="h-3.5 w-3.5" aria-hidden="true" />
              )}
              <span>{copied ? 'Copied' : 'Copy snippet'}</span>
            </Button>
          </div>
        </div>
      </CardHeader>

      <CardContent className="space-y-6">
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          <label className="space-y-1 text-xs">
            <span className="font-medium text-ink-primary">Mode</span>
            <select
              value={mode}
              onChange={(e) => setMode(e.target.value as 'floating' | 'inline' | 'trigger-only')}
              className="w-full rounded-control border border-hairline bg-well px-2.5 py-2 text-xs text-ink-primary"
            >
              <option value="floating">Floating bubble</option>
              <option value="inline">Inline container</option>
              <option value="trigger-only">Custom button trigger</option>
            </select>
          </label>
          <label className="space-y-1 text-xs">
            <span className="font-medium text-ink-primary">Position</span>
            <select
              value={position}
              onChange={(e) => setPosition(e.target.value as 'bottom-right' | 'bottom-left')}
              className="w-full rounded-control border border-hairline bg-well px-2.5 py-2 text-xs text-ink-primary"
            >
              <option value="bottom-right">Bottom right</option>
              <option value="bottom-left">Bottom left</option>
            </select>
          </label>
          <label className="space-y-1 text-xs">
            <span className="font-medium text-ink-primary">Theme</span>
            <select
              value={theme}
              onChange={(e) => setTheme(e.target.value as 'obsidian' | 'ceramic')}
              className="w-full rounded-control border border-hairline bg-well px-2.5 py-2 text-xs text-ink-primary"
            >
              <option value="obsidian">Obsidian Matte (dark)</option>
              <option value="ceramic">Ceramic Lab (light)</option>
            </select>
          </label>
          <label className="space-y-1 text-xs">
            <span className="font-medium text-ink-primary">Studio backdrop</span>
            <select
              value={scene}
              onChange={(e) => setScene(e.target.value as SceneId)}
              className="w-full rounded-control border border-hairline bg-well px-2.5 py-2 text-xs text-ink-primary"
            >
              {SCENES.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.label}
                </option>
              ))}
            </select>
          </label>
          <label className="space-y-1 text-xs">
            <span className="font-medium text-ink-primary">Size</span>
            <select
              value={size}
              onChange={(e) => setSize(e.target.value as 'regular' | 'compact')}
              className="w-full rounded-control border border-hairline bg-well px-2.5 py-2 text-xs text-ink-primary"
            >
              <option value="regular">Regular (392 × 600)</option>
              <option value="compact">Compact (344 × 520)</option>
            </select>
          </label>
          <div className="space-y-1 text-xs">
            <Label htmlFor="widget-greeting">Greeting override</Label>
            <Input
              id="widget-greeting"
              value={greeting}
              onChange={(e) => setGreeting(e.target.value)}
              placeholder="Optional first message"
              className="h-9 text-xs"
            />
          </div>
        </div>

        <label className="flex cursor-pointer items-center gap-2 text-xs text-ink-secondary">
          <input
            type="checkbox"
            checked={preloadHover}
            onChange={(e) => setPreloadHover(e.target.checked)}
          />
          <span>Preload iframe on launcher hover</span>
        </label>

        <div className="space-y-2">
          <div role="tablist" aria-label="Embed snippet format" className="flex flex-wrap gap-1 border-b border-hairline">
            {(
              [
                ['html', 'HTML / Webflow'],
                ['nextjs', 'Next.js'],
                ['api', 'Trigger / JS API'],
                ['iframe', 'Direct iframe'],
                ['mcp', 'MCP JSON'],
              ] as Array<[SnippetTab, string]>
            ).map(([id, label]) => (
              <button
                key={id}
                role="tab"
                type="button"
                aria-selected={activeTab === id}
                onClick={() => setActiveTab(id)}
                className="border-b-2 px-3 py-2 text-xs font-medium transition-colors"
                style={{
                  borderColor: activeTab === id ? 'var(--accent-signal)' : 'transparent',
                  color: activeTab === id ? 'var(--ink-primary)' : 'var(--ink-muted)',
                }}
              >
                {label}
              </button>
            ))}
          </div>
          <pre className="overflow-x-auto rounded-control border border-hairline bg-well p-4 font-mono text-[11px] leading-relaxed text-ink-primary">
            <code>{snippets[activeTab]}</code>
          </pre>
        </div>

        <div className="grid gap-4 border-t border-hairline pt-4 md:grid-cols-12 md:items-center">
          <div className="md:col-span-7">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img
              src="/images/diagrams/widget-embed-schematic.svg"
              alt="Diagram showing host website loading widget.js inside a Shadow DOM and communicating with /embed via postMessage"
              className="w-full rounded-control border border-hairline bg-well p-2"
            />
          </div>
          <div className="space-y-2 text-xs text-ink-secondary md:col-span-5">
            <p>
              Embeds keep <strong className="text-ink-primary">zero global COOP/COEP headers</strong>{' '}
              so they work inside Webflow, Framer, Notion embeds, and marketing sites.
            </p>
            <a
              href={`/embed/${encodeURIComponent(safeHandle)}?theme=${theme}&scene=${scene}`}
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1.5 font-medium text-signal hover:underline"
            >
              <span>Preview /embed/{safeHandle}</span>
              <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
            </a>
          </div>
        </div>
      </CardContent>
    </Card>
  );
}
