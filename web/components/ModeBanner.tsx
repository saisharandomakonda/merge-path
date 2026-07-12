"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { api } from "@/lib/api";

type Settings = { operating_mode?: string };

export function ModeBanner() {
  const q = useQuery({
    queryKey: ["settings"],
    queryFn: () => api<Settings>("/settings"),
  });
  const mode = q.data?.operating_mode;
  if (mode !== "commenting") return null;
  return (
    <div
      className="border border-edge bg-cream px-4 py-2 text-sm text-ink rounded-sm mb-4"
      role="status"
    >
      <strong>Commenting mode</strong> — the bot will fetch, reproduce, and comment
      on issues, but <strong>will not open PRs</strong>.{" "}
      <Link href="/settings" className="underline">Switch to dev mode</Link>{" "}
      when you are ready to ship code.
    </div>
  );
}
