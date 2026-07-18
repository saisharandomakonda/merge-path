"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { api } from "@/lib/api";
import type { Page, PR, ResultsDashboard } from "@/lib/types";

export default function PRsPage() {
  const [view, setView] = useState<"all" | "byrepo">("all");
  const q = useQuery({ queryKey: ["prs"], queryFn: () => api<Page<PR>>("/prs?page_size=100") });
  const resultsQuery = useQuery({
    queryKey: ["results-dashboard", 0],
    queryFn: () => api<ResultsDashboard>("/metrics/results?days=0"),
  });

  if (q.isLoading || resultsQuery.isLoading) return <p>Loading…</p>;
  if (q.isError) return <p className="text-sm text-oxblood">Failed to load pull requests.</p>;
  const items = q.data?.items ?? [];
  const outcomes = resultsQuery.data?.pull_requests;

  if (!items.length) {
    return (
      <div className="space-y-6">
        <div>
          <p className="mb-1 font-mono text-xs uppercase text-forest">Contribution conversion</p>
          <h1 className="text-2xl">Pull requests</h1>
          <p className="mt-1 text-sm text-gray-600">PR lifecycle outcomes and issues with explicit maintainer permission.</p>
        </div>
        <div className="grid grid-cols-2 border-y border-edge md:grid-cols-4">
          <PrMetric label="Raised" value={outcomes?.raised ?? 0} />
          <PrMetric label="Merged" value={outcomes?.merged ?? 0} tone="text-forest" />
          <PrMetric label="Closed" value={outcomes?.closed ?? 0} tone="text-oxblood" />
          <PrMetric label="Ready for PR" value={outcomes?.ready_for_pr ?? 0} tone="text-amber" />
        </div>
        <div className="card border-l-2 border-l-amber">
          <h2 className="text-lg">No PRs have been raised yet</h2>
          <p className="mt-2 text-sm text-gray-600">
            Mergepath is currently in comment-first mode. Only an explicit PR invitation or assignment enters the ready queue; generic maintainer replies no longer count as permission.
          </p>
          <Link href="/results" className="mt-4 inline-flex min-h-11 items-center text-sm text-navy underline">Review reply signals</Link>
        </div>
      </div>
    );
  }

  const grouped: Record<string, PR[]> = {};
  for (const p of items) {
    const key = String(p.repo_id);
    grouped[key] = grouped[key] || [];
    grouped[key].push(p);
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl">Pull requests</h1>
        <div className="flex gap-2">
          <button className={`btn ${view === "all" ? "" : "secondary"}`} onClick={() => setView("all")}>All</button>
          <button className={`btn ${view === "byrepo" ? "" : "secondary"}`} onClick={() => setView("byrepo")}>By repo</button>
        </div>
      </div>

      <div className="grid grid-cols-2 border-y border-edge md:grid-cols-5">
        <PrMetric label="Raised" value={outcomes?.raised ?? items.length} />
        <PrMetric label="Open" value={outcomes?.open ?? 0} tone="text-amber" />
        <PrMetric label="Merged" value={outcomes?.merged ?? 0} tone="text-forest" />
        <PrMetric label="Closed" value={outcomes?.closed ?? 0} tone="text-oxblood" />
        <PrMetric label="Ready for PR" value={outcomes?.ready_for_pr ?? 0} />
      </div>

      {view === "all" ? (
        <div className="table-wrap mobile-table"><table>
          <thead><tr><th>#</th><th>Title</th><th>Type</th><th>Status</th><th>Score</th><th>Buffer</th></tr></thead>
          <tbody>
            {items.map((p) => (
              <tr key={p.id}>
                <td data-label="Pull request"><Link href={`/prs/${p.id}`} className="underline">{p.upstream_pr_number ?? p.id}</Link></td>
                <td data-label="Title">{p.title}</td>
                <td data-label="Type">{p.type}</td>
                <td data-label="Status">{p.status}</td>
                <td data-label="Score">{p.latest_traction?.traction_score ?? 0}</td>
                <td data-label="Buffer" className="font-mono text-xs">{p.buffer_until ?? "—"}</td>
              </tr>
            ))}
          </tbody>
        </table></div>
      ) : (
        <div className="space-y-6">
          {Object.entries(grouped).map(([repoId, list]) => (
            <div key={repoId}>
              <h3 className="font-serif text-lg mb-2">Repo {repoId}</h3>
              <div className="table-wrap mobile-table"><table>
                <thead><tr><th>#</th><th>Title</th><th>Status</th></tr></thead>
                <tbody>
                  {list.map((p) => (
                    <tr key={p.id}>
                      <td data-label="Pull request"><Link href={`/prs/${p.id}`} className="underline">{p.upstream_pr_number ?? p.id}</Link></td>
                      <td data-label="Title">{p.title}</td>
                      <td data-label="Status">{p.status}</td>
                    </tr>
                  ))}
                </tbody>
              </table></div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

function PrMetric({ label, value, tone = "text-ink" }: { label: string; value: number; tone?: string }) {
  return (
    <div className="min-h-24 border-l border-edge p-4 first:border-l-0">
      <div className="text-xs uppercase text-gray-600">{label}</div>
      <div className={`mt-2 font-mono text-2xl tabular ${tone}`}>{value.toLocaleString()}</div>
    </div>
  );
}
