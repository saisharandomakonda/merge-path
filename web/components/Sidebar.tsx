"use client";

import Link from "next/link";
import Image from "next/image";
import { usePathname } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";

const NAV: { href: string; label: string }[] = [
  { href: "/northstar", label: "North Star" },
  { href: "/results", label: "Results" },
  { href: "/outcomes", label: "Outcomes" },
  { href: "/", label: "Operations" },
  { href: "/live", label: "Live" },
  { href: "/repos", label: "Repos" },
  { href: "/discovery", label: "Discovery" },
  { href: "/scores", label: "Scores" },
  { href: "/issues", label: "Issues" },
  { href: "/queue", label: "Review queue" },
  { href: "/comments", label: "Comments" },
  { href: "/prs", label: "PRs" },
  { href: "/strategy", label: "Strategy" },
  { href: "/activity", label: "Activity" },
  { href: "/settings", label: "Settings" },
];

export function Sidebar() {
  const pathname = usePathname();
  const [mobileOpen, setMobileOpen] = useState(false);
  const [isHydrated, setIsHydrated] = useState(false);
  const settings = useQuery({
    queryKey: ["settings"],
    queryFn: () => api<{ operating_mode: string }>("/settings"),
  });
  const mode = settings.data?.operating_mode ?? "commenting";

  useEffect(() => {
    setMobileOpen(false);
  }, [pathname]);

  useEffect(() => {
    setIsHydrated(true);
  }, []);

  useEffect(() => {
    if (!mobileOpen) return;
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === "Escape") setMobileOpen(false);
    };
    document.addEventListener("keydown", closeOnEscape);
    return () => document.removeEventListener("keydown", closeOnEscape);
  }, [mobileOpen]);

  return (
    <>
      <header className="mobile-header lg:hidden">
        <Link href="/" className="flex min-h-11 items-center gap-3" aria-label="Mergepath operations dashboard">
          <Image src="/icons/icon-192.png" alt="" width={34} height={34} className="app-icon" priority />
          <span>
            <span className="block font-serif text-lg leading-none text-ink">Mergepath</span>
            <span className="mt-1 block text-[11px] leading-none text-gray-600">Operations</span>
          </span>
        </Link>
        <div className="flex items-center gap-2">
          {!mobileOpen && <ModeBadge mode={mode} compact />}
          <button
            type="button"
            className="menu-button"
            aria-label={mobileOpen ? "Close navigation" : "Open navigation"}
            aria-expanded={mobileOpen}
            aria-controls="mobile-navigation"
            onClick={() => setMobileOpen((open) => !open)}
          >
            <span aria-hidden="true">{mobileOpen ? "×" : "☰"}</span>
          </button>
        </div>
      </header>

      {mobileOpen && (
        <button
          type="button"
          className="mobile-nav-scrim lg:hidden"
          aria-label="Close navigation"
          onClick={() => setMobileOpen(false)}
        />
      )}
      {mobileOpen && (
        <aside id="mobile-navigation" className="mobile-drawer lg:hidden">
          <div className="mb-4 border-b border-edge pb-4">
            <p className="font-mono text-xs uppercase text-forest">Private dashboard</p>
            <p className="mt-1 text-sm text-gray-600">Live Mergepath operations and outcomes.</p>
          </div>
          <NavLinks pathname={isHydrated ? pathname : ""} mobile onNavigate={() => setMobileOpen(false)} />
        </aside>
      )}

      <aside className="desktop-sidebar sticky top-0 z-30 hidden h-screen w-56 shrink-0 border-r border-edge bg-cream px-4 py-6 lg:block">
        <Link href="/" className="flex items-center gap-3" aria-label="Mergepath operations dashboard">
          <Image src="/icons/icon-192.png" alt="" width={36} height={36} className="app-icon" priority />
          <div>
            <h2 className="font-serif text-xl leading-none text-ink">Mergepath</h2>
            <p className="mt-1 text-xs text-gray-600">Autonomous OSS agent</p>
          </div>
        </Link>
        <div className="mb-6 mt-6">
        <ModeBadge mode={mode} />
        </div>
        <NavLinks pathname={isHydrated ? pathname : ""} />
      </aside>
    </>
  );
}

function ModeBadge({ mode, compact = false }: { mode: string; compact?: boolean }) {
  return (
    <span
      className={`${compact ? "whitespace-nowrap px-2" : "block w-full px-2 text-center"} rounded-sm border py-1.5 text-xs ${
        mode === "commenting"
          ? "border-forest bg-forest/10 text-forest"
          : "border-oxblood bg-oxblood/10 text-oxblood"
      }`}
      title={
        mode === "commenting"
          ? "Comments enabled; pull requests disabled"
          : "Full pipeline with pull requests enabled"
      }
    >
      {mode === "commenting" ? "Commenting" : "Dev mode"}
    </span>
  );
}

function NavLinks({
  pathname,
  mobile = false,
  onNavigate,
}: {
  pathname: string;
  mobile?: boolean;
  onNavigate?: () => void;
}) {
  return (
    <nav
      className={
        mobile
          ? "grid grid-cols-2 gap-2 text-sm"
          : "flex flex-col gap-1 text-sm"
      }
    >
      {NAV.map((item) => {
        const active = item.href === "/" ? pathname === "/" : pathname.startsWith(item.href);
        return (
          <Link
            key={item.href}
            href={item.href}
            onClick={onNavigate}
            tabIndex={mobile && !onNavigate ? -1 : undefined}
            className={`flex min-h-11 items-center rounded-sm border px-3 py-2 transition-colors ${
              active
                ? "border-ink bg-ink text-cream"
                : "border-transparent text-ink hover:border-edge hover:bg-raised"
            }`}
          >
            {item.label}
          </Link>
        );
      })}
    </nav>
  );
}
