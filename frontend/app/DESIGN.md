# CALIPER Design System

Canonical token and primitive specification for the ParaMe frontend.

## 1. Color Tokens

The default theme is **Obsidian Matte** (`:root`). The alternate high-key theme is **Ceramic Lab** (`[data-theme="ceramic"]`).

| Token | Obsidian Matte (`:root`) | Ceramic Lab (`[data-theme="ceramic"]`) | Tailwind Key |
|---|---|---|---|
| `--bg-void` | `#0B0B0A` | `#EFEDE6` | `void` |
| `--bg-chassis` | `#131311` | `#E6E3DA` | `chassis` |
| `--bg-well` | `#1B1B18` | `#DCD8CD` | `well` |
| `--bg-raised` | `#24231F` | `#F6F4EE` | `raised` |
| `--border-hairline` | `rgba(242,239,230,0.09)` | `rgba(22,22,20,0.11)` | `border-hairline` |
| `--border-strong` | `rgba(242,239,230,0.18)` | `rgba(22,22,20,0.22)` | `border-strong` |
| `--ink-primary` | `#F2EFE6` | `#161614` | `ink-primary` |
| `--ink-secondary` | `#A3A096` | `#4A4842` | `ink-secondary` |
| `--ink-muted` | `#8A877D` | `#5F5C55` | `ink-muted` |
| `--accent-signal` | `#FF4A1C` | `#B82B0B` | `signal` |
| `--accent-signal-hover` | `#FF633B` | `#9F2409` | `signal-hover` |
| `--accent-signal-wash` | `rgba(255,74,28,0.12)` | `rgba(184,43,11,0.10)` | `signal-wash` |
| `--accent-signal-ink` | `#0B0B0A` | `#F6F4EE` | `signal-ink` |
| `--state-live` | `#78C864` | `#2E6F22` | `state-live` |
| `--state-warn` | `#F0B429` | `#8C5E00` | `state-warn` |
| `--state-error` | `#FF5C5C` | `#B42318` | `state-error` |
| `--accent-oxide` | `#C8A27A` | `#7A5634` | `oxide` |

## 2. Typography

Fonts are self-hosted at build time via `next/font/google` in `frontend/app/layout.tsx`. External `@import url(...)` stylesheets are banned.

| Role | Family | Weights | CSS Variable | Tailwind Class |
|---|---|---|---|---|
| Primary / Display | `Archivo` | `400`, `500`, `600`, `700` | `--font-sans` | `font-sans`, `font-display` |
| Telemetry / Labels | `IBM Plex Mono` | `400`, `500`, `600` | `--font-mono` | `font-mono` |

## 3. Radii

| Surface | Radius | Token / Tailwind |
|---|---|---|
| Badges & numeric readouts | `6px` | `--radius-badge` / `rounded-badge` |
| Controls & inputs | `10px` | `--radius-control` / `rounded-control` |
| Cards & dock modules | `14px` | `--radius-card` / `rounded-card` |
| Circular physical buttons only | `9999px` | `--radius-full` / `rounded-full` |

## 4. Motion & Accessibility

- Mechanical detent easing: `cubic-bezier(0.2, 0, 0, 1)` (`ease-detent` in Tailwind).
- Focus indicator: `:focus-visible` uses a crisp `2px solid var(--accent-signal)` ring with `2px` offset.
- Reduced motion: `@media (prefers-reduced-motion: reduce)` collapses transition and animation durations to `0.01ms` and resets smooth scrolling.

## 5. Surface Grammar & Primitives

Defined in `frontend/app/globals.css` and `frontend/components/ui/reticle-frame.tsx`:

- `.caliper-panel` — Matte chassis container (`--bg-chassis`), hairline border, `14px` radius; shifts to `--border-strong` on hover with zero glow fog.
- `.caliper-dot-grid` — Architectural dot matrix (`20px × 20px`) using `--border-hairline`.
- `.caliper-btn-signal` — Primary vermilion action button (`--accent-signal` fill, `--accent-signal-ink` text, `10px` radius).
- `.caliper-btn-ghost` — Secondary outlined control (`--border-strong`, `10px` radius, lifts to `--bg-raised` on hover).
- `.caliper-label` — `11px` uppercase tracked `IBM Plex Mono` metadata/section label (`0.08em` tracking, `--ink-muted`).
- `<ReticleFrame active={boolean} className? />` — Wraps a viewport or focal module with four `10px` L-bracket corner ticks (`--border-strong`, tinting `--accent-signal` when `active`).

## 6. Light Lab (`ceramic`) Toggle

Obsidian Matte is active by default on `:root`. Switch to Ceramic Lab by setting `data-theme="ceramic"` on the root element:

```ts
// Enable Ceramic Lab (Light Lab)
document.documentElement.setAttribute('data-theme', 'ceramic');

// Return to Obsidian Matte (default)
document.documentElement.removeAttribute('data-theme');
```

All surface, border, ink, accent, and state utilities read CSS custom properties so components re-theme without class branching.

## 7. Anti-AI-Slop Banned List

The automated guard test (`frontend/__tests__/design-tokens.test.ts`) fails if any guarded design-system file contains the following substrings (case-insensitive):

- Legacy metallic/gold tokens: `d4af37`, `f5d77f`, `amber-`, `gold`
- Generic blue/violet SaaS palettes: `blue-`, `indigo-`, `violet-`, `purple-`, `cyan-`, `fuchsia-`, `slate-`
- Runtime stylesheet font imports: `@import url`
- Legacy Kinpaku/plinth utilities: `.ks-gold-text`, `.plinth-card`, `.grain-overlay`
