"use client";

import * as React from "react";
import { ApiError } from "@/lib/api/client";
import { platformOpsClient, type OpsTelemetryResponse } from "@/lib/platform-ops";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";

export function OpsTelemetryDashboard() {
  const [data, setData] = React.useState<OpsTelemetryResponse | null>(null);
  const [denied, setDenied] = React.useState(false);
  const [error, setError] = React.useState(false);

  React.useEffect(() => {
    let live = true;
    platformOpsClient.getOpsTelemetry().then(result => {
      if (live) setData(result);
    }).catch(err => {
      if (!live) return;
      if (err instanceof ApiError && err.status === 403) setDenied(true);
      else setError(true);
    });
    return () => { live = false; };
  }, []);

  if (denied) return <Card role="status"><CardHeader><CardTitle>Operations access restricted</CardTitle></CardHeader><CardContent><p>This dashboard is available to authorized operations staff only.</p></CardContent></Card>;
  if (error) return <p role="alert" className="rounded border border-red-300 p-3">Operations telemetry could not be loaded.</p>;
  if (!data) return <p role="status">Loading operations telemetry…</p>;

  const metric = data.metrics;
  const rateMap = metric["429_rate_by_provider"] ?? Object.fromEntries(Object.entries(metric.rate_429_by_provider ?? {}).map(([provider, rate]) => [provider, { rate, count_429: 0 }]));
  const alerts = data.active_alerts ?? metric.active_alerts ?? [];
  const labels: Array<[string, string | number]> = [
    ["TTFT p50", `${metric.ttft_ms_summary?.p50_ms ?? metric.ttft_ms_p50 ?? 0} ms`],
    ["TTFT p95", `${metric.ttft_ms_summary?.p95_ms ?? metric.ttft_ms_p95 ?? 0} ms`],
    ["Tokens per second", metric.tokens_per_sec_summary?.p50 ?? metric.tokens_per_sec ?? 0],
    ["Failover rate", `${((metric.failover_rate_overall ?? metric.failover_rate ?? 0) * 100).toFixed(2)}%`],
    ["Key broker decrypt rate", metric.key_broker_decrypt_rate],
  ];

  return (
    <div className="space-y-6">
      <header>
        <p className="text-sm font-semibold uppercase tracking-wide text-emerald-700 dark:text-emerald-400">Internal operations</p>
        <h1 className="mt-1 text-3xl font-bold">Ops telemetry</h1>
        <p className="mt-2 text-sm">Snapshot: {new Date(data.timestamp).toLocaleString()}</p>
      </header>
      <section className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {labels.map(([label, value]) => <Card key={label}><CardHeader><CardTitle>{label}</CardTitle></CardHeader><CardContent><p className="text-2xl font-bold">{value}</p></CardContent></Card>)}
      </section>
      <Card>
        <CardHeader><CardTitle>429 rate by provider</CardTitle></CardHeader>
        <CardContent>
          {Object.entries(rateMap).length ? <ul>{Object.entries(rateMap).map(([provider, value]) => <li key={provider}>{provider}: {(value.rate * 100).toFixed(2)}% ({value.count_429} responses)</li>)}</ul> : <p>No provider 429 rates reported.</p>}
        </CardContent>
      </Card>
      <Card>
        <CardHeader><CardTitle>Active alerts</CardTitle></CardHeader>
        <CardContent>
          {alerts.length ? <ul className="list-inside list-disc">{alerts.map((alert, index) => <li key={index}>{typeof alert === "string" ? alert : alert.message ?? alert.alert ?? "Active alert"}</li>)}</ul> : <p>No active alerts.</p>}
        </CardContent>
      </Card>
    </div>
  );
}
