import type { Metadata } from "next";
import type { ReactNode } from "react";
import "./globals.css";
import { AppShell } from "@/components/app-shell";
import { ReauthProvider } from "@/components/reauth-provider";
import { ThemeProvider } from "@/components/theme-provider";

export const metadata: Metadata = {
  title: "VELQORA — One Universe. Infinite Intelligence.",
  description: "Zero-Burn BYOK AI Gateway & Multi-Agent Workspace",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en" suppressHydrationWarning>
      <body className="min-h-screen antialiased">
        <a
          href="#main-content"
          className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-50 focus:rounded focus:bg-white focus:px-3 focus:py-2 focus:text-black focus:shadow-lg"
        >
          Skip to main content
        </a>
        <ThemeProvider initialTheme="dark">
          <ReauthProvider>
            <AppShell>{children}</AppShell>
          </ReauthProvider>
        </ThemeProvider>
      </body>
    </html>
  );
}
