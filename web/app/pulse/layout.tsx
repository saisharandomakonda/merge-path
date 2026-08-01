"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

const TABS: { href: string; label: string; icon: string }[] = [
  { href: "/pulse", label: "Summary", icon: "◧" },
  { href: "/pulse/comments", label: "Comments", icon: "❝" },
  { href: "/pulse/live", label: "Live", icon: "◉" },
];

function titleFor(pathname: string): string {
  if (pathname.startsWith("/pulse/comments")) return "Comments";
  if (pathname.startsWith("/pulse/live")) return "Live";
  return "Pulse";
}

export default function PulseLayout({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();

  return (
    <div className="pulse-root">
      <header className="pulse-header">
        <h1 className="font-serif text-lg leading-none text-ink">{titleFor(pathname)}</h1>
        <span className="flex items-center gap-2 text-[11px] uppercase tracking-wide text-gray-600">
          <span className="pulse-dot" aria-hidden="true" />
          live
        </span>
      </header>

      <div className="pulse-content">{children}</div>

      <nav className="pulse-tabs" aria-label="Pulse sections">
        {TABS.map((tab) => {
          const active = tab.href === "/pulse" ? pathname === "/pulse" : pathname.startsWith(tab.href);
          return (
            <Link
              key={tab.href}
              href={tab.href}
              data-active={active}
              aria-current={active ? "page" : undefined}
              className="pulse-tab"
            >
              <span className="pulse-tab-icon" aria-hidden="true">
                {tab.icon}
              </span>
              {tab.label}
            </Link>
          );
        })}
      </nav>
    </div>
  );
}
