"use client";

import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";

type Settings = { github_writes_enabled?: boolean };

/** One banner, one condition: warn only when the system cannot post. */
export function ModeBanner() {
  const q = useQuery({
    queryKey: ["settings"],
    queryFn: () => api<Settings>("/settings"),
  });
  if (q.data?.github_writes_enabled !== false) return null;
  return (
    <div
      className="border border-amber/60 bg-amber/10 px-4 py-2 text-sm text-ink rounded-sm mb-4"
      role="status"
    >
      <strong>Posting is switched off</strong> — the agent analyses issues and
      prepares fixes but cannot open PRs or comment until GitHub writes are
      enabled on the server.
    </div>
  );
}
