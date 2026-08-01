"use client";

import Link from "next/link";
import Image from "next/image";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";

const NAV: { href: string; label: string }[] = [
  { href: "/northstar", label: "Overview" },
  { href: "/live", label: "Live" },
  { href: "/prs", label: "PRs" },
  { href: "/activity", label: "Activity" },
  { href: "/repos", label: "Repos" },
  { href: "/issues", label: "Issues" },
  { href: "/settings", label: "Settings" },
];

export function Sidebar() {
  const pathname = usePathname();
  const [mobileOpen, setMobileOpen] = useState(false);
  const [isHydrated, setIsHydrated] = useState(false);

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

  // Pulse is a standalone mobile shell with its own header and tab bar.
  if (pathname.startsWith("/pulse")) return null;

  return (
    <>
      <header className="mobile-header lg:hidden">
        <Link href="/northstar" className="flex min-h-11 items-center gap-3" aria-label="Mergepath dashboard">
          <Image src="/icons/icon-192.png" alt="" width={34} height={34} className="app-icon" priority />
          <span>
            <span className="block font-serif text-lg leading-none text-ink">Mergepath</span>
            <span className="mt-1 block text-[11px] leading-none text-gray-600">Autonomous OSS</span>
          </span>
        </Link>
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
            <p className="mt-1 text-sm text-gray-600">Autonomous open-source contributions.</p>
          </div>
          <NavLinks pathname={isHydrated ? pathname : ""} mobile onNavigate={() => setMobileOpen(false)} />
        </aside>
      )}

      <aside className="desktop-sidebar sticky top-0 z-30 hidden h-screen w-56 shrink-0 border-r border-edge bg-cream px-4 py-6 lg:block">
        <Link href="/northstar" className="flex items-center gap-3" aria-label="Mergepath dashboard">
          <Image src="/icons/icon-192.png" alt="" width={36} height={36} className="app-icon" priority />
          <div>
            <h2 className="font-serif text-xl leading-none text-ink">Mergepath</h2>
            <p className="mt-1 text-xs text-gray-600">Autonomous OSS agent</p>
          </div>
        </Link>
        <div className="mt-6">
          <NavLinks pathname={isHydrated ? pathname : ""} />
        </div>
      </aside>
    </>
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
