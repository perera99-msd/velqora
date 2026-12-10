import Link from "next/link";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";

export function TermsOfServiceContent() {
  return (
    <article className="mx-auto max-w-4xl space-y-6 text-zinc-900 dark:text-zinc-100">
      <header className="space-y-2 border-b border-zinc-200 pb-4 dark:border-zinc-800">
        <p className="text-xs font-semibold uppercase tracking-widest text-emerald-700 dark:text-emerald-400">
          BYOK Terms of Use
        </p>
        <h1 className="text-3xl font-bold tracking-tight text-zinc-950 dark:text-zinc-50">
          VELQORA Terms of Service (BYOK)
        </h1>
        <p className="text-sm text-zinc-700 dark:text-zinc-300">
          Effective: December 2026 · Governs usage of the VELQORA web workspace, studios,
          and OpenAI-compatible <code className="font-mono text-xs">/v1</code> Virtual
          Gateway.
        </p>
      </header>

      <Card>
        <CardHeader>
          <CardTitle className="text-lg">
            1. Bring-Your-Own-Key (BYOK) Responsibility
          </CardTitle>
        </CardHeader>
        <CardContent className="space-y-2 text-sm text-zinc-700 dark:text-zinc-300">
          <p>
            VELQORA operates on a Zero-Burn BYOK model. You connect and manage your own
            upstream AI provider API keys and remain solely responsible for key security,
            upstream account standing, rate limits, and any charges incurred on external
            provider accounts.
          </p>
          <p>
            <strong>Zero-Burn Paid Escalation Guard:</strong> Auto Mode excludes Tier 4
            paid provider keys by default unless you explicitly enable{" "}
            <code className="font-mono text-xs">allow_paid_escalation</code> in Quota
            Settings or select a paid model directly.
          </p>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="text-lg">2. Third-Party Provider Compliance</CardTitle>
        </CardHeader>
        <CardContent className="space-y-2 text-sm text-zinc-700 dark:text-zinc-300">
          <p>
            You agree to comply with the terms of each upstream AI provider you connect,
            including usage restrictions highlighted by persistent badges in VELQORA (such
            as <em>Non-Commercial Only</em>, <em>Prototyping Only</em>, and{" "}
            <em>Free Quota Only + Card Terms</em>).
          </p>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="text-lg">
            3. Acceptable Use, File Safety &amp; Enforcement
          </CardTitle>
        </CardHeader>
        <CardContent className="space-y-2 text-sm text-zinc-700 dark:text-zinc-300">
          <ul className="list-inside list-disc space-y-1">
            <li>
              Do not upload malware, attempt Trust Zone 2 or Zone 5 sandbox escapes, probe
              other tenants&apos; resources, or abuse virtual key rate limits.
            </li>
            <li>
              Do not run automated security tests against third-party upstream providers or
              other users&apos; quotas (see{" "}
              <Link
                href="/legal/privacy"
                className="font-semibold text-emerald-700 underline underline-offset-2 dark:text-emerald-400"
              >
                Privacy Policy
              </Link>{" "}
              and{" "}
              <a
                href="/.well-known/security.txt"
                className="font-semibold text-emerald-700 underline underline-offset-2 dark:text-emerald-400"
              >
                /.well-known/security.txt
              </a>
              ).
            </li>
            <li>
              Platform operators may enforce content takedowns, account suspension (
              <code className="font-mono text-xs">account_suspended</code>), or emergency
              Key-Broker kill-switch halts to protect system integrity.
            </li>
          </ul>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="text-lg">4. Availability &amp; Termination</CardTitle>
        </CardHeader>
        <CardContent className="space-y-2 text-sm text-zinc-700 dark:text-zinc-300">
          <p>
            VELQORA provides multi-provider failover on a best-effort basis and does not
            guarantee uninterrupted availability of external third-party AI APIs. You may
            stop using the service and crypto-shred your account and vault keys at any time
            from{" "}
            <Link
              href="/workspace/privacy"
              className="font-semibold text-emerald-700 underline underline-offset-2 dark:text-emerald-400"
            >
              Account Privacy
            </Link>
            .
          </p>
        </CardContent>
      </Card>
    </article>
  );
}
