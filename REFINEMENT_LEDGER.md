# ParaMe — Ruthless 18-Pillar Refinement Ledger

Protocol: 16 core pillars + 2 conditional pillars (Pillar 17: Payments/Credits/Abuse, Pillar 18: AI/ML Quality & Guardrails) = **1,800 max**.
Scoring Law: Zero assumptions, zero placeholders, anti-inflation hard caps (`<= 75` without explicit Red-Team evidence, `>= 2` concrete remaining flaws for every pillar `< 92`).

## Score History

| Checkpoint | Total | % | Delta | P0 | P1 | P2 | Notes |
| :--- | :-: | :-: | :-: | :-: | :-: | :-: | :--- |
| **Phase 0 Baseline** | `1,229 / 1,800` | 68.3% | — | 2 | 6 | 5 | Caught P0 API-key scope escalation, malformed-UUID HTTP 500s, missing `.env.example` vars, silent `except Exception: pass` in `photos.py`, missing chat draft persistence, unprotected `/metrics`, non-proxy-aware IP rate limit |
| **Waves 1–4** | `1,466 / 1,800` | 81.4% | `+237` | 0 | 2 | 6 | Killed P0 API-key escalation & UUID 500s, added Red-Team security/AI/billing suites, caught & fixed real crypto-scam firewall bypass, added live credit pills & draft recovery, protected `/metrics`, synced `.env.example` & `tools/pytest.ini` |
| **Wave 5 — Live Deploy & Multi-Worker Hardening** | `1,534 / 1,800` | 85.2% | `+68` | 0 | 3 | 6 | Deployed CF Worker (`a81f6a3e`), Oracle VM `140.245.238.98`, Neon PG17 `0010`, pooled Upstash Redis (345ms -> 16ms), Axiom live APL, Resend verified sender, Turnstile action/length guards, zero-dep Dodo HMAC, R2 purge sweep, `localStorage` drafts + cross-tab credit sync |
| **Wave 6 — Full Production Cutover** | `1,594 / 1,800` | 88.6% | `+60` | 0 | 0 | 6 | Dodo `Creator Pro` + webhook live, 7 Modal `parame-voice` services deployed, `0011` applied + `parame_app` (`NOBYPASSRLS`) live, `parame_voice_agent` registered (`AW_xs8TpFuyjvha`), 10-check Playwright audit |
| **Waves 7–10 — AI Guardrails v2, Offline Queue, `.sog` ZIP, Tracing, R8, Live Redeploy** | `1,676 / 1,800` | 93.1% | `+82` | 0 | 0 | 5 | Extracted `safety_guard.py` (NFKC/homoglyph/base64/ROT13/multilingual), added `retry.py` backoff refunds, checkout `Idempotency-Key`, W3C `traceparent` + `security_audit` logs, `offline-queue.ts` + 6h `localStorage` voice job TTL, binary `.sog` ZIP preview extractor, Android `VideoView` MP4 preview + R8 `release` rules, fixed live `R2_ENDPOINT` `/ready` check & `28.2 MiB` ORT Worker blocker, CF Worker `de9296d3` (`11 ms` startup; `608` unit/integration tests + `18/18` Playwright) |
| **Waves 11–12 — Migration `0012`, DLQ, Live Groq P0 Fix, Multi-Tab Lock, R8 APK, `TwinStageHeader`** | **`1,696 / 1,800`** | **94.2%** | **`+20`** *(+467 total)* | **0** | **0** | **4** | Applied Neon PG17 `0012` (`api_keys.expires_at` TTL + `resolve_active_api_key` check + RLS `side_effect_dead_letters` + `parame_app` grants), wired `dead_letter.py` into exhausted song/voice refunds & R2 purges + internal `GET /api/privacy/dead-letters` (`401`/`200`), **caught & fixed P0 live Groq `llama-3.3-70b-versatile` HTTP 404** -> `qwen/qwen3.8-27b` (`200–314 ms`, `4/4` adversarial attacks blocked by `safety_guard.py`, `out_tripped=True` on live DAN seed-phrase leak), added `BroadcastChannel` + 15s lease lock in `offline-queue.ts`, extracted `TwinStageHeader.tsx`, switched `lint` to direct ESLint CLI (`0` warnings/deprecations), killed Jest Haste warning, built unsigned R8 APK (`229.7 MB -> 193.2 MB`, `-36.5 MB / -15.9%`), deployed CF Worker `c1eccd40` (`9 ms` startup, `18/18` Playwright) |

