"use client";

import * as React from "react";
import Link from "next/link";
import { X } from "lucide-react";
import { platformOpsClient, type StatusResponse } from "@/lib/platform-ops";

const statusLabel = (value: string) => value.charAt(0).toUpperCase() + value.slice(1);

export function ProviderStatusBanner() {
  const [status, setStatus] = React.useState<StatusResponse | null>(null);
  const [dismissed, setDismissed] = React.useState(false);
  React.useEffect(() => { let live = true; const check = async () => { try { const next = await platformOpsClient.getProviderStatus(); if (live) { setStatus(next); setDismissed(false); } } catch { /* Status feed failures do not block workspace use. */ } }; void check(); const timer = window.setInterval(check, 60_000); return () => { live = false; window.clearInterval(timer); }; }, []);
  const affected = status?.providers.filter(item => item.status === "outage" || item.status === "degraded") ?? [];
  if (!affected.length || dismissed) return null;
  return <aside role="status" aria-live="polite" className="relative mb-5 rounded-lg border border-amber-400 bg-amber-50 p-4 pr-12 text-amber-950 dark:border-amber-800 dark:bg-amber-950/60 dark:text-amber-100"><p className="font-semibold">Provider health notice</p><p className="mt-1 text-sm">{affected.map(item => `${item.provider_id}: ${statusLabel(item.status)}`).join(" · ")} may affect availability. The VELQORA Hub remains available.</p><Link className="mt-2 inline-block text-sm font-semibold underline" href="/status">View provider status</Link><button type="button" onClick={() => setDismissed(true)} aria-label="Dismiss provider status notice" className="absolute right-3 top-3 rounded p-1 hover:bg-amber-100 dark:hover:bg-amber-900"><X className="h-4 w-4" aria-hidden="true" /></button></aside>;
}

export function ProviderStatusPage() {
  const [data, setData] = React.useState<StatusResponse | null>(null);
  const [error, setError] = React.useState(false);
  React.useEffect(() => { let live = true; platformOpsClient.getProviderStatus().then(result => { if (live) setData(result); }).catch(() => { if (live) setError(true); }); return () => { live = false; }; }, []);
  return <div className="space-y-6"><header><p className="text-sm font-semibold uppercase tracking-wide text-emerald-700 dark:text-emerald-400">Live service health</p><h1 className="mt-1 text-3xl font-bold">VELQORA status</h1><p className="mt-2 text-sm text-zinc-600 dark:text-zinc-300">Provider incidents are upstream service conditions; they do not necessarily indicate a VELQORA Hub issue.</p></header>{!data && !error && <p role="status">Loading provider status…</p>}{error && <p role="alert" className="rounded border border-red-300 p-3">Status information is temporarily unavailable.</p>}{data && <><section className="rounded-xl border border-zinc-200 p-5 dark:border-zinc-800"><h2 className="font-semibold">Overall Hub health: <span className="capitalize">{data.status}</span></h2><p className="mt-2 text-sm">Last canary check: {data.last_canary_at ? new Date(data.last_canary_at).toLocaleString() : "Not reported"}</p></section><section className="grid gap-3 sm:grid-cols-2">{data.providers.map(provider => <article key={provider.provider_id} className="rounded-xl border border-zinc-200 p-5 dark:border-zinc-800"><h2 className="font-semibold">{provider.provider_id}</h2><p className="mt-2"><span className="rounded-full bg-zinc-100 px-2 py-1 capitalize dark:bg-zinc-800">{statusLabel(provider.status)}</span></p><p className="mt-2 text-sm text-zinc-600 dark:text-zinc-300">Canary latency: {provider.canary_latency_ms == null ? "—" : `${provider.canary_latency_ms} ms`}</p></article>)}</section>{!data.providers.length && <p>No provider status entries are available.</p>}</>}</div>;
}
