'use client';

import React, { useCallback, useEffect, useState } from 'react';
import { useAuth, useUser } from '@/lib/auth-client';
import { Sidebar } from '@/components/dashboard/Sidebar';
import { useStudioMode } from '@/components/dashboard/StudioModeToggle';
import { api } from '@/lib/api';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card';
import { Check, Coins, CreditCard, Loader2, ShieldCheck, Zap } from 'lucide-react';

type PlanItem = {
  id: 'free' | 'creator_pro' | 'studio';
  name: string;
  tagline: string;
  monthly_usd_cents: number;
  annual_usd_cents: number;
  monthly_inr_paise: number;
  annual_inr_paise: number;
  monthly_credits: number;
  max_looks: number;
  max_custom_rooms: number;
  max_api_keys: number;
  max_memory_items: number;
  features: string[];
};

type PackItem = {
  id: string;
  name: string;
  credits: number;
  usd_cents: number;
  inr_paise: number;
  badge: string | null;
};

type ProviderItem = {
  id: string;
  label: string;
  currency: string;
  configured: boolean;
};

export default function BillingPage() {
  const { user } = useUser();
  const { getToken } = useAuth();
  const [studioMode] = useStudioMode();

  const [handle, setHandle] = useState<string | null>(null);
  const [currency, setCurrency] = useState<'INR' | 'USD'>('INR');
  const [cycle, setCycle] = useState<'monthly' | 'annual'>('monthly');
  const [provider, setProvider] = useState<'razorpay' | 'stripe' | 'sandbox'>('razorpay');

  const [plans, setPlans] = useState<PlanItem[]>([]);
  const [packs, setPacks] = useState<PackItem[]>([]);
  const [providers, setProviders] = useState<ProviderItem[]>([]);
  const [creditCosts, setCreditCosts] = useState<Record<string, number>>({});

  const [planTier, setPlanTier] = useState<'free' | 'creator_pro' | 'studio'>('free');
  const [creditBalance, setCreditBalance] = useState<number>(0);
  const [invoices, setInvoices] = useState<Array<{
    provider: string;
    event_id: string;
    event_type: string;
    amount_cents: number;
    currency: string;
    status: string;
    received_at: string | null;
  }>>([]);
  const [ledger, setLedger] = useState<Array<{
    id: string;
    entry_type: string;
    delta_credits: number;
    balance_after: number;
    description: string;
    created_at: string | null;
  }>>([]);
  const [downgradePreview, setDowngradePreview] = useState<{
    preserved_data: string[];
    changes: string[];
  } | null>(null);

  const [loading, setLoading] = useState(true);
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null);

  const loadAll = useCallback(async () => {
    setLoading(true);
    const catalogRes = await api.billing.plans();
    if (catalogRes.data) {
      setPlans(catalogRes.data.plans);
      setPacks(catalogRes.data.credit_packs);
      setProviders(catalogRes.data.providers);
      setCreditCosts(catalogRes.data.credit_costs);
    }

    const token = await getToken();
    if (token) {
      const [budgetRes, sumRes] = await Promise.all([
        api.getBudgetMetrics(token),
        api.billing.summary(token, 20),
      ]);
      if (budgetRes.data?.persona_handle) {
        setHandle(budgetRes.data.persona_handle);
      }
      if (sumRes.data) {
        setPlanTier(sumRes.data.plan_tier);
        setCreditBalance(sumRes.data.credit_balance);
        setInvoices(sumRes.data.invoices);
        setLedger(sumRes.data.ledger);
        try {
          window.localStorage.setItem('parame:credits-updated', String(Date.now()));
        } catch {
          // Ignore storage errors.
        }
      }
    }
    setLoading(false);
  }, [getToken]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  useEffect(() => {
    setProvider(currency === 'INR' ? 'razorpay' : 'stripe');
  }, [currency]);

  const formatMoney = (usdCents: number, inrPaise: number) => {
    if (currency === 'INR') {
      const rupees = Math.round(inrPaise / 100);
      return rupees === 0 ? '₹0' : `₹${rupees.toLocaleString('en-IN')}`;
    }
    const dollars = usdCents / 100;
    return dollars === 0 ? '$0' : `$${Number.isInteger(dollars) ? dollars : dollars.toFixed(2)}`;
  };

  const handleCheckout = async (opts: {
    kind: 'subscription' | 'credit_pack';
    plan_id?: 'creator_pro' | 'studio';
    pack_id?: string;
    key: string;
  }) => {
    const token = await getToken();
    if (!token) return;
    setBusyKey(opts.key);
    setNotice(null);
    const res = await api.billing.startCheckout(token, {
      provider,
      kind: opts.kind,
      plan_id: opts.plan_id,
      pack_id: opts.pack_id,
      billing_cycle: cycle,
      return_url: window.location.href,
    });
    setBusyKey(null);
    if (res.error) {
      setNotice({ ok: false, text: res.error });
      return;
    }
    if (res.data?.checkout_url) {
      window.location.assign(res.data.checkout_url);
      return;
    }
    setNotice({
      ok: true,
      text: `Sandbox checkout created (${res.data?.session_id ?? 'ok'}). Configure Razorpay or Stripe keys for live charges.`,
    });
  };

  const handleLoadDowngrade = async () => {
    const token = await getToken();
    if (!token) return;
    const res = await api.billing.downgradePreview(token);
    if (res.data) setDowngradePreview(res.data);
  };

  const handleCancel = async () => {
    const token = await getToken();
    if (!token) return;
    setBusyKey('cancel');
    const res = await api.billing.cancel(token, false);
    setBusyKey(null);
    if (res.error) {
      setNotice({ ok: false, text: res.error });
      return;
    }
    setNotice({
      ok: true,
      text: 'Cancellation scheduled at period end. Zero scans, looks, or memories will be deleted.',
    });
    setDowngradePreview(null);
    void loadAll();
  };

  return (
    <div className="flex min-h-screen flex-col bg-void text-ink-primary lg:flex-row">
      <Sidebar active="billing" handle={handle} email={user?.email ?? null} />
      <main className="mx-auto w-full max-w-6xl flex-1 space-y-6 p-4 md:p-8">
        <div className="flex flex-wrap items-end justify-between gap-4 border-b border-hairline pb-5">
          <div>
            <p className="caliper-label mb-1">Billing &amp; Compute</p>
            <h1 className="text-2xl font-semibold tracking-tight">Plans, Credits &amp; Invoices</h1>
            <p className="mt-1 text-sm text-ink-secondary">
              The Android APK is free forever offline. Cloud plans unlock relightable L4 avatars, HD voice cloning, and expanded memory.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <div className="flex rounded-[8px] border border-hairline bg-chassis p-0.5 font-mono text-[11px]">
              <button
                type="button"
                aria-pressed={currency === 'INR'}
                onClick={() => setCurrency('INR')}
                className={`rounded-[6px] px-2.5 py-1 ${currency === 'INR' ? 'bg-raised text-ink-primary font-semibold' : 'text-ink-muted'}`}
              >
                INR (UPI)
              </button>
              <button
                type="button"
                aria-pressed={currency === 'USD'}
                onClick={() => setCurrency('USD')}
                className={`rounded-[6px] px-2.5 py-1 ${currency === 'USD' ? 'bg-raised text-ink-primary font-semibold' : 'text-ink-muted'}`}
              >
                USD
              </button>
            </div>
            <div className="flex rounded-[8px] border border-hairline bg-chassis p-0.5 font-mono text-[11px]">
              <button
                type="button"
                aria-pressed={cycle === 'monthly'}
                onClick={() => setCycle('monthly')}
                className={`rounded-[6px] px-2.5 py-1 ${cycle === 'monthly' ? 'bg-raised text-ink-primary font-semibold' : 'text-ink-muted'}`}
              >
                Monthly
              </button>
              <button
                type="button"
                aria-pressed={cycle === 'annual'}
                onClick={() => setCycle('annual')}
                className={`rounded-[6px] px-2.5 py-1 ${cycle === 'annual' ? 'bg-signal text-signal-ink font-semibold' : 'text-ink-muted'}`}
              >
                Annual -20%
              </button>
            </div>
          </div>
        </div>

        {notice && (
          <div
            className={`rounded-[10px] border px-4 py-3 text-sm ${
              notice.ok
                ? 'border-state-live/40 bg-well text-ink-primary'
                : 'border-state-error/40 bg-well text-state-error'
            }`}
          >
            {notice.text}
          </div>
        )}

        <div className="grid gap-4 md:grid-cols-3">
          <Card>
            <CardHeader className="pb-2">
              <CardDescription className="flex items-center gap-1.5">
                <CreditCard className="h-3.5 w-3.5 text-signal" />
                Active Plan
              </CardDescription>
              <CardTitle className="text-xl capitalize">{planTier.replace('_', ' ')}</CardTitle>
            </CardHeader>
            <CardContent className="space-y-2 text-xs text-ink-secondary">
              <p>Downgrading never deletes your scans, looks, voices, or memories.</p>
              {planTier !== 'free' && (
                <button
                  type="button"
                  onClick={() => void handleLoadDowngrade()}
                  className="font-mono text-[10px] uppercase tracking-[0.06em] text-signal hover:underline"
                >
                  Manage / Downgrade
                </button>
              )}
            </CardContent>
          </Card>

          <Card>
            <CardHeader className="pb-2">
              <CardDescription className="flex items-center gap-1.5">
                <Coins className="h-3.5 w-3.5 text-oxide" />
                GPU Credit Balance
              </CardDescription>
              <CardTitle className="font-mono text-2xl tabular-nums">{creditBalance.toLocaleString()}</CardTitle>
            </CardHeader>
            <CardContent className="text-xs text-ink-secondary">
              Auto-refunded automatically if any Modal GPU job fails.
            </CardContent>
          </Card>

          <Card>
            <CardHeader className="pb-2">
              <CardDescription className="flex items-center gap-1.5">
                <ShieldCheck className="h-3.5 w-3.5 text-state-live" />
                Checkout Provider
              </CardDescription>
              <CardTitle className="text-base uppercase">{provider}</CardTitle>
            </CardHeader>
            <CardContent className="flex flex-wrap gap-1.5">
              {(['razorpay', 'stripe', 'sandbox'] as const).map((pid) => {
                const meta = providers.find((p) => p.id === pid);
                return (
                  <button
                    key={pid}
                    type="button"
                    aria-pressed={provider === pid}
                    onClick={() => setProvider(pid)}
                    className={`rounded-[6px] border px-2 py-1 font-mono text-[10px] uppercase ${
                      provider === pid
                        ? 'border-signal bg-signal text-signal-ink font-semibold'
                        : 'border-hairline bg-well text-ink-secondary'
                    }`}
                  >
                    {pid}{' '}
                    <span aria-hidden="true">{meta?.configured ? '●' : '○'}</span>
                    <span className="sr-only">{meta?.configured ? 'configured' : 'not configured'}</span>
                  </button>
                );
              })}
            </CardContent>
          </Card>
        </div>

        {loading ? (
          <div className="flex items-center gap-2 py-12 text-sm text-ink-secondary">
            <Loader2 className="h-4 w-4 animate-spin" /> Loading plans &amp; ledger…
          </div>
        ) : (
          <>
            <section className="grid gap-4 md:grid-cols-3">
              {plans.map((p) => {
                const active = planTier === p.id;
                const price =
                  cycle === 'annual'
                    ? formatMoney(p.annual_usd_cents, p.annual_inr_paise)
                    : formatMoney(p.monthly_usd_cents, p.monthly_inr_paise);
                return (
                  <Card
                    key={p.id}
                    className={active ? 'border-signal' : p.id === 'creator_pro' ? 'border-strong' : ''}
                  >
                    <CardHeader>
                      <div className="flex items-center justify-between gap-2">
                        <CardTitle>{p.name}</CardTitle>
                        {active && <Badge variant="success">Current</Badge>}
                        {!active && p.id === 'creator_pro' && <Badge>Recommended</Badge>}
                      </div>
                      <CardDescription>{p.tagline}</CardDescription>
                      <div className="pt-2 font-mono text-2xl font-semibold tabular-nums">
                        {price}
                        <span className="ml-1 text-xs font-normal text-ink-muted">
                          /{cycle === 'annual' ? 'yr' : 'mo'}
                        </span>
                      </div>
                    </CardHeader>
                    <CardContent className="space-y-4">
                      <ul className="space-y-2 text-xs text-ink-secondary">
                        {p.features.map((f) => (
                          <li key={f} className="flex items-start gap-2">
                            <Check className="mt-0.5 h-3.5 w-3.5 shrink-0 text-state-live" />
                            <span>{f}</span>
                          </li>
                        ))}
                      </ul>
                      {p.id !== 'free' ? (
                        <Button
                          className="w-full"
                          disabled={active || busyKey === p.id}
                          onClick={() =>
                            void handleCheckout({ kind: 'subscription', plan_id: p.id as 'creator_pro' | 'studio', key: p.id })
                          }
                        >
                          {busyKey === p.id ? <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" /> : null}
                          {active ? 'Active Plan' : `Upgrade to ${p.name}`}
                        </Button>
                      ) : (
                        <Button variant="ghost" className="w-full" onClick={() => void handleLoadDowngrade()}>
                          Preview Free Guarantee
                        </Button>
                      )}
                    </CardContent>
                  </Card>
                );
              })}
            </section>

            {downgradePreview && (
              <Card className="border-state-live/40">
                <CardHeader className="pb-2">
                  <CardTitle className="text-base">Graceful Downgrade Guarantee</CardTitle>
                </CardHeader>
                <CardContent className="grid gap-4 text-xs md:grid-cols-2">
                  <div>
                    <p className="mb-1.5 font-mono text-[10px] uppercase text-state-live">Always Preserved</p>
                    <ul className="list-disc space-y-1 pl-4 text-ink-secondary">
                      {downgradePreview.preserved_data.map((line) => (
                        <li key={line}>{line}</li>
                      ))}
                    </ul>
                  </div>
                  <div className="space-y-2">
                    <p className="font-mono text-[10px] uppercase text-ink-muted">What Changes</p>
                    <ul className="list-disc space-y-1 pl-4 text-ink-secondary">
                      {downgradePreview.changes.map((line) => (
                        <li key={line}>{line}</li>
                      ))}
                    </ul>
                    {planTier !== 'free' && (
                      <Button variant="ghost" size="sm" disabled={busyKey === 'cancel'} onClick={() => void handleCancel()}>
                        Schedule Downgrade at Period End
                      </Button>
                    )}
                  </div>
                </CardContent>
              </Card>
            )}

            <section className="space-y-3">
              <div>
                <h2 className="text-lg font-semibold">Pay-As-You-Go GPU Credit Packs</h2>
                <p className="text-xs text-ink-secondary">
                  Need extra Modal L4 avatar builds or HD voice training without switching subscriptions? Credits never expire.
                </p>
              </div>
              <div className="grid gap-4 md:grid-cols-3">
                {packs.map((pk) => (
                  <Card key={pk.id}>
                    <CardHeader className="pb-2">
                      <div className="flex items-center justify-between">
                        <CardTitle className="flex items-center gap-1.5 text-base">
                          <Zap className="h-4 w-4 text-signal" />
                          {pk.name}
                        </CardTitle>
                        {pk.badge && <Badge variant="secondary">{pk.badge}</Badge>}
                      </div>
                      <div className="font-mono text-xl font-semibold tabular-nums">
                        {formatMoney(pk.usd_cents, pk.inr_paise)}
                      </div>
                    </CardHeader>
                    <CardContent>
                      <Button
                        variant="ghost"
                        className="w-full"
                        disabled={busyKey === pk.id}
                        onClick={() => void handleCheckout({ kind: 'credit_pack', pack_id: pk.id, key: pk.id })}
                      >
                        {busyKey === pk.id ? <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" /> : null}
                        Buy {pk.credits.toLocaleString()} Credits
                      </Button>
                    </CardContent>
                  </Card>
                ))}
              </div>
            </section>

            {studioMode === 'pro' && (
              <section className="grid gap-4 lg:grid-cols-2">
                <Card>
                  <CardHeader>
                    <CardTitle className="text-base">Double-Entry Credit Ledger</CardTitle>
                    <CardDescription>Idempotent reserve → commit / auto-refund audit log.</CardDescription>
                  </CardHeader>
                  <CardContent>
                    {ledger.length === 0 ? (
                      <p className="text-xs text-ink-muted">No credit ledger entries yet.</p>
                    ) : (
                      <div className="space-y-2 font-mono text-[11px]">
                        {ledger.map((e) => (
                          <div key={e.id} className="flex items-center justify-between rounded-[6px] border border-hairline bg-well px-3 py-2">
                            <div className="min-w-0">
                              <span className="uppercase text-ink-primary">{e.entry_type}</span>
                              <div className="truncate text-[10px] text-ink-muted">{e.description}</div>
                            </div>
                            <div className="text-right tabular-nums">
                              <div className={e.delta_credits >= 0 ? 'text-state-live' : 'text-signal'}>
                                {e.delta_credits >= 0 ? `+${e.delta_credits}` : e.delta_credits}
                              </div>
                              <div className="text-[10px] text-ink-muted">bal {e.balance_after}</div>
                            </div>
                          </div>
                        ))}
                      </div>
                    )}
                  </CardContent>
                </Card>

                <Card>
                  <CardHeader>
                    <CardTitle className="text-base">GPU Credit Rates &amp; Invoices</CardTitle>
                    <CardDescription>Transparent per-operation costs and verified webhook receipts.</CardDescription>
                  </CardHeader>
                  <CardContent className="space-y-4 font-mono text-[11px]">
                    <div className="grid grid-cols-2 gap-2">
                      {Object.entries(creditCosts).map(([k, v]) => (
                        <div key={k} className="flex items-center justify-between rounded-[6px] border border-hairline bg-well px-2.5 py-1.5">
                          <span className="truncate text-ink-secondary">{k.replace(/_/g, ' ')}</span>
                          <span className="text-ink-primary">{v} cr</span>
                        </div>
                      ))}
                    </div>
                    {invoices.length === 0 ? (
                      <p className="text-xs text-ink-muted">No invoices recorded yet.</p>
                    ) : (
                      <div className="space-y-1.5">
                        {invoices.map((inv) => (
                          <div key={`${inv.provider}-${inv.event_id}`} className="flex items-center justify-between rounded-[6px] border border-hairline bg-well px-3 py-2">
                            <span className="truncate text-ink-secondary">{inv.provider} · {inv.event_type}</span>
                            <span className="text-ink-primary tabular-nums">{inv.currency} {(inv.amount_cents / 100).toFixed(2)}</span>
                          </div>
                        ))}
                      </div>
                    )}
                  </CardContent>
                </Card>
              </section>
            )}
          </>
        )}
      </main>
    </div>
  );
}