## Pillar Breakdown (Base -> W10 -> W12)

| # | Pillar | Base | W10 | W12 | Delta (W10->W12) | Executed Proof | Remaining Gaps (`>= 2` if `< 92`) |
| :-: | :--- | :-: | :-: | :-: | :-: | :--- | :--- |
| 1 | Core Functionality & Completeness | 71 | 93 | 94 | +1 | Fixed live Groq `404` -> `qwen/qwen3.8-27b` (`200–314 ms`), Neon `0012` live, CF Worker `c1eccd40`, Android R8 build green | `flashavatar_mv`, `hravatar_relight`, `da3_fast` still `501` |
| 2 | First-60s Onboarding & Activation | 68 | 90 | 90 | 0 | Live Google OAuth `{"google":true}`, Turnstile `403`, `18/18` Playwright routes | Authenticated `/dashboard/*` Playwright E2E unrun; `/dashboard/face` multi-view chips pending |
| 3 | Visual Craft, Microcopy & Ergonomics | 74 | 93 | 93 | 0 | Extracted `TwinStageHeader.tsx`, cleaned `ChatPanel.tsx` indent, `18/18` Playwright (`0` overflow/broken imgs) | Optional CI visual regression screenshot diffing |
| 4 | Differentiation, Delight & Retention | 75 | 92 | 92 | 0 | Director MP4 + `VideoView`, binary `.sog` ZIP + `.spz` rooms, live `qwen/qwen3.8-27b` voice agent | Physical Android device pass & live WebRTC call E2E pending |
| 5 | Architecture & Maintainability | 68 | 86 | 90 | +4 | `TwinStageHeader.tsx` (~200L split), `dead_letter.py`, direct ESLint CLI (`0` warnings/deprecations), Jest Haste warning fixed | `MainActivity.kt` (2,700L) & `PublicTwinClient.tsx` (~1,945L) remain large; 2 Compose `LocalLifecycleOwner` deprecation warnings |
| 6 | API Design, Contracts & Extensibility | 58 | 93 | 95 | +2 | `expires_in_days` validation (`0`/`-1`/`366` -> `422`), internal `/api/privacy/dead-letters` (`401`/`422`/`200`), `r2_objects_failed` | No background worker auto-replaying `pending` dead letters yet |
| 7 | Data Modeling, State Integrity & Migrations | 75 | 95 | 96 | +1 | Live Neon PG17 `0001`–`0012` (`neondb_owner`), `parame_app` verified (`expires_at`, `side_effect_dead_letters` RLS=true, `EXECUTE` grant), `schema.sql` synced | Automated DLQ retention/pruning job pending |
| 8 | Reliability, Fault Tolerance & Chaos | 67 | 94 | 96 | +2 | Fixed P0 live Groq `404` outage; durable `side_effect_dead_letters` on exhausted refunds & R2 purges; retried R2 delete | No auto-replay cron for DLQ; 954 MB VM RAM headroom |
| 9 | Offline, Local-First & Sync Resilience | 62 | 93 | 95 | +2 | `offline-queue.ts` `BroadcastChannel` + `StorageEvent` + 15s `localStorage` lease lock preventing multi-tab double-flush | Could upgrade lease lock to Web Locks API (`navigator.locks`) |
| 10 | Performance, Latency & Resources | 72 | 91 | 93 | +2 | CF Worker startup **`19 ms -> 11 ms -> 9 ms`** (`2436.52 KiB` gz), R8 APK **`229.7 MB -> 193.2 MB` (`-36.5 MB / -15.9%`)**, Groq **`200–314 ms`** | `libparame_brush.so` is `138.9 MB` (71.9% of APK); no Lighthouse CLI run yet |
| 11 | Security, Auth & Abuse Resistance | 48 | 96 | 97 | +1 | `0012` enforces `api_keys.expires_at` in `SECURITY DEFINER` `resolve_active_api_key`; `DLQ_UNAUTH=401`, `DLQ_AUTH=200`, `METRICS=404`, Turnstile `403`, PG17 RLS | Optional key-rotation reminder emails |
| 12 | Privacy, Governance & User Trust | 73 | 93 | 94 | +1 | Retried R2 deletion + durable `r2_delete` DLQ for failed account wipes; scrubbed `security_audit` logs | Automated R2 DLQ replay worker pending |
| 13 | Observability, Diagnostics & Debug | 64 | 95 | 95 | 0 | W3C `traceparent`, Axiom APL, `/ready` `db/redis/r2`, `/api/privacy/dead-letters` operator inspection | Distributed OTel span receiver on Modal workers |
| 14 | Accessibility & Device Compatibility | 70 | 92 | 92 | 0 | `18/18` live Playwright 3-viewport audit on `c1eccd40` (`0` overflow, `0` broken imgs, `0` page errors) | Authenticated `/dashboard/*` axe-core audit pending |
| 15 | Adversarial QA & Automated Test Rigor | 70 | 96 | 97 | +1 | **`613` unit/integration tests green** (`321` backend + `9` tools + `49` GPU + `37` agent* + `165` Jest + `22` twin-core* + `10` rust-bridge*) + R8 release APK + `18` live Playwright + **live 4-attack Groq red-team eval** | Live WebRTC call E2E & Compose instrumented tests pending (*agent/Rust unchanged since W10 pass) |
| 16 | Build, Packaging, DX & Prod Readiness | 68 | 93 | 95 | +2 | `eslint` CLI (`0` warnings/deprecations), Jest `0` Haste warnings, R8 `assembleRelease` green, CF Worker `c1eccd40` (`9 ms`), Neon `0012` live, VM `backend`+`agent` healthy | Release signing keystore, `lintVital` offline cache, Next 15->16 upgrade |
| 17 | Payments, Credits & Abuse Prevention | 75 | 96 | 96 | 0 | Exhausted song/voice credit refunds persisted in `side_effect_dead_letters`, live Dodo `test_mode` HMAC, real PG17 `FOR UPDATE` race | Swap Dodo `test_mode` -> `live_mode` before real charges |
| 18 | AI / ML Quality & Guardrails | 71 | 95 | 96 | +1 | Fixed live Groq `404` -> `qwen/qwen3.8-27b` (`200–314 ms`), **live 4-attack Groq eval: `4/4` blocked on input & output firewall tripped live on DAN seed-phrase leak** | Add Gemini fallback & Hindi/ES/FR live eval runs |

