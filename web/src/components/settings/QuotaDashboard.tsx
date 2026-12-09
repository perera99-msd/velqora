"use client";

import * as React from "react";
import { platformOpsClient, type QuotaSummaryResponse } from "@/lib/platform-ops";
import { ApiError } from "@/lib/api/client";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";

export function QuotaDashboard() {
  const [quota, setQuota] = React.useState<QuotaSummaryResponse | null>(null);
  const [paid, setPaid] = React.useState(false);
  const [remaining, setRemaining] = React.useState<Record<string, number>>({});
  const [loading, setLoading] = React.useState(true);
  const [saving, setSaving] = React.useState(false);
  const [error, setError] = React.useState("");
  const load = React.useCallback(async () => {
    setLoading(true);
    try {
      const [q, settings] = await Promise.all([platformOpsClient.getQuotaSummary(), platformOpsClient.getRoutingSettings()]);
      setQuota(q); setPaid(settings.allow_paid_escalation);
      setRemaining(Object.fromEntries(Object.entries(q.cooldown_timers).map(([id, timer]) => [id, timer.remaining_seconds]))); setError("");
    } catch { setError("Quota and key health could not be loaded. Please retry."); }
    finally { setLoading(false); }
  }, []);
  React.useEffect(() => { void load(); }, [load]);
  React.useEffect(() => {
    const timer = window.setInterval(() => setRemaining(current => Object.fromEntries(Object.entries(current).map(([id, seconds]) => [id, Math.max(0, seconds - 1)]))), 1000);
    return () => window.clearInterval(timer);
  }, []);
  const updatePaid = async (value: boolean) => {
    setSaving(true); setError("");
    try { await platformOpsClient.updateRoutingSettings({ allow_paid_escalation: value }); setPaid(value); }
    catch (err) { setError(err instanceof ApiError ? err.message : "Routing settings could not be updated."); }
    finally { setSaving(false); }
  };

  if (loading) return <p role="status" className="p-6">Loading quota and provider health…</p>;
  return <div className="space-y-6"><header><p className="text-sm font-semibold uppercase tracking-wide text-emerald-700 dark:text-emerald-400">Account health</p><h1 className="mt-1 text-3xl font-bold">Quota & provider health</h1></header>
    {error && <div role="alert" className="rounded-md border border-red-300 bg-red-50 p-3 text-sm text-red-900 dark:border-red-800 dark:bg-red-950 dark:text-red-100">{error}<Button className="ml-3" size="sm" variant="outline" onClick={() => void load()}>Retry</Button></div>}
    {!quota && !error && <p>No quota data is available yet.</p>}
    {quota && <><section aria-label="Tier quota breakdown" className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">{([1,2,3,4] as const).map(tier => { const value = quota.tier_breakdown[`tier_${tier}`]; return <Card key={tier}><CardHeader><CardTitle>Tier {tier}</CardTitle></CardHeader><CardContent><p>{value.keys} provider keys</p><p className="text-sm text-zinc-600 dark:text-zinc-300">{value.requests_remaining} requests remaining</p></CardContent></Card>; })}</section>
      <Card><CardHeader><CardTitle>Provider key health</CardTitle></CardHeader><CardContent>{Object.keys(quota.cooldown_timers).length === 0 ? <p>No provider cooldowns are active.</p> : <ul className="space-y-2">{Object.entries(quota.cooldown_timers).map(([provider, timer]) => <li key={provider} className="flex flex-wrap justify-between gap-2"><span>{provider}</span><span role="status" aria-live="polite" className="rounded-full bg-amber-100 px-2 py-1 text-amber-950 dark:bg-amber-950 dark:text-amber-100">Cooling down · {remaining[provider] ?? timer.remaining_seconds}s</span></li>)}</ul>}<p className="mt-4 text-sm">Active keys: {quota.key_health.active_keys} · Revoked: {quota.key_health.revoked_keys} · Expiring soon: {quota.key_health.expiring_soon_keys}</p></CardContent></Card>
      <Card><CardHeader><CardTitle>Virtual key usage</CardTitle></CardHeader><CardContent><p>{quota.virtual_key_usage.active_virtual_keys} active of {quota.virtual_key_usage.total_virtual_keys} virtual keys</p><p className="text-sm text-zinc-600 dark:text-zinc-300">{quota.virtual_key_usage.requests_today} requests today</p></CardContent></Card>
      <Card><CardHeader><CardTitle>Paid escalation</CardTitle></CardHeader><CardContent><label className="flex items-start gap-3"><input type="checkbox" className="mt-1 h-4 w-4" checked={paid} disabled={saving} onChange={e => void updatePaid(e.target.checked)} aria-label="Allow Paid Escalation (Tier 4)" /><span><span className="font-semibold">Allow Paid Escalation (Tier 4)</span><span className="mt-1 block text-sm text-zinc-700 dark:text-zinc-300">Off by default. Auto Mode only uses your Tier 4 paid keys after all free Tier 1–2 keys are exhausted.</span></span></label></CardContent></Card></>}
  </div>;
}
