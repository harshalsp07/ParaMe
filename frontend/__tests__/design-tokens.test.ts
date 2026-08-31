/** @jest-environment node */
import fs from 'fs';
import path from 'path';

const FRONTEND_ROOT = path.resolve(__dirname, '..');

function readFrontendFile(relativePath: string): string {
  return fs.readFileSync(path.join(FRONTEND_ROOT, relativePath), 'utf8');
}

const GUARDED_FILES = [
  'tailwind.config.js',
  'app/globals.css',
  'app/layout.tsx',
  'public/widget.js',
  'app/icon.svg',
  'public/favicon.svg',
  'components/ui/reticle-frame.tsx',
];

const BANNED_TOKENS = [
  'd4af37',
  'f5d77f',
  'amber-',
  'gold',
  'blue-',
  'indigo-',
  'violet-',
  'purple-',
  'cyan-',
  'fuchsia-',
  'slate-',
  '@import url',
];

const OBSIDIAN_TOKENS: Record<string, string> = {
  '--bg-void': '#0B0B0A',
  '--bg-chassis': '#131311',
  '--bg-well': '#1B1B18',
  '--bg-raised': '#24231F',
  '--border-hairline': 'rgba(242,239,230,0.09)',
  '--border-strong': 'rgba(242,239,230,0.18)',
  '--ink-primary': '#F2EFE6',
  '--ink-secondary': '#A3A096',
  '--ink-muted': '#8A877D',
  '--accent-signal': '#FF4A1C',
  '--accent-signal-hover': '#FF633B',
  '--accent-signal-wash': 'rgba(255,74,28,0.12)',
  '--accent-signal-ink': '#0B0B0A',
  '--state-live': '#78C864',
  '--state-warn': '#F0B429',
  '--state-error': '#FF5C5C',
  '--accent-oxide': '#C8A27A',
};

const CERAMIC_TOKENS: Record<string, string> = {
  '--bg-void': '#EFEDE6',
  '--bg-chassis': '#E6E3DA',
  '--bg-well': '#DCD8CD',
  '--bg-raised': '#F6F4EE',
  '--border-hairline': 'rgba(22,22,20,0.11)',
  '--border-strong': 'rgba(22,22,20,0.22)',
  '--ink-primary': '#161614',
  '--ink-secondary': '#4A4842',
  '--ink-muted': '#5F5C55',
  '--accent-signal': '#B82B0B',
  '--accent-signal-hover': '#9F2409',
  '--accent-signal-wash': 'rgba(184,43,11,0.10)',
  '--accent-signal-ink': '#F6F4EE',
  '--state-live': '#2E6F22',
  '--state-warn': '#8C5E00',
  '--state-error': '#B42318',
  '--accent-oxide': '#7A5634',
};

function extractBlock(css: string, selector: string): string {
  const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const match = css.match(new RegExp(`${escaped}\\s*\\{([\\s\\S]*?)\\}`));
  return match ? match[1] : '';
}

function normalizeCssValue(value: string): string {
  return value.replace(/\s+/g, '').toLowerCase();
}

