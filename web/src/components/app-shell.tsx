"use client";

import * as React from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  Activity,
  KeyRound,
  LayoutGrid,
  Lock,
  LogOut,
  Shield,
  ShieldAlert,
  UserCheck,
  Wrench,
} from "lucide-react";
import { apiClient } from "@/lib/api/client";
import { Button } from "@/components/ui/button";
import { ThemeToggleButton } from "@/components/theme-provider";
import { cn } from "@/lib/utils";
import { CookieConsentBanner } from "@/components/legal/CookieConsentBanner";
import { ProviderStatusBanner } from "@/components/status/ProviderStatusBanner";

const NAV_ITEMS = [
  { href: "/onboarding", label: "Key Onboarding", icon: KeyRound },
  { href: "/workspace", label: "Workspace", icon: LayoutGrid },
  { href: "/workspace/developer-keys", label: "Developer keys", icon: KeyRound },
  { href: "/workspace/quota", label: "Quota", icon: Activity },
  { href: "/workspace/privacy", label: "Privacy", icon: Lock },
  { href: "/workspace/ops", label: "Ops", icon: Wrench },
  { href: "/workspace/admin", label: "Admin", icon: ShieldAlert },
  { href: "/status", label: "Status", icon: Activity },
  { href: "/settings/security", label: "Security & MFA", icon: Shield },
  { href: "/auth/login", label: "Sign In", icon: UserCheck },
] as const;

export function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const [logoutStatus, setLogoutStatus] = React.useState("");

  // Trust Zone 2: /artifact-viewer renders with zero main-app chrome or API client hooks
  if (pathname?.startsWith("/artifact-viewer")) {
    return (
      <main id="main-content" className="min-h-screen">
        {children}
      </main>
    );
  }

  const handleLogout = async () => {
    try {
      await apiClient.logout();
      setLogoutStatus("Signed out of this session.");
    } catch {
      setLogoutStatus("Session cleared locally.");
    }
  };

  return (
    <div className="min-h-screen bg-surface text-ink transition-colors">
      <header className="sticky top-0 z-40 border-b border-zinc-200 bg-white/90 backdrop-blur dark:border-zinc-800 dark:bg-zinc-950/90">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-3 px-4 py-3 sm:px-6">
          <Link
            href="/"
            className="flex items-center gap-2 text-base font-bold tracking-tight text-zinc-950 dark:text-zinc-50"
          >
            <span className="inline-flex h-7 w-7 items-center justify-center rounded-md bg-emerald-700 text-xs font-extrabold text-white dark:bg-emerald-500 dark:text-zinc-950">
              V
            </span>
            <span>VELQORA</span>
          </Link>

          <nav aria-label="Primary navigation" className="flex flex-wrap items-center gap-1">
            {NAV_ITEMS.map(({ href, label, icon: Icon }) => {
              const active = pathname === href || pathname.startsWith(`${href}/`);
              return (
                <Link
                  key={href}
                  href={href}
                  aria-current={active ? "page" : undefined}
                  className={cn(
                    "inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-semibold transition-colors sm:text-sm",
                    active
                      ? "bg-emerald-100 text-emerald-950 dark:bg-emerald-950 dark:text-emerald-200"
                      : "text-zinc-700 hover:bg-zinc-100 hover:text-zinc-950 dark:text-zinc-300 dark:hover:bg-zinc-800 dark:hover:text-zinc-50"
                  )}
                >
                  <Icon className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>{label}</span>
                </Link>
              );
            })}
          </nav>

          <div className="flex items-center gap-2">
            <ThemeToggleButton />
            <Button
              variant="ghost"
              size="sm"
              onClick={handleLogout}
              aria-label="Sign out"
            >
              <LogOut className="h-4 w-4" aria-hidden="true" />
              <span className="hidden sm:inline">Sign out</span>
            </Button>
          </div>
        </div>
      </header>

      <div role="status" aria-live="polite" className="sr-only">
        {logoutStatus}
      </div>

      <main id="main-content" className="mx-auto max-w-6xl px-4 py-8 sm:px-6">
        {pathname?.startsWith("/workspace") && <ProviderStatusBanner />}
        {children}
      </main>

      <CookieConsentBanner />

      <footer className="border-t border-zinc-200 bg-white/80 px-4 py-6 text-xs text-zinc-700 dark:border-zinc-800 dark:bg-zinc-950/80 dark:text-zinc-300 sm:px-6">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-4">
          <p className="font-medium">
            VELQORA — Zero-Trust BYOK AI Hub (One Universe. Infinite Intelligence.)
          </p>
          <nav aria-label="Legal and compliance footer" className="flex flex-wrap items-center gap-4">
            <Link
              href="/legal/privacy"
              className="font-medium underline underline-offset-2 hover:text-zinc-950 dark:hover:text-zinc-50"
            >
              Privacy Policy
            </Link>
            <Link
              href="/legal/terms"
              className="font-medium underline underline-offset-2 hover:text-zinc-950 dark:hover:text-zinc-50"
            >
              Terms of Service
            </Link>
            <Link
              href="/status"
              className="font-medium underline underline-offset-2 hover:text-zinc-950 dark:hover:text-zinc-50"
            >
              System Status
            </Link>
            <a
              href="/.well-known/security.txt"
              className="font-medium underline underline-offset-2 hover:text-zinc-950 dark:hover:text-zinc-50"
            >
              security.txt
            </a>
          </nav>
        </div>
      </footer>
    </div>
  );
}
