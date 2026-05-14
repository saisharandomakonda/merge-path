"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";

const NAV: { href: string; label: string }[] = [
  { href: "/", label: "Dashboard" },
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
  const s = useQuery({
    queryKey: ["settings"],
    queryFn: () => api<{ operating_mode: string }>("/settings"),
  });
  const mode = s.data?.operating_mode ?? "commenting";
  return (
    <aside className="w-56 bg-cream border-r border-edge px-4 py-6 sticky top-0 h-screen">
      <div className="mb-6">
        <h2 className="font-serif text-xl text-ink">Mergepath</h2>
        <p className="text-xs text-gray-600 mt-1">Autonomous OSS agent</p>
      </div>
      <div className="mb-6">
        <span
          className={`block w-full text-center text-xs px-2 py-1.5 rounded-sm border ${
            mode === "commenting"
              ? "border-forest bg-forest/10 text-forest"
              : "border-oxblood bg-oxblood/10 text-oxblood"
          }`}
          title={
            mode === "commenting"
              ? "Bot only comments — no PRs are opened"
              : "Full pipeline — PRs will be opened on engaged issues"
          }
        >
          {mode === "commenting" ? "Commenting mode" : "Dev mode · PRs ON"}
        </span>
      </div>
      <nav className="flex flex-col gap-1 text-sm">
        {NAV.map((n) => {
          const active = n.href === "/" ? pathname === "/" : pathname?.startsWith(n.href);
          return (
            <Link
              key={n.href}
              href={n.href}
              className={`px-3 py-2 rounded-sm border ${
                active ? "border-ink bg-ink text-cream" : "border-transparent hover:bg-edge/40"
              }`}
            >
              {n.label}
            </Link>
          );
        })}
      </nav>
    </aside>
  );
}