describe('CALIPER design system tokens and anti-blue/violet guard', () => {
  it.each(GUARDED_FILES)('contains zero banned tokens in %s', (relativePath) => {
    const content = readFrontendFile(relativePath).toLowerCase();
    for (const token of BANNED_TOKENS) {
      expect(content).not.toContain(token.toLowerCase());
    }
  });

  it('defines exact Obsidian Matte :root tokens including --accent-signal: #FF4A1C', () => {
    const css = readFrontendFile('app/globals.css');
    const rootBlock = extractBlock(css, ':root');
    expect(rootBlock).not.toBe('');

    for (const [token, expected] of Object.entries(OBSIDIAN_TOKENS)) {
      const match = rootBlock.match(new RegExp(`${token}\\s*:\\s*([^;]+);`, 'i'));
      expect(match).not.toBeNull();
      expect(normalizeCssValue(match![1])).toBe(normalizeCssValue(expected));
    }
  });

  it('defines exact Ceramic Lab [data-theme="ceramic"] tokens including --bg-void: #EFEDE6', () => {
    const css = readFrontendFile('app/globals.css');
    const ceramicBlock = extractBlock(css, '[data-theme="ceramic"]');
    expect(ceramicBlock).not.toBe('');

    for (const [token, expected] of Object.entries(CERAMIC_TOKENS)) {
      const match = ceramicBlock.match(new RegExp(`${token}\\s*:\\s*([^;]+);`, 'i'));
      expect(match).not.toBeNull();
      expect(normalizeCssValue(match![1])).toBe(normalizeCssValue(expected));
    }
  });

  it('removes legacy Kinpaku utility classes and defines CALIPER primitives in globals.css', () => {
    const css = readFrontendFile('app/globals.css');
    expect(css).not.toContain('.ks-gold-text');
    expect(css).not.toContain('.plinth-card');
    expect(css).not.toContain('.grain-overlay');

    expect(css).toContain('.caliper-panel');
    expect(css).toContain('.caliper-dot-grid');
    expect(css).toContain('.caliper-btn-signal');
    expect(css).toContain('.caliper-btn-ghost');
    expect(css).toContain('.caliper-label');
    expect(css).toContain('prefers-reduced-motion');
    expect(css).toContain(':focus-visible');
    expect(css).toMatch(/2px\s+solid\s+var\(--accent-signal\)/);
  });

  it('configures CALIPER palette, font variables, and detent timing in tailwind.config.js', () => {
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    const config = require(path.join(FRONTEND_ROOT, 'tailwind.config.js'));
    const extend = config.theme?.extend;

    expect(extend.colors.void).toBe('var(--bg-void)');
    expect(extend.colors.chassis).toBe('var(--bg-chassis)');
    expect(extend.colors.well).toBe('var(--bg-well)');
    expect(extend.colors.raised).toBe('var(--bg-raised)');
    expect(extend.colors.ink.primary).toBe('var(--ink-primary)');
    expect(extend.colors.ink.secondary).toBe('var(--ink-secondary)');
    expect(extend.colors.ink.muted).toBe('var(--ink-muted)');
    expect(extend.colors.signal.DEFAULT).toBe('var(--accent-signal)');
    expect(extend.colors.signal.hover).toBe('var(--accent-signal-hover)');
    expect(extend.colors.signal.wash).toBe('var(--accent-signal-wash)');
    expect(extend.colors.signal.ink).toBe('var(--accent-signal-ink)');
    expect(extend.colors.oxide).toBe('var(--accent-oxide)');
    expect(extend.colors.state.live).toBe('var(--state-live)');
    expect(extend.colors.state.warn).toBe('var(--state-warn)');
    expect(extend.colors.state.error).toBe('var(--state-error)');
    expect(extend.transitionTimingFunction.detent).toBe('cubic-bezier(0.2, 0, 0, 1)');
    expect(extend.fontFamily.sans[0]).toContain('--font-sans');
    expect(extend.fontFamily.mono[0]).toContain('--font-mono');
  });

  it('replaces layout.jsx with layout.tsx loading Archivo and IBM_Plex_Mono via next/font/google', () => {
    expect(fs.existsSync(path.join(FRONTEND_ROOT, 'app/layout.jsx'))).toBe(false);
    const layout = readFrontendFile('app/layout.tsx');
    expect(layout).toContain("from 'next/font/google'");
    expect(layout).toContain('Archivo');
    expect(layout).toContain('IBM_Plex_Mono');
    expect(layout).toContain("variable: '--font-sans'");
    expect(layout).toContain("variable: '--font-mono'");
    expect(layout).toContain('content="#FF4A1C"');
    expect(layout).toContain('content="#131311"');
    expect(layout).not.toContain('ClerkProvider');
    expect(layout).not.toContain('grain-overlay');
  });

  it('updates widget.js launcher to matte #131311 with #FF4A1C live dot and no legacy hexes', () => {
    const widget = readFrontendFile('public/widget.js');
    expect(widget.toUpperCase()).toContain('#131311');
    expect(widget.toUpperCase()).toContain('#FF4A1C');
    expect(widget.toLowerCase()).not.toContain('#aa820a');
    expect(widget.toLowerCase()).not.toContain('#070604');
  });

  it('updates icon.svg and favicon.svg to CALIPER obsidian/bone/vermilion reticle marks', () => {
    const icon = readFrontendFile('app/icon.svg');
    const favicon = readFrontendFile('public/favicon.svg');
    expect(icon).toBe(favicon);
    expect(icon.toUpperCase()).toContain('#0B0B0A');
    expect(icon.toUpperCase()).toContain('#FF4A1C');
    expect(icon.toUpperCase()).toContain('#F2EFE6');
    expect(icon.toLowerCase()).not.toContain('#fef08a');
    expect(icon.toLowerCase()).not.toContain('#854d0e');
    expect(icon.toLowerCase()).not.toContain('#070604');
  });

  it('exports ReticleFrame component using CALIPER border and signal tokens', () => {
    const reticle = readFrontendFile('components/ui/reticle-frame.tsx');
    expect(reticle).toContain('export function ReticleFrame');
    expect(reticle).toContain('--border-strong');
    expect(reticle).toContain('--accent-signal');
    expect(reticle).toContain('10px');
  });

  it('documents the CALIPER system in frontend/app/DESIGN.md', () => {
    const doc = readFrontendFile('app/DESIGN.md');
    expect(doc).toContain('Obsidian Matte');
    expect(doc).toContain('Ceramic Lab');
    expect(doc).toContain('[data-theme="ceramic"]');
    expect(doc).toContain('#FF4A1C');
    expect(doc).toContain('#EFEDE6');
    expect(doc).toContain('Archivo');
    expect(doc).toContain('IBM Plex Mono');
    expect(doc).toContain('9999px');
  });
});
