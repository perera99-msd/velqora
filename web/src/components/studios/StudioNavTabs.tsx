"use client";

import * as React from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  BookOpen,
  Film,
  ImageIcon,
  MessageSquare,
  Mic,
  Scale,
  Table2,
} from "lucide-react";
import { cn } from "@/lib/utils";

const STUDIO_NAV_ITEMS = [
  { href: "/workspace", label: "Chat", icon: MessageSquare, exact: true },
  {
    href: "/workspace/studios/image",
    label: "Image Studio",
    icon: ImageIcon,
    exact: false,
  },
  {
    href: "/workspace/studios/voice",
    label: "Voice & Audio Studio",
    icon: Mic,
    exact: false,
  },
  {
    href: "/workspace/studios/video",
    label: "Video Studio",
    icon: Film,
    exact: false,
  },
  {
    href: "/workspace/studios/research",
    label: "Deep Research",
    icon: BookOpen,
    exact: false,
  },
  {
    href: "/workspace/studios/data",
    label: "Data & Excel",
    icon: Table2,
    exact: false,
  },
  {
    href: "/workspace/studios/council",
    label: "Council",
    icon: Scale,
    exact: false,
  },
] as const;

export function StudioNavTabs() {
  const pathname = usePathname() ?? "/workspace";

  return (
    <nav
      aria-label="Workspace studios navigation"
      data-testid="studio-nav-tabs"
      className="mb-4 flex flex-wrap items-center gap-1.5 rounded-xl border border-zinc-200 bg-white p-1.5 shadow-sm dark:border-zinc-800 dark:bg-zinc-900"
    >
      {STUDIO_NAV_ITEMS.map(({ href, label, icon: Icon, exact }) => {
        const active = exact
          ? pathname === href
          : pathname === href || pathname.startsWith(`${href}/`);
        return (
          <Link
            key={href}
            href={href}
            aria-current={active ? "page" : undefined}
            className={cn(
              "inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-600 sm:text-sm",
              active
                ? "bg-emerald-700 text-white dark:bg-emerald-500 dark:text-zinc-950"
                : "text-zinc-700 hover:bg-zinc-100 hover:text-zinc-950 dark:text-zinc-300 dark:hover:bg-zinc-800 dark:hover:text-zinc-50"
            )}
          >
            <Icon className="h-4 w-4 shrink-0" aria-hidden="true" />
            <span>{label}</span>
          </Link>
        );
      })}
    </nav>
  );
}
