# ParaMe v2.1+ Pre-GA Release & Cutover Checklist

Use this runbook before switching production traffic, live billing, or Android store distribution.

## 1. Database & RLS Verification (Expand-Only)
- [ ] Apply pending migrations (`0001`–`0013+`) as `neondb_owner`: `cd backend && python -m db.migrate`
- [ ] Confirm `backend/db/schema.sql` banner matches latest migration (`pytest backend/tests/test_migrations.py`)
- [ ] Verify `parame_app` has `NOBYPASSRLS` and tenant policies block cross-tenant reads
- [ ] Confirm `claim_due_dead_letters(INT)` is executable by `parame_app` and revoked from `PUBLIC`

## 2. Oracle Cloud Mumbai 2 × 1 GB VM Split
- [ ] Run `bash scripts/setup_zram_mumbai.sh` on both VM-1 and VM-2 (`1 GB` LZ4 zram, `swappiness=100`)
- [ ] Deploy VM-1 (`caddy 64m` + `backend 450m`): `VM1_PRIVATE_BIND_IP=<VM1_PRIVATE_IP> docker compose -f infra/docker-compose.vm1-api.yml up -d --build`
- [ ] Restrict port `8000` in OCI Security List strictly to VM-2's private VCN IP
- [ ] Deploy VM-2 (`agent 600m`): `VM1_PRIVATE_IP=<VM1_PRIVATE_IP> docker compose -f infra/docker-compose.vm2-agent.yml up -d --build`
- [ ] Verify `docker stats` under `k6` load shows `>= 350 MB` free headroom on both VMs

## 3. Live Voice & Safety Benchmarks
- [ ] Export `MODAL_*_URL` and `INTERNAL_API_SECRET`, run `python tools/bench_modal_voice.py --warm-runs 5 --write`
- [ ] Confirm `docs/benchmarks/voice.md` reflects measured Cold/Warm p50/p95 TTFB and decision gate
- [ ] Run live multilingual adversarial red-team: `pytest backend/tests/test_live_adversarial_multilingual.py -m live_eval -v`
- [ ] Verify `eval_twin.py` >= 94% persona grounding

## 4. Authenticated Dashboard A11y & Edge Budgets
- [ ] Run `E2E_AUTH_STORAGE_STATE=.auth/owner.json npx playwright test playwright/dashboard-auth-a11y.spec.ts` (0 critical/serious axe violations)
- [ ] Confirm `/u/harshal` Lighthouse Performance `>= 0.99` and zero `ort-wasm*.wasm` / `*.onnx` files inside `frontend/.open-next/assets/`
- [ ] Confirm `twin-core` `twin_core_bg.wasm.gz <= 122,880 B` (`<= 120 KiB`)

## 5. Dodo Payments `live_mode` Cutover (Pre-GA)
- [ ] Switch `DODO_ENVIRONMENT=live_mode`, rotate `DODO_API_KEY` and `DODO_WEBHOOK_SECRET`
- [ ] Configure live webhook URL `https://api.harshalsp.com/webhooks/dodo` and send test event
- [ ] Execute 1 real low-amount checkout + refund test, verify `credit_ledger` idempotency

## 6. Android Release Signing & ML Hygiene
- [ ] Configure release keystore via CI secrets (`ANDROID_KEYSTORE_*`), never commit `.jks`
- [ ] Verify `libparame_brush.so` packaging target & SHA-256/Ed25519 manifest before Phase 1 on-demand rollout
- [ ] Confirm Hugging Face `datasets/harshalsap/parame` & `harshalsap/parame` visibility matches intended policy (`private=True` if raw shards should stay private)

## 7. Instant Rollback Procedure
- [ ] Frontend (CF Workers): `wrangler rollback` (`< 10s`) to prior verified deployment
- [ ] Feature flags: flip `NEXT_PUBLIC_DYADIC_BRAIN=false`, `DLQ_WORKER_ENABLED=false` without DB rollback
- [ ] Backend / Agent: re-deploy prior immutable Docker image tag on VM-1 / VM-2 (`< 30s`)
