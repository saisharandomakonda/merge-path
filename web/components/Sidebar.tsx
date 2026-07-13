"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";

const NAV: { href: string; label: string }[] = [
  { href: "/results", label: "Results" },
  { href: "/", label: "Operations" },
  { href: "/live", label: "Live" },
  { href: "/repos", label: "Repos" },
  { href: "/discovery", label: "Discovery" },
  { href: "/scores", label: "Scores" },
  { href: "/issues", label: "Issues" },
  { href: "/comments", label: "Comments" },
  { href: "/prs", label: "PRs" },
  { href: "/strategy", label: "Strategy" },
  { href: "/activity", label: "Activity" },
  { href: "/settings", label: "Settings" },
];

export function Sidebar() {
  const pathname = usePathname();
  const settings = useQuery({
    queryKey: ["settings"],
    queryFn: () => api<{ operating_mode: string }>("/settings"),
  });
  const mode = settings.data?.operating_mode ?? "commenting";

  return (
    <aside className="sticky top-0 z-30 w-full border-b border-edge bg-cream px-4 py-3 lg:h-screen lg:w-56 lg:border-b-0 lg:border-r lg:py-6">
      <div className="flex items-center justify-between gap-3 lg:block">
        <div>
          <h2 className="font-serif text-xl text-ink">Mergepath</h2>
          <p className="mt-1 hidden text-xs text-gray-600 sm:block">Autonomous OSS agent</p>
        </div>
        <div className="flex items-center gap-2 lg:hidden">
          <ModeBadge mode={mode} compact />
          <details className="mobile-nav relative">
            <summary className="btn secondary list-none">Menu</summary>
            <div className="fixed inset-x-0 top-[69px] border-b border-edge bg-cream px-4 py-3 shadow-2xl">
              <NavLinks pathname={pathname} mobile />
            </div>
          </details>
        </div>
      </div>

      <div className="mb-6 mt-6 hidden lg:block">
        <ModeBadge mode={mode} />
      </div>
      <div className="hidden lg:block">
        <NavLinks pathname={pathname} />
      </div>
    </aside>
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

function NavLinks({ pathname, mobile = false }: { pathname: string; mobile?: boolean }) {
  return (
    <nav
      className={
        mobile
          ? "grid grid-cols-2 gap-2 text-sm sm:grid-cols-3"
          : "flex flex-col gap-1 text-sm"
      }
    >
      {NAV.map((item) => {
        const active = item.href === "/" ? pathname === "/" : pathname.startsWith(item.href);
        return (
          <Link
            key={item.href}
            href={item.href}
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