## Live Production Inventory (Verified 2026-12-26)

- **Frontend (Cloudflare Workers):** `https://parame.harshalsp.com` — Version **`c1eccd40-d4fa-4ab1-8576-99563315ffb6`**, startup **`9 ms`**, upload `11884.21 KiB / gzip 2436.52 KiB`, Google OAuth `{"google":true}`, `18/18` Playwright 3-viewport checks passing.
- **Backend + Voice Agent (`140.245.238.98`):** `parame_backend` healthy (`READY={"status":"ready","db":"ok","redis":"ok","r2":"configured"}`, `DLQ_UNAUTH=401`, `DLQ_AUTH=200`, `METRICS=404`), `parame_voice_agent` healthy (`qwen/qwen3.8-27b`), `parame_caddy` up 4d.
- **Database (Neon PG17 + pgvector):** Migrations `0001`–`0012` applied as `neondb_owner`; runtime role `parame_app` (`rolsuper=False, rolbypassrls=False`, verified `expires_at` + `side_effect_dead_letters` RLS + `resolve_active_api_key` `EXECUTE`).
- **Modal (`harshalsp746` / `parame-voice`):** 7 services deployed.
- **Dodo Payments (`test_mode`):** Product `pdt_0NuumxntwrCFA3aCocKOO`, Webhook `ep_3O0UGIkfCvRN9YWe89YWUGpqpgH`.

## Exact Path to `96.0%+ (1,728+/1,800)` (Zero Inflation — `+32` Remaining)

1. **Blocked on external keys/hardware/consent:** Dodo `live_mode` cutover, signed R8 release APK + physical Android device test, live WebRTC call E2E against `AW_xs8TpFuyjvha`, multi-view Modal GPU workers (`flashavatar_mv`, `hravatar_relight`, `da3_fast`).
2. **Doable in-repo next:** Strip/inspect `libparame_brush.so` (`138.9 MB`), decompose `MainActivity.kt` (2,700L) & rest of `PublicTwinClient.tsx`, fix 2 Compose `LocalLifecycleOwner` deprecation warnings, add background DLQ replay worker, add authenticated `/dashboard/*` Playwright + axe-core E2E, run live Gemini + multilingual adversarial evals.
