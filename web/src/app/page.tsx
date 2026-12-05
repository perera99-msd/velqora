import Link from "next/link";
import { ArrowRight, KeyRound, ShieldCheck } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";

export default function HomePage() {
  return (
    <div className="space-y-10">
      <section className="space-y-4">
        <p className="text-xs font-semibold uppercase tracking-widest text-emerald-700 dark:text-emerald-400">
          Zero-Trust BYOK AI Hub
        </p>
        <h1 className="text-3xl font-bold tracking-tight text-zinc-950 dark:text-zinc-50 sm:text-4xl">
          VELQORA — One Universe. Infinite Intelligence.
        </h1>
        <p className="max-w-2xl text-sm text-zinc-600 dark:text-zinc-300 sm:text-base">
          Bring your own free AI provider keys with KMS envelope encryption,
          strict write-only vault isolation, automatic rate-limit failover, and
          8 specialized studios.
        </p>

        <div className="flex flex-wrap gap-3 pt-2">
          <Button asChild size="lg">
            <Link href="/auth/signup">
              Get Started
              <ArrowRight className="h-4 w-4" aria-hidden="true" />
            </Link>
          </Button>
          <Button asChild variant="outline" size="lg">
            <Link href="/onboarding">
              <KeyRound className="h-4 w-4" aria-hidden="true" />
              Key Onboarding Wizard
            </Link>
          </Button>
          <Button asChild variant="secondary" size="lg">
            <Link href="/workspace">Open Workspace</Link>
          </Button>
        </div>
      </section>

      <section
        aria-labelledby="highlights-heading"
        className="grid gap-4 md:grid-cols-3"
      >
        <h2 id="highlights-heading" className="sr-only">
          Platform Highlights
        </h2>
        <Card>
          <CardHeader>
            <div className="flex items-center gap-2">
              <ShieldCheck
                className="h-5 w-5 text-emerald-700 dark:text-emerald-400"
                aria-hidden="true"
              />
              <CardTitle className="text-base">Write-Only Key Vault</CardTitle>
            </div>
            <CardDescription>
              Keys are encrypted in our isolated Zone 4 Key Broker with per-user
              DEKs and never revealed back to browsers.
            </CardDescription>
          </CardHeader>
          <CardContent className="text-xs text-zinc-600 dark:text-zinc-400">
            Masked last-4 previews, SHA-256 fingerprints, step-up re-auth, and
            one-click crypto-shred.
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="text-base">2-of-3 Starter Unlock</CardTitle>
            <CardDescription>
              Connect at least two of Google AI Studio, Groq, or OpenRouter
              (:free) to arm Auto Mode failover and unlock the workspace.
            </CardDescription>
          </CardHeader>
          <CardContent className="text-xs text-zinc-600 dark:text-zinc-400">
            Step-by-step non-technical guides, inline Test Key checks, and
            transparent provider term notices.
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="text-base">
              Phishing-Resistant Auth
            </CardTitle>
            <CardDescription>
              httpOnly __Host- sessions, Argon2id, TOTP MFA, WebAuthn passkeys,
              and Cloudflare Turnstile protection.
            </CardDescription>
          </CardHeader>
          <CardContent className="text-xs text-zinc-600 dark:text-zinc-400">
            Zero session or key storage in localStorage or sessionStorage.
          </CardContent>
        </Card>
      </section>
    </div>
  );
}
