import Link from "next/link";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";

export function PrivacyPolicyContent() {
  return (
    <article className="mx-auto max-w-4xl space-y-6 text-zinc-900 dark:text-zinc-100">
      <header className="space-y-2 border-b border-zinc-200 pb-4 dark:border-zinc-800">
        <p className="text-xs font-semibold uppercase tracking-widest text-emerald-700 dark:text-emerald-400">
          Legal &amp; Data Protection
        </p>
        <h1 className="text-3xl font-bold tracking-tight text-zinc-950 dark:text-zinc-50">
          VELQORA Privacy Policy
        </h1>
        <p className="text-sm text-zinc-700 dark:text-zinc-300">
          Last updated: December 2026 · Applies to all 5 Trust Zones of the VELQORA
          Zero-Trust BYOK AI Hub.
        </p>
      </header>

      <Card>
        <CardHeader>
          <CardTitle className="text-lg">1. Zero-Trust Write-Only API Key Storage</CardTitle>
        </CardHeader>
        <CardContent className="space-y-2 text-sm text-zinc-700 dark:text-zinc-300">
          <p>
            Your upstream AI provider API keys are encrypted inside Trust Zone 4 (our
            isolated <code className="font-mono text-xs">key-broker/</code> service with zero
            public ingress) using Cloud KMS envelope encryption and unique per-user Data
            Encryption Keys (DEKs) bound to{" "}
            <code className="font-mono text-xs">AAD = user_id || provider_id || key_id</code>.
          </p>
          <p>
            Keys are write-only: once saved, VELQORA never reveals plaintext keys back to
            browsers, never caches decrypted keys in Redis or disk, and never passes
            plaintext keys into LLM prompts or Zone 5 sandboxes.
          </p>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="text-lg">
            2. Zero Prompt or Key Training by VELQORA
          </CardTitle>
        </CardHeader>
        <CardContent className="space-y-2 text-sm text-zinc-700 dark:text-zinc-300">
          <p>
            VELQORA does <strong>not</strong> use your prompts, uploaded documents, media
            assets, chat threads, or API keys to train any foundation or internal models,
            and never sells or shares your API keys with other users.
          </p>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="text-lg">
            3. EU/UK/EEA vs. Non-EEA Third-Party Provider Terms
          </CardTitle>
        </CardHeader>
        <CardContent className="space-y-2 text-sm text-zinc-700 dark:text-zinc-300">
          <p>
            When routing requests through your connected upstream API keys, upstream
            providers process prompts under their own regional data terms:
          </p>
          <ul className="list-inside list-disc space-y-1">
            <li>
              <strong>Zero-Training Providers:</strong> Groq, Cloudflare Workers AI, Z.ai,
              and paid Tier 4 APIs enforce zero prompt retention/training under default API
              terms surfaced via UI badges.
            </li>
            <li>
              <strong>Non-EEA / Free-Tier Training Notices:</strong> Free-tier providers
              such as Google AI Studio outside EEA/UK/CH may use free-tier inputs per
              upstream policy. Enable <strong>Privacy Shield</strong> in Workspace or
              Routing Settings to restrict Auto Mode strictly to Zero-Training endpoints.
            </li>
          </ul>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="text-lg">
            4. Strictly Necessary Cookies &amp; Optional Analytics
          </CardTitle>
        </CardHeader>
        <CardContent className="space-y-2 text-sm text-zinc-700 dark:text-zinc-300">
          <p>
            VELQORA uses strictly necessary{" "}
            <code className="font-mono text-xs">httpOnly</code> cookies (
            <code className="font-mono text-xs">__Host-velqora_session</code> and{" "}
            <code className="font-mono text-xs">__Host-velqora_csrf</code>) for login
            integrity and CSRF protection. Session tokens and API keys are never stored in{" "}
            <code className="font-mono text-xs">localStorage</code> or{" "}
            <code className="font-mono text-xs">sessionStorage</code>. Optional anonymized
            analytics consent is stored as a non-sensitive boolean in{" "}
            <code className="font-mono text-xs">velqora_cookie_consent</code>.
          </p>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="text-lg">
            5. Self-Service GDPR Data Export &amp; Crypto-Shred Deletion
          </CardTitle>
        </CardHeader>
        <CardContent className="space-y-2 text-sm text-zinc-700 dark:text-zinc-300">
          <p>
            Under GDPR Articles 15, 17, and 20, authenticated users can exercise
            self-service controls inside{" "}
            <Link
              href="/workspace/privacy"
              className="font-semibold text-emerald-700 underline underline-offset-2 dark:text-emerald-400"
            >
              Account Privacy &amp; Data Controls
            </Link>
            :
          </p>
          <ul className="list-inside list-disc space-y-1">
            <li>
              <strong>GDPR ZIP Export (`POST /v1/account/export`):</strong> Downloads a
              ZIP archive of profile metadata, masked key previews, chat threads, RAG
              document metadata, media metadata, virtual key prefixes, and key audit logs
              (never plaintext keys or DEKs).
            </li>
            <li>
              <strong>Irreversible Crypto-Shred Deletion (`POST /v1/account/delete`):</strong>{" "}
              Requires step-up re-authentication and{" "}
              <code className="font-mono text-xs">DELETE MY ACCOUNT</code> confirmation;
              permanently destroys your wrapped DEK, purges private R2 objects, deletes
              all database records, and revokes all sessions.
            </li>
          </ul>
          <p>
            Security or privacy inquiries:{" "}
            <a
              href="mailto:security@velqora.dev"
              className="font-semibold text-emerald-700 underline underline-offset-2 dark:text-emerald-400"
            >
              security@velqora.dev
            </a>{" "}
            ·{" "}
            <a
              href="/.well-known/security.txt"
              className="font-semibold text-emerald-700 underline underline-offset-2 dark:text-emerald-400"
            >
              /.well-known/security.txt
            </a>
          </p>
        </CardContent>
      </Card>
    </article>
  );
}
