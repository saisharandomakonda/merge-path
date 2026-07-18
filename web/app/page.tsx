"use client";

import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { Cell, Pie, PieChart, ResponsiveContainer, Tooltip } from "recharts";
import Link from "next/link";
import type { OperationsHealth } from "@/lib/types";

type Overview = {
  total_repos: number;
  active_repos: number;
  total_prs: number;
  open_prs: number;
  merged_prs: number;
  closed_prs: number;
  merge_rate: number;
  verdict_distribution: Record<string, number>;
};

type Funnel = {
  issues_detected: number;
  issues_eligible: number;
  issues_reproduced: number;
  issues_fixed: number;
  prs_opened: number;
  prs_merged: number;
};

const COLORS = { green: "#5EE28B", yellow: "#FBBF24", red: "#FB7185", blacklist: "#8F9AA9" };

export default function Dashboard() {
  const operations = useQuery({
    queryKey: ["operations-health"],
    queryFn: () => api<OperationsHealth>("/operations/health"),
    refetchInterval: 30_000,
  });
  const overview = useQuery({ queryKey: ["overview"], queryFn: () => api<Overview>("/metrics/overview") });
  const funnel = useQuery({ queryKey: ["funnel"], queryFn: () => api<Funnel>("/metrics/funnel") });
  const recent = useQuery({
    queryKey: ["activity-recent"],
    queryFn: () => api<{ items: { id: number; kind: string; status: string; stage: string | null; started_at: string | null }[] }>("/activity?page=1&page_size=10"),
  });

  if (overview.isLoading || !overview.data) return <p>Loading...</p>;
  if (overview.isError) return <p className="text-oxblood">Failed to load.</p>;
  const o = overview.data;
  const pieData = Object.entries(o.verdict_distribution ?? {}).map(([k, v]) => ({ name: k, value: v }));

  return (
    <div className="space-y-8">
      <h1 className="text-2xl">Operations</h1>

      <OperationsPanel
        data={operations.data}
        loading={operations.isLoading}
        failed={operations.isError}
      />

      <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
        <Stat label="Total repos" value={o.total_repos} />
        <Stat label="Active repos" value={o.active_repos} />
        <Stat label="Open PRs" value={o.open_prs} />
        <Stat label="Merge rate" value={o.merge_rate ? `${(o.merge_rate * 100).toFixed(0)}%` : "-"} />
      </div>

      <section className="grid grid-cols-1 md:grid-cols-2 gap-6">
        <div className="card">
          <h3 className="font-serif text-lg mb-4">Verdict distribution</h3>
          {pieData.every((d) => d.value === 0) ? (
            <p className="text-sm text-gray-500">
              No repository health verdicts have been recorded yet.
            </p>
          ) : (
            <div style={{ height: 220 }}>
              <ResponsiveContainer>
                <PieChart>
                  <Pie data={pieData} dataKey="value" outerRadius={80} label>
                    {pieData.map((entry) => (
                      <Cell key={entry.name} fill={COLORS[entry.name as keyof typeof COLORS] || "#888"} />
                    ))}
                  </Pie>
                  <Tooltip />
                </PieChart>
              </ResponsiveContainer>
            </div>
          )}
        </div>

        <div className="card">
          <h3 className="font-serif text-lg mb-4">Funnel</h3>
          {funnel.data ? (
            <ul className="text-sm space-y-1 font-mono">
              <li>issues detected: {funnel.data.issues_detected}</li>
              <li>issues eligible: {funnel.data.issues_eligible}</li>
              <li>issues reproduced: {funnel.data.issues_reproduced}</li>
              <li>issues fixed: {funnel.data.issues_fixed}</li>
              <li>PRs opened: {funnel.data.prs_opened}</li>
              <li>PRs merged: {funnel.data.prs_merged}</li>
            </ul>
          ) : (
            <p>—</p>
          )}
        </div>
      </section>

      <section className="card">
        <div className="flex items-center justify-between mb-4">
          <h3 className="font-serif text-lg">Recent activity</h3>
          <Link href="/activity" className="text-sm underline">View all</Link>
        </div>
        {recent.data && recent.data.items.length ? (
          <div className="table-wrap mobile-table">
          <table>
            <thead>
              <tr><th>ID</th><th>Kind</th><th>Stage</th><th>Status</th><th>Started</th></tr>
            </thead>
            <tbody>
              {recent.data.items.map((r) => (
                <tr key={r.id}>
                  <td data-label="Run"><Link href={`/runs/${r.id}`} className="underline">{r.id}</Link></td>
                  <td data-label="Kind">{r.kind}</td>
                  <td data-label="Stage" className="font-mono text-xs">{r.stage ?? "-"}</td>
                  <td data-label="Status"><StatusBadge status={r.status} /></td>
                  <td data-label="Started" className="font-mono text-xs">{r.started_at ?? "-"}</td>
                </tr>
              ))}
            </tbody>
          </table>
          </div>
        ) : (
          <p className="text-sm text-gray-500">No runs yet. Add a repo to begin.</p>
        )}
      </section>
    </div>
  );
}

