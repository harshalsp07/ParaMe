# ParaMe Core Fixes, Render Pipeline Recovery & "Ask the Real Me" Design

Date: 2026-12-31  
Branch: `feat/parame-2.0`  
Selected Option: **Approach A — Ship-Quality Core + High-Leverage Feature**

## Intent & Goals

1. **Make the render pipeline reliably work and feel useful**:
   - Upgrade the clean-room default/fallback starter bust (`default-avatar.glb`) so it has real skin/eyes/hair shading plus `Head`/`Neck`/`EyeL`/`EyeR` bones and smooth weights while preserving all 52 ARKit morph targets.
   - Fix `TwinStage` dead `models.readyplayer.me` fallbacks, silent load failures, permanent `'mesh'` localStorage pin, and 10s blank deferral when no `previewUrl` is present.
   - Add `Box3` auto-framing, `lookAt`, pointer orbit, and `webglcontextlost`/`webglcontextrestored` recovery to `MeshFaceRenderer`, and add practical preview controls (lighting/scene, framing, renderer override/reset, telemetry toggle) to `/dashboard/face`.
   - Stop advertising/charging stubbed cloud modes (`hravatar_relight`, `full_body_lhm`, `assets3d` Forge) and persist uploaded room backdrops into `room_backdrops`.
2. **Fix broken UI/UX, dual-theme Ceramic Lab fidelity, and WIG/a11y violations**:
   - Preserve the locked CALIPER design system (`frontend/app/DESIGN.md`, `design-tokens.test.ts`).
   - Fix all 20 invalid `live`/`error` Tailwind utilities (`state-live`/`state-error`), nonexistent `.caliper-btn-primary`, and malformed `ConsentAndBillingPanel` checkout payload.
   - Fix Ceramic Lab (`data-theme="ceramic"`) breakages (`BrandMark`, `html.dark` toggle sync, token floating shadows/scrims, native `<select>` colors).
   - Fix `Modal` dialog/focus/Escape/overscroll a11y, mobile safe-area inset on `TwinCallOverlay`, missing input `<label>`s, `transition-all` / width-animated progress bars / weak focus rings, card-in-card nesting, stale Playwright selector, and honest labeling for beta preview routes (`PostcardPlayer`, `DualTwinStage`).
3. **Close backend/RLS seams (`parame_app` `NOBYPASSRLS`)**:
   - Add public-read RLS migration `0020` for `twin_3d_assets` and `persona_live_pulse` (mirroring `0019`).
   - Add missing `set_tenant_local` calls across `assets3d`, `postcards`, `stages`, `pulse`, `chat`/`turn_ledger`, `dead_letter`, and `privacy` ops.
   - Expose `allow_duet_collab` in `personas.py` and expand GDPR R2 deletion across all user-owned media tables.
4. **Ship one complete end-to-end feature: Verified "Ask the Real Me" Escalation Loop**:
   - Wire `FlywheelOfferEvent` from `brain.py` → `chat.py` SSE (`flywheel_offer`) → `api.ts` → `useTwinChatStream` → inline `Ask the real {Name}` chip in `ChatPanel.tsx`.
   - Add rate-limited public `POST /api/flywheel/ask` (deduplicated within 24h, Turnstile-verified when configured) feeding `/dashboard/questions` so owner answers write straight back into Memory OS.

## Non-Goals / Anti-Goals

- Full visual redesign replacing `DESIGN.md` / CALIPER tokens (explicitly avoided to stay surgical and preserve `design-tokens.test.ts`).
- Full Modal GPU implementation of `hravatar_relight`, `full_body_lhm`, `generate_3d_asset`, or `generate_3d_room` (gated cleanly instead of burning credits).
- Rewriting `PostcardPlayer` or `DualTwinStage` into full multi-WebGL stages in this pass (honestly labeled as beta previews; fake state mutation on failed POST removed).
- Bundling `@sparkjsdev/spark` or missing Dyadic Brain ONNX weights (unavailable locally).

## Approaches Considered

- **Approach A (Chosen):** Targeted render recovery + starter rigged/textured bust + Face Studio preview controls + CALIPER/Ceramic/WIG fixes + RLS/credit-burn fixes + end-to-end "Ask the Real Me".
- **Approach B (Rejected for now):** Full visual redesign replacing `DESIGN.md` + full WebGL rebuild of `/p/` and `/stage/` (2–3× larger blast radius).
- **Approach C (Rejected):** Hotfix only (leaves starter bust flat/boneless, Face Studio weak, Ceramic Lab broken, no new feature).

## Assumed Defaults (Stated Explicitly)

- New feature: **#1 Verified "Ask the Real Me" Escalation Loop**.
- Design system: **Keep CALIPER** (`frontend/app/DESIGN.md`) including `.caliper-label` mono styling, fixing dual-theme, pill/shadow consistency, and all craft/WIG violations.
- Default avatar: **Upgrade `tools/generate_starter_avatar_glb.py`** procedurally (rigged `Head`/`Neck`/`EyeL`/`EyeR` bones + embedded studio texture) until a custom CC0/scanned rig is dropped in.

## Disjoint File Ownership

- `render-fixer`: `tools/generate_starter_avatar_glb.py`, `frontend/public/models/default-avatar.glb`, `frontend/lib/twin/{mesh-renderer,room-splat-loader,capabilities,wasm-loader}.ts`, `frontend/components/twin/TwinStage.tsx`, `frontend/components/PublicTwinClient.tsx`, `frontend/hooks/twin/useDyadicStageBridge.ts`, `frontend/app/dashboard/face/page.tsx`, `frontend/components/LocalGlbCreator.tsx`, `frontend/__tests__/renderers.test.ts`
- `backend-fixer`: `backend/**` (migration `0020`, `schema.sql`, routers/services listed above, tests)
- `ui-fixer`: `frontend/app/{globals.css,layout.tsx,page.tsx}`, `frontend/components/{BrandMark,ThemeToggle,SiteHeader}.tsx`, `frontend/components/auth/AccountMenu.tsx`, `frontend/components/ui/{modal,button,badge}.tsx`, `frontend/components/twin/{TwinStageHeader,Dock,Captions,TwinCallOverlay,MemoryCard,MemoryDrawer,DualTwinStage,PostcardPlayer}.tsx`, `frontend/components/dashboard/{ConsentAndBillingPanel,BudgetMeter,LaunchReadinessStrip}.tsx`, `frontend/components/landing/{LandingSongGallery,InteractiveStageControls}.tsx`, `frontend/app/dashboard/{page,privacy/page,devices/page,billing/page,songs/page,voice/page}.tsx`, `frontend/app/sign-in/[[...sign-in]]/page.tsx`, `frontend/app/sign-up/[[...sign-up]]/page.tsx`, `frontend/playwright/homepage.spec.ts`
- `feature-frontend`: `frontend/lib/api.ts`, `frontend/hooks/twin/useTwinChatStream.ts`, `frontend/components/twin/ChatPanel.tsx`, `frontend/app/dashboard/questions/page.tsx`, `frontend/__tests__/flywheel-ask.test.tsx`

## Verification Gates

- Backend: `pytest` (migrations, RLS, avatars, flywheel, chat, API tests).
- Frontend: `npm run typecheck`, `npm run lint`, `npm test` (including `design-tokens.test.ts`, `renderers.test.ts`, `flywheel-ask.test.tsx`).
- Starter GLB sanity check: valid glTF 2.0 header, 52/52 non-zero ARKit targets, `skins >= 1`, `textures >= 1`, head/neck/eye joints present.
