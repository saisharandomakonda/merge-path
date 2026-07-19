"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { api } from "@/lib/api";

type Settings = { operating_mode?: string; github_writes_enabled?: boolean };

export function ModeBanner() {
  const q = useQuery({
    queryKey: ["settings"],
    queryFn: () => api<Settings>("/settings"),
  });
  const mode = q.data?.operating_mode;
  const writesEnabled = q.data?.github_writes_enabled;
  if (writesEnabled === false) {
    return (
      <div
        className="border border-forest/50 bg-forest/10 px-4 py-2 text-sm text-ink rounded-sm mb-4"
        role="status"
      >
        <strong>Local safety mode</strong> — GitHub writes are blocked. Discovery,
        evidence, patching, tests, replay, and shadow decisions may continue.
      </div>
    );
  }
  if (mode !== "commenting") return null;
  return (
    <div
      className="border border-edge bg-cream px-4 py-2 text-sm text-ink rounded-sm mb-4"
      role="status"
    >
      <strong>Legacy commenting mode</strong> — first-contact posting is enabled
      for this older runtime. <Link href="/settings" className="underline">Review safety settings</Link>.
    </div>
  );
}
