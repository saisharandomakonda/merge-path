"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { api, postJson } from "@/lib/api";
import type { DiscoveryRefreshResult, Page, Repo } from "@/lib/types";

export default function ReposPage() {
  const [open, setOpen] = useState(false);
  const [refreshNote, setRefreshNote] = useState<string | null>(null);
  const qc = useQueryClient();
  const repos = useQuery({
    queryKey: ["repos"],
    queryFn: () => api<Page<Repo>>("/repos?page=1&page_size=100"),
  });

  const refresh = useMutation({
    mutationFn: () => postJson<DiscoveryRefreshResult>("/discovery/refresh", {}),
    onSuccess: (data) => {
      const promoted = data.promoted ?? 0;
      const fetched = data.fetched ?? 0;
      setRefreshNote(`Fetched ${fetched} · promoted ${promoted}`);
      qc.invalidateQueries({ queryKey: ["repos"] });
      qc.invalidateQueries({ queryKey: ["discovery-pool"] });
    },
    onError: (e: any) => {
      const msg = e?.body?.detail?.message || "Discovery refresh failed";
      setRefreshNote(typeof msg === "string" ? msg : "Discovery refresh failed");
    },
  });

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl">Repositories</h1>
        <div className="flex w-full flex-wrap gap-2 sm:w-auto">
          <button
            className="btn secondary"
            onClick={() => refresh.mutate()}
            disabled={refresh.isPending}
            title="Search GitHub for new candidates and auto-promote up to the active cap"
          >
            {refresh.isPending ? "Searching…" : "Auto-fetch from GitHub"}
          </button>
          <button className="btn" onClick={() => setOpen(true)}>Add repo</button>
        </div>
      </div>

      {refreshNote && (
        <p className="text-sm text-gray-600">{refreshNote}</p>
      )}

      {repos.isLoading && <p>Loading…</p>}
      {repos.isError && <p className="text-oxblood">Failed to load</p>}
      {repos.data?.items.length === 0 && (
        <div className="card text-sm text-gray-600">No repositories yet — click <strong>Add repo</strong>.</div>
      )}

      {repos.data && repos.data.items.length > 0 && (
        <div className="table-wrap mobile-table"><table>
          <thead>
            <tr>
              <th>Repo</th><th>Lang</th><th>Stars</th><th>Health</th>
              <th>Phase</th><th>Open PRs</th><th>Merged</th><th>Merge rate</th><th>Paused</th>
            </tr>
          </thead>
          <tbody>
            {repos.data.items.map((r) => (
              <tr key={r.id}>
                <td data-label="Repository">
                  <Link href={`/repos/${r.id}`} className="underline">
                    {r.upstream.owner}/{r.upstream.name}
                  </Link>
                </td>
                <td data-label="Language">{r.language ?? "—"}</td>
                <td data-label="Stars">{r.stars ?? "—"}</td>
                <td data-label="Health">
                  {r.health_score == null ? "—" : (
                    <span className={`badge ${r.health_verdict === "alive" ? "green" : r.health_verdict === "stale" ? "red" : "gray"}`}>
                      {r.health_score} · {r.health_verdict}
                    </span>
                  )}
                </td>
                <td data-label="Phase">{r.current_phase}</td>
                <td data-label="Open PRs">{r.open_pr_count ?? 0}</td>
                <td data-label="Merged">{r.merged_pr_count ?? 0}</td>
                <td data-label="Merge rate">{r.merge_rate == null ? "—" : `${(r.merge_rate * 100).toFixed(0)}%`}</td>
                <td data-label="Paused">{r.paused ? <span className="badge red">paused</span> : ""}</td>
              </tr>
            ))}
          </tbody>
        </table></div>
      )}

      {open && <AddRepoModal onClose={() => setOpen(false)} />}
    </div>
  );
}

function AddRepoModal({ onClose }: { onClose: () => void }) {
  const [upstream, setUpstream] = useState("");
  const [fork, setFork] = useState("");
  const [error, setError] = useState<string | null>(null);
  const qc = useQueryClient();
  const m = useMutation({
    mutationFn: () => postJson<Repo>("/repos", { upstream_url: upstream, fork_url: fork }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["repos"] });
      onClose();
    },
    onError: (e: any) => {
      const msg = e?.body?.detail?.message || e?.body?.detail?.error || e.message;
      setError(typeof msg === "string" ? msg : "Failed");
    },
  });

  return (
    <div className="fixed inset-0 z-[90] flex items-center justify-center bg-black/70 p-4 safe-modal" onClick={onClose}>
      <div className="card max-h-[88dvh] w-full max-w-[440px] overflow-y-auto" onClick={(e) => e.stopPropagation()}>
        <h2 className="font-serif text-xl mb-4">Add repository</h2>
        <p className="text-xs text-gray-600 mb-4">
          Enter both URLs. The agent verifies your fork is a fork of the upstream.
        </p>
        <label className="text-xs uppercase text-gray-600">Upstream URL</label>
        <input className="input mb-3" placeholder="https://github.com/owner/repo"
               value={upstream} onChange={(e) => setUpstream(e.target.value)} />
        <label className="text-xs uppercase text-gray-600">Your fork URL</label>
        <input className="input mb-3" placeholder="https://github.com/yourname/repo"
               value={fork} onChange={(e) => setFork(e.target.value)} />
        {error && <div className="text-oxblood text-sm mb-3">{error}</div>}
        <div className="flex justify-end gap-2 mt-2">
          <button className="btn secondary" onClick={onClose}>Cancel</button>
          <button className="btn" onClick={() => m.mutate()} disabled={m.isPending || !upstream || !fork}>
            {m.isPending ? "Adding…" : "Add"}
          </button>
        </div>
      </div>
    </div>
  );
}