function OperationsPanel({
  data,
  loading,
  failed,
}: {
  data?: OperationsHealth;
  loading: boolean;
  failed: boolean;
}) {
  if (loading) {
    return <section className="card text-sm">Checking worker and scheduler status...</section>;
  }
  if (failed || !data) {
    return <section className="card text-sm text-oxblood">Operational status is unavailable.</section>;
  }

  const badge = data.status === "healthy" ? "green" : data.status === "critical" ? "red" : "navy";
  const sweep = data.engagement.last_sweep?.result;
  const blockers = Object.entries(sweep?.blocked_reasons ?? {})
    .sort((a, b) => b[1] - a[1])
    .slice(0, 3);

  return (
    <section className="card">
      <div className="flex flex-wrap items-start justify-between gap-3 mb-4">
        <div>
          <div className="flex items-center gap-2">
            <h2 className="font-serif text-lg">System status</h2>
            <span className={`badge ${badge}`}>{data.status}</span>
          </div>
          <p className="text-sm text-gray-600 mt-1">{data.summary}</p>
        </div>
        <span className="font-mono text-xs text-gray-500">
          worker {data.worker.age_seconds == null ? "unknown" : `${data.worker.age_seconds}s ago`}
        </span>
      </div>

      <div className="grid grid-cols-2 md:grid-cols-5 gap-x-6 gap-y-3 text-sm">
        <Metric label="Working repos" value={`${data.repositories.unpaused}/${data.repositories.target}`} />
        <Metric label="Ready repos" value={data.repositories.ready} />
        <Metric label="Candidate pool" value={data.repositories.discovery_pool} />
        <Metric label="Usable issues" value={data.engagement.usable_candidates} />
        <Metric label="Comments 24h" value={data.engagement.comments_last_24h} />
      </div>

      {data.reasons.length > 0 && (
        <ul className="mt-4 border-t border-edge pt-3 text-sm space-y-1">
          {data.reasons.map((reason) => <li key={reason}>{reason}</li>)}
        </ul>
      )}

      {data.engagement.usable_candidates === 0 && (
        <div className="mt-4 flex flex-col gap-3 border-l-2 border-amber bg-amber/5 px-4 py-3 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <p className="font-mono text-xs uppercase text-amber">Recovery path</p>
            <p className="mt-1 text-sm text-gray-600">
              {data.engagement.paused_candidates > 0
                ? `${data.engagement.paused_candidates} eligible candidates belong to paused repositories. Refill the working pool with unpaused repositories before the next sweep.`
                : "Refresh discovery or rescan working repositories to refill eligible candidates."}
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            <Link href="/discovery" className="btn secondary whitespace-nowrap">Review discovery</Link>
            <Link href="/repos" className="btn secondary whitespace-nowrap">Review repositories</Link>
          </div>
        </div>
      )}

      <div className="mt-4 border-t border-edge pt-3 flex flex-wrap gap-x-6 gap-y-1 text-xs text-gray-600">
        <span>Active runs: {data.pipeline.active}</span>
        <span>Last sweep: checked {sweep?.checked ?? 0}, queued {sweep?.queued ?? 0}</span>
        {blockers.length > 0 && (
          <span>Top blockers: {blockers.map(([key, count]) => `${key} (${count})`).join(", ")}</span>
        )}
        {data.engagement.latest_comment?.posted_url && (
          <a
            href={data.engagement.latest_comment.posted_url}
            target="_blank"
            rel="noreferrer"
            className="underline text-navy"
          >
            Latest GitHub comment
          </a>
        )}
      </div>
    </section>
  );
}

function Metric({ label, value }: { label: string; value: number | string }) {
  return (
    <div>
      <div className="text-xs uppercase text-gray-500">{label}</div>
      <div className="font-mono text-lg mt-1">{value}</div>
    </div>
  );
}

function Stat({ label, value }: { label: string; value: number | string }) {
  return (
    <div className="card">
      <div className="text-xs uppercase text-gray-500">{label}</div>
      <div className="text-2xl font-serif mt-1">{value}</div>
    </div>
  );
}

function StatusBadge({ status }: { status: string }) {
  const cls =
    status === "succeeded" ? "green" :
    status === "running" || status === "pending" ? "navy" :
    status === "failed" || status === "abandoned" || status === "cancelled" ? "red" : "gray";
  return <span className={`badge ${cls}`}>{status}</span>;
}
