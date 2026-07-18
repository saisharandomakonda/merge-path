"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, postJson } from "@/lib/api";
import type {
  DiscoveredRepo,
  DiscoveryFilters,
  DiscoveryRefreshResult,
  Page,
} from "@/lib/types";

type StatusTab = "pool" | "promoted" | "skipped";

export default function DiscoveryPage() {
  const qc = useQueryClient();
  const [tab, setTab] = useState<StatusTab>("pool");
  const [error, setError] = useState<string | null>(null);
  const [lastResult, setLastResult] = useState<DiscoveryRefreshResult | null>(null);

  const filtersQ = useQuery({
    queryKey: ["discovery-filters"],
    queryFn: () => api<DiscoveryFilters>("/discovery/filters"),
  });

  const poolQ = useQuery({
    queryKey: ["discovery-pool", tab],
    queryFn: () =>
      api<Page<DiscoveredRepo>>(
        `/discovery/pool?status=${tab}&sort=stars&direction=desc&page_size=100`,
      ),
  });

  const refresh = useMutation({
    mutationFn: () => postJson<DiscoveryRefreshResult>("/discovery/refresh", {}),
    onSuccess: (data) => {
      setError(null);
      setLastResult(data);
      qc.invalidateQueries({ queryKey: ["discovery-pool"] });
      qc.invalidateQueries({ queryKey: ["repos"] });
    },
    onError: (e: any) => {
      const msg = e?.body?.detail?.message || e?.body?.detail?.error || e.message;
      setError(typeof msg === "string" ? msg : "Refresh failed");
    },
  });

  const promote = useMutation({
    mutationFn: (id: number) => postJson(`/discovery/pool/${id}/promote`, {}),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["discovery-pool"] });
      qc.invalidateQueries({ queryKey: ["repos"] });
    },
    onError: (e: any) => {
      const msg = e?.body?.detail?.message || "Promote failed";
      setError(typeof msg === "string" ? msg : "Promote failed");
    },
  });

  const skip = useMutation({
    mutationFn: (id: number) => postJson(`/discovery/pool/${id}/skip`, {}),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["discovery-pool"] }),
  });

  const f = filtersQ.data;
  const items = poolQ.data?.items ?? [];

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-2xl">Discovery</h1>
          <p className="text-sm text-gray-600 mt-1">
            Auto-fetched repositories from GitHub Search. Promotion forks the repo and starts onboarding.
          </p>
        </div>
        <button
          className="btn"
          onClick={() => refresh.mutate()}
          disabled={refresh.isPending}
        >
          {refresh.isPending ? "Searching…" : "Refresh now"}
        </button>
      </div>

      {f && (
        <div className="card text-sm">
          <div className="flex flex-wrap gap-x-6 gap-y-1">
            <span>
              <strong>Languages:</strong> {f.languages.join(", ")}
            </span>
            <span>
              <strong>Stars:</strong> {f.min_stars}–{f.max_stars}
            </span>
            <span>
              <strong>Label:</strong> {f.label ?? "—"}
            </span>
            <span>
              <strong>Pushed within:</strong> {f.pushed_within_days}d
            </span>
            <span>
              <strong>Min total open issues:</strong>{" "}
              {f.min_total_open_issues && f.min_total_open_issues > 0
                ? f.min_total_open_issues
                : "off"}
            </span>
            <span>
              <strong>Active cap:</strong> {f.active_cap}
            </span>
          </div>
          <p className="text-xs text-gray-600 mt-2">
            Edit filters on the <a href="/settings" className="underline">Settings</a> page.
          </p>
        </div>
      )}

      {lastResult && (
        <div className="card text-sm">
          <div className="flex flex-wrap gap-x-6">
            <span>Fetched: <strong>{lastResult.fetched}</strong></span>
            <span>New: <strong>{lastResult.new}</strong></span>
            <span>Updated: <strong>{lastResult.updated}</strong></span>
            <span>Pool total: <strong>{lastResult.pool_total}</strong></span>
            {typeof lastResult.promoted === "number" && (
              <span>Promoted: <strong>{lastResult.promoted}</strong></span>
            )}
            {typeof lastResult.active_count === "number" && (
              <span>Active: <strong>{lastResult.active_count}</strong></span>
            )}
          </div>
          {lastResult.query && (
            <p className="text-xs text-gray-600 mt-2 font-mono break-all">
              {lastResult.query}
            </p>
          )}
        </div>
      )}

      {error && <p className="text-oxblood text-sm">{error}</p>}

      <div className="flex flex-wrap gap-2 text-sm">
        {(["pool", "promoted", "skipped"] as StatusTab[]).map((t) => (
          <button
            key={t}
            onClick={() => setTab(t)}
            className={`min-h-11 px-3 py-1 rounded-sm border ${
              tab === t ? "border-ink bg-ink text-cream" : "border-edge hover:bg-edge/40"
            }`}
          >
            {t}
          </button>
        ))}
      </div>

      {poolQ.isLoading && <p>Loading…</p>}
      {poolQ.isError && <p className="text-oxblood">Failed to load pool</p>}
      {items.length === 0 && !poolQ.isLoading && (
        <div className="card text-sm text-gray-600">
          {tab === "pool"
            ? "No repos in pool. Click Refresh now to fetch from GitHub."
            : `No ${tab} entries.`}
        </div>
      )}

      {items.length > 0 && (
        <div className="table-wrap mobile-table"><table>
          <thead>
            <tr>
              <th>Repo</th>
              <th>Lang</th>
              <th>Stars</th>
              <th>Open issues</th>
              <th>Pushed</th>
              <th>Description</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            {items.map((r) => (
              <tr key={r.id}>
                <td data-label="Repository">
                  <a
                    href={r.upstream_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="underline"
                  >
                    {r.upstream_owner}/{r.upstream_name}
                  </a>
                </td>
                <td data-label="Language">{r.language ?? "—"}</td>
                <td data-label="Stars">{r.stars ?? "—"}</td>
                <td data-label="Open issues">{r.open_issues_count ?? "—"}</td>
                <td data-label="Pushed">{r.pushed_at ? new Date(r.pushed_at).toLocaleDateString() : "—"}</td>
                <td data-label="Description" className="max-w-md truncate" title={r.description ?? ""}>
                  {r.description ?? "—"}
                </td>
                <td data-label="Actions">
                  {tab === "pool" && (
                    <div className="flex gap-2">
                      <button
                        className="btn"
                        onClick={() => promote.mutate(r.id)}
                        disabled={promote.isPending}
                      >
                        Promote
                      </button>
                      <button
                        className="btn secondary"
                        onClick={() => skip.mutate(r.id)}
                        disabled={skip.isPending}
                      >
                        Skip
                      </button>
                    </div>
                  )}
                  {tab === "promoted" && r.promoted_repo_id && (
                    <a href={`/repos/${r.promoted_repo_id}`} className="underline text-sm">
                      view
                    </a>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table></div>
      )}
    </div>
  );
}
