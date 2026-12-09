"use client";

import * as React from "react";
import { Check, Copy, KeyRound } from "lucide-react";
import { ApiError } from "@/lib/api/client";
import { platformOpsClient, type VirtualKeyCreateRequest, type VirtualKeyListItem } from "@/lib/platform-ops";
import { AGENT_MODES } from "@/features/chat/agent-modes";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";

export function VirtualKeysManager() {
  const [keys, setKeys] = React.useState<VirtualKeyListItem[]>([]);
  const [name, setName] = React.useState("");
  const [scopes, setScopes] = React.useState(["chat.completions", "models.read"]);
  const [rpm, setRpm] = React.useState("60");
  const [expiry, setExpiry] = React.useState("");
  const [allowedModes, setAllowedModes] = React.useState<string[]>([]);
  const [secret, setSecret] = React.useState<string | null>(null);
  const [loading, setLoading] = React.useState(true);
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState("");
  const [notice, setNotice] = React.useState("");
  const [copied, setCopied] = React.useState(false);

  const refresh = React.useCallback(async () => {
    setLoading(true);
    try { setKeys((await platformOpsClient.listVirtualKeys()).virtual_keys); setError(""); }
    catch { setError("Virtual keys could not be loaded. Please retry."); }
    finally { setLoading(false); }
  }, []);
  React.useEffect(() => { void refresh(); }, [refresh]);

  const create = async (event: React.FormEvent) => {
    event.preventDefault(); setBusy(true); setError("");
    const body: VirtualKeyCreateRequest = { name: name.trim(), scopes: scopes as VirtualKeyCreateRequest["scopes"], rpm_limit: Number(rpm) };
    if (allowedModes.length) body.allowed_agent_modes = allowedModes;
    if (expiry) body.expires_in_days = Number(expiry);
    try {
      const result = await platformOpsClient.createVirtualKey(body);
      setSecret(result.token); setName(""); setAllowedModes([]); await refresh();
    } catch (err) {
      setError(err instanceof ApiError && err.reauthRequired ? "Identity verification was cancelled. Please retry." : "The virtual key could not be created. Please retry.");
    } finally { setBusy(false); }
  };

  const revoke = async (key: VirtualKeyListItem) => {
    if (!window.confirm(`Revoke “${key.name}”? Applications using this key will stop working.`)) return;
    setBusy(true); setError("");
    try { await platformOpsClient.revokeVirtualKey(key.virtual_key_id); setNotice(`${key.name} was revoked.`); await refresh(); }
    catch { setError("The key could not be revoked. Please retry."); }
    finally { setBusy(false); }
  };

  const copySecret = async () => {
    if (!secret) return;
    try { await navigator.clipboard.writeText(secret); setCopied(true); setNotice("Virtual key copied. Store it in your password manager now."); }
    catch { setError("Clipboard access failed. Select and copy the key manually."); }
  };
  const origin = typeof window === "undefined" ? "https://api.example.com" : window.location.origin;

  return <div className="space-y-6">
    <header><p className="text-sm font-semibold uppercase tracking-wide text-emerald-700 dark:text-emerald-400">Developer access</p><h1 className="mt-1 text-3xl font-bold">Virtual developer keys</h1><p className="mt-2 max-w-2xl text-sm text-zinc-600 dark:text-zinc-300">Create scoped keys for tools that connect to the VELQORA OpenAI-compatible API.</p></header>
    {error && <p role="alert" className="rounded-md border border-red-300 bg-red-50 p-3 text-sm text-red-900 dark:border-red-800 dark:bg-red-950 dark:text-red-100">{error}</p>}
    <p className="sr-only" role="status" aria-live="polite">{notice}</p>
    <Card><CardHeader><CardTitle>Create a virtual key</CardTitle></CardHeader><CardContent>
      <form className="grid gap-4 sm:grid-cols-2" onSubmit={create}>
        <label className="space-y-1 text-sm font-medium">Key name<Input required maxLength={120} value={name} onChange={e => setName(e.target.value)} placeholder="My development app" /></label>
        <label className="space-y-1 text-sm font-medium">Requests per minute<Input required type="number" min="1" max="6000" value={rpm} onChange={e => setRpm(e.target.value)} /></label>
        <fieldset className="space-y-2 sm:col-span-2"><legend className="text-sm font-medium">Permissions</legend>{(["chat.completions", "models.read"] as const).map(scope => <label key={scope} className="mr-5 inline-flex items-center gap-2 text-sm"><input type="checkbox" checked={scopes.includes(scope)} onChange={e => setScopes(prev => e.target.checked ? [...prev, scope] : prev.filter(x => x !== scope))} />{scope}</label>)}</fieldset>
        <fieldset className="space-y-2 sm:col-span-2"><legend className="text-sm font-medium">Agent mode access (optional)</legend><p className="text-xs text-zinc-600 dark:text-zinc-300">Leave all unchecked to allow every agent mode.</p><div className="grid gap-2 sm:grid-cols-2">{AGENT_MODES.map(mode => <label key={mode.id} className="inline-flex items-center gap-2 text-sm"><input type="checkbox" aria-label={`Restrict key to ${mode.shortName}`} checked={allowedModes.includes(mode.id)} onChange={e => setAllowedModes(prev => e.target.checked ? [...prev, mode.id] : prev.filter(value => value !== mode.id))} />{mode.shortName}</label>)}</div></fieldset>
        <label className="space-y-1 text-sm font-medium">Expiry in days (optional)<Input type="number" min="1" max="365" value={expiry} onChange={e => setExpiry(e.target.value)} placeholder="No expiry" /></label>
        <div className="flex items-end"><Button type="submit" disabled={busy || !scopes.length}><KeyRound className="h-4 w-4" aria-hidden="true" />Create key</Button></div>
      </form>
    </CardContent></Card>
    <Card><CardHeader><CardTitle>Existing keys</CardTitle></CardHeader><CardContent>
      {loading ? <p role="status">Loading virtual keys…</p> : keys.length === 0 ? <p className="text-sm text-zinc-600 dark:text-zinc-300">No virtual keys yet. Create one when you are ready to connect a developer tool.</p> : <div className="overflow-x-auto"><table className="w-full min-w-[640px] text-left text-sm"><thead><tr className="border-b"><th className="p-2">Name</th><th className="p-2">Prefix</th><th className="p-2">Scopes</th><th className="p-2">RPM</th><th className="p-2">Last used</th><th className="p-2">Status</th><th className="p-2"><span className="sr-only">Actions</span></th></tr></thead><tbody>{keys.map(key => <tr key={key.virtual_key_id} className="border-b border-zinc-200 dark:border-zinc-800"><td className="p-2 font-medium">{key.name}</td><td className="p-2 font-mono">{key.key_prefix}</td><td className="p-2">{key.scopes.join(", ")}</td><td className="p-2">{key.rpm_limit}</td><td className="p-2">{key.last_used_at ? new Date(key.last_used_at).toLocaleString() : "Never"}</td><td className="p-2"><span className="rounded-full bg-emerald-100 px-2 py-1 text-emerald-900 dark:bg-emerald-950 dark:text-emerald-200">{key.status}</span></td><td className="p-2">{key.status === "active" && <Button variant="destructive" size="sm" disabled={busy} onClick={() => void revoke(key)}>Revoke</Button>}</td></tr>)}</tbody></table></div>}
    </CardContent></Card>
    <Dialog open={Boolean(secret)} onOpenChange={open => { if (!open) { setSecret(null); setCopied(false); } }}><DialogContent aria-describedby="key-reveal-description" className="max-w-xl"><DialogTitle>Your new virtual key</DialogTitle><DialogDescription id="key-reveal-description">Shown once — never stored in browser storage. Copy it now and save it securely.</DialogDescription>{secret && <div className="mt-4 space-y-3"><code className="block break-all rounded bg-zinc-100 p-3 text-sm dark:bg-zinc-950">{secret}</code><Button onClick={() => void copySecret()}><Copy className="h-4 w-4" aria-hidden="true" />{copied ? <><Check className="h-4 w-4" aria-hidden="true" />Copied</> : "Copy key"}</Button><h3 className="font-semibold">OpenAI SDK</h3><pre className="overflow-x-auto rounded bg-zinc-100 p-3 text-xs dark:bg-zinc-950">{`from openai import OpenAI\nclient = OpenAI(api_key="YOUR_VELQORA_KEY", base_url="${origin}/v1")`}</pre><h3 className="font-semibold">curl</h3><pre className="overflow-x-auto rounded bg-zinc-100 p-3 text-xs dark:bg-zinc-950">{`curl ${origin}/v1/chat/completions \\\n  -H "Authorization: Bearer $VELQORA_API_KEY" \\\n  -H "Content-Type: application/json" \\\n  -d '{"model":"auto","messages":[{"role":"user","content":"Hello"}]}'`}</pre><h3 className="font-semibold">VS Code / CLI base URL</h3><code className="block rounded bg-zinc-100 p-3 text-xs dark:bg-zinc-950">{origin}/v1</code></div>}</DialogContent></Dialog>
  </div>;
}
