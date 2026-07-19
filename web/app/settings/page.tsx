"use client";

import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, putJson } from "@/lib/api";
import type { DiscoveryFilters, SettingsOut } from "@/lib/types";

const ALL_LANGS = ["python", "javascript", "typescript", "go", "rust"] as const;

export default function SettingsPage() {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["settings"], queryFn: () => api<SettingsOut>("/settings") });
  const [pat, setPat] = useState("");
  const [bm, setBm] = useState("");
  const [pauseAll, setPauseAll] = useState<boolean | null>(null);
  const [autoEngage, setAutoEngage] = useState<boolean | null>(null);
  const [perRepoCap, setPerRepoCap] = useState("");
  const [globalCap, setGlobalCap] = useState("");
  const [commentInterval, setCommentInterval] = useState("");
  const [outstandingWindow, setOutstandingWindow] = useState("");

  const savePat = useMutation({
    mutationFn: () => putJson("/settings/pat", { github_pat: pat }),
    onSuccess: () => {
      setPat("");
      qc.invalidateQueries({ queryKey: ["settings"] });
    },
  });
  const saveSettings = useMutation({
    mutationFn: () => {
      const body: any = {};
      if (bm) body.buffer_multiplier = Number(bm);
      if (pauseAll !== null) body.pause_all = pauseAll;
      if (autoEngage !== null) body.auto_engage_after_onboarding = autoEngage;
      if (perRepoCap) body.max_outstanding_comments_per_repo = Number(perRepoCap);
      if (globalCap) body.max_outstanding_comments_global = Number(globalCap);
      if (commentInterval) body.comment_global_min_interval_minutes = Number(commentInterval);
      if (outstandingWindow) body.outstanding_comment_window_hours = Number(outstandingWindow);
      return putJson("/settings", body);
    },
    onSuccess: () => qc.invalidateQueries({ queryKey: ["settings"] }),
  });

  if (q.isLoading) return <p>Loading…</p>;
  if (!q.data) return <p>Failed to load settings.</p>;
  const s = q.data;

  return (
    <div className="space-y-6 max-w-2xl">
      <h1 className="text-2xl">Settings</h1>

      <OperatingModeCard current={s.operating_mode} />

      <div className="card">
        <h3 className="font-serif text-lg mb-1">External write safety</h3>
        <p className="text-sm mb-2">
          GitHub mutations: {" "}
          <span className={`badge ${s.github_writes_enabled ? "red" : "green"}`}>
            {s.github_writes_enabled ? "enabled" : "blocked"}
          </span>
        </p>
        <p className="text-xs text-gray-600">
          This environment-only kill switch cannot be changed from the dashboard.
          Local evidence, patching, tests, replay, and shadow decisions continue while
          comments, forks, PRs, and branch pushes remain blocked.
        </p>
      </div>

      <div className="card">
        <h3 className="font-serif text-lg mb-3">GitHub PAT</h3>
        <p className="text-sm mb-2">
          PAT is set: <span className="badge gray">{s.github_pat_set ? "yes" : "no"}</span>{" "}
          {s.github_username && <>· user: <strong>{s.github_username}</strong></>}
        </p>
        <input className="input mb-3" placeholder="ghp_..." value={pat} onChange={(e) => setPat(e.target.value)} />
        <button className="btn" onClick={() => savePat.mutate()} disabled={!pat || savePat.isPending}>
          {savePat.isPending ? "Saving…" : "Save PAT"}
        </button>
        {savePat.isError && <p className="text-oxblood text-sm mt-2">Failed to save PAT.</p>}
      </div>

      <div className="card">
        <h3 className="font-serif text-lg mb-3">Pipeline tuning</h3>
        <p className="text-sm">Buffer multiplier: {s.buffer_multiplier}</p>
        <input className="input mb-3" placeholder="2.0" value={bm} onChange={(e) => setBm(e.target.value)} />
        <p className="text-sm">Max concurrent runs: {s.max_concurrent_runs}</p>
        <p className="text-sm">Min health score: {s.min_health_score}</p>
        <label className="text-sm flex items-center gap-2 mt-2">
          <input type="checkbox" checked={pauseAll ?? s.pause_all}
                 onChange={(e) => setPauseAll(e.target.checked)} />
          Pause all
        </label>
        <button className="btn mt-3" onClick={() => saveSettings.mutate()}>Save</button>
      </div>

      <div className="card">
        <h3 className="font-serif text-lg mb-1">Legacy comment pipeline</h3>
        <p className="text-xs text-gray-600 mb-3">
          Retained for historical replay during migration. It cannot publish while
          external writes are blocked.
        </p>
        <label className="text-sm flex items-center gap-2 mb-3">
          <input
            type="checkbox"
            checked={autoEngage ?? s.auto_engage_after_onboarding}
            onChange={(e) => setAutoEngage(e.target.checked)}
          />
          Auto-engage after onboarding
        </label>
        <div className="grid grid-cols-1 sm:grid-cols-4 gap-3">
          <div>
            <label className="text-xs uppercase text-gray-600">Per repo outstanding</label>
            <input
              type="number"
              className="input"
              placeholder={String(s.max_outstanding_comments_per_repo)}
              value={perRepoCap}
              onChange={(e) => setPerRepoCap(e.target.value)}
            />
          </div>
          <div>
            <label className="text-xs uppercase text-gray-600">Global outstanding</label>
            <input
              type="number"
              className="input"
              placeholder={String(s.max_outstanding_comments_global)}
              value={globalCap}
              onChange={(e) => setGlobalCap(e.target.value)}
            />
          </div>
          <div>
            <label className="text-xs uppercase text-gray-600">Global interval min</label>
            <input
              type="number"
              className="input"
              placeholder={String(s.comment_global_min_interval_minutes)}
              value={commentInterval}
              onChange={(e) => setCommentInterval(e.target.value)}
            />
          </div>
          <div>
            <label className="text-xs uppercase text-gray-600">Outstanding window hr</label>
            <input
              type="number"
              className="input"
              placeholder={String(s.outstanding_comment_window_hours)}
              value={outstandingWindow}
              onChange={(e) => setOutstandingWindow(e.target.value)}
            />
          </div>
        </div>
        <div className="flex flex-wrap gap-x-4 gap-y-1 text-sm mt-3">
          <span>Per repo: <strong>{s.max_outstanding_comments_per_repo}</strong></span>
          <span>Global: <strong>{s.max_outstanding_comments_global}</strong></span>
          <span>Interval: <strong>{s.comment_global_min_interval_minutes}m</strong></span>
          <span>Window: <strong>{s.outstanding_comment_window_hours}h</strong></span>
        </div>
        <button className="btn mt-3" onClick={() => saveSettings.mutate()} disabled={saveSettings.isPending}>
          {saveSettings.isPending ? "Saving..." : "Save cadence"}
        </button>
      </div>

      <div className="card">
        <h3 className="font-serif text-lg mb-3">Codex</h3>
        <p className="text-sm">Binary: <span className="font-mono">{s.codex_binary}</span></p>
        <p className="text-sm">Healthy: <span className={`badge ${s.codex_healthy ? "green" : "red"}`}>{s.codex_healthy ? "yes" : "no"}</span></p>
      </div>

      <DiscoveryFiltersCard />
    </div>
  );
}

function DiscoveryFiltersCard() {
  const qc = useQueryClient();
  const [draft, setDraft] = useState<DiscoveryFilters | null>(null);
  const [error, setError] = useState<string | null>(null);

  const q = useQuery({
    queryKey: ["discovery-filters"],
    queryFn: () => api<DiscoveryFilters>("/discovery/filters"),
  });

  useEffect(() => {
    if (q.data && draft === null) setDraft(q.data);
  }, [q.data, draft]);

  const save = useMutation({
    mutationFn: (body: DiscoveryFilters) => putJson<DiscoveryFilters>("/discovery/filters", body),
    onSuccess: (data) => {
      setError(null);
      setDraft(data);
      qc.invalidateQueries({ queryKey: ["discovery-filters"] });
    },
    onError: (e: any) => {
      const msg = e?.body?.detail?.message || e?.body?.detail?.error || "Save failed";
      setError(typeof msg === "string" ? msg : "Save failed");
    },
  });

  if (q.isLoading || !draft) {
    return (
      <div className="card">
        <h3 className="font-serif text-lg mb-3">Discovery filters</h3>
        <p className="text-sm">Loading…</p>
      </div>
    );
  }

  const toggleLang = (lang: string) => {
    const has = draft.languages.includes(lang);
    setDraft({
      ...draft,
      languages: has ? draft.languages.filter((l) => l !== lang) : [...draft.languages, lang],
    });
  };

  return (
    <div className="card">
      <h3 className="font-serif text-lg mb-1">Discovery filters</h3>
      <p className="text-xs text-gray-600 mb-3">
        Used by the daily auto-fetch and the Refresh button on the Discovery page.
      </p>

      <label className="text-xs uppercase text-gray-600">Languages</label>
      <div className="flex flex-wrap gap-2 mb-3 mt-1">
        {ALL_LANGS.map((lang) => {
          const on = draft.languages.includes(lang);
          return (
            <button
              key={lang}
              type="button"
              onClick={() => toggleLang(lang)}
              className={`px-2 py-1 text-xs rounded-sm border ${
                on ? "border-ink bg-ink text-cream" : "border-edge hover:bg-edge/40"
              }`}
            >
              {lang}
            </button>
          );
        })}
      </div>

      <div className="grid grid-cols-2 gap-3 mb-3">
        <div>
          <label className="text-xs uppercase text-gray-600">Min stars</label>
          <input
            type="number"
            className="input"
            value={draft.min_stars}
            onChange={(e) => setDraft({ ...draft, min_stars: Number(e.target.value) })}
          />
        </div>
        <div>
          <label className="text-xs uppercase text-gray-600">Max stars</label>
          <input
            type="number"
            className="input"
            value={draft.max_stars}
            onChange={(e) => setDraft({ ...draft, max_stars: Number(e.target.value) })}
          />
        </div>
        <div>
          <label className="text-xs uppercase text-gray-600">Label</label>
          <input
            className="input"
            placeholder="good first issue"
            value={draft.label ?? ""}
            onChange={(e) => setDraft({ ...draft, label: e.target.value || null })}
          />
        </div>
        <div>
          <label className="text-xs uppercase text-gray-600">Pushed within (days)</label>
          <input
            type="number"
            className="input"
            value={draft.pushed_within_days}
            onChange={(e) => setDraft({ ...draft, pushed_within_days: Number(e.target.value) })}
          />
        </div>
        <div>
          <label className="text-xs uppercase text-gray-600">Per-run limit</label>
          <input
            type="number"
            className="input"
            value={draft.per_run_limit}
            onChange={(e) => setDraft({ ...draft, per_run_limit: Number(e.target.value) })}
          />
        </div>
        <div>
          <label className="text-xs uppercase text-gray-600">Active cap</label>
          <input
            type="number"
            className="input"
            value={draft.active_cap}
            onChange={(e) => setDraft({ ...draft, active_cap: Number(e.target.value) })}
          />
        </div>
        <div className="col-span-2">
          <label className="text-xs uppercase text-gray-600">
            Min total open issues
          </label>
          <input
            type="number"
            className="input"
            value={draft.min_total_open_issues ?? 0}
            onChange={(e) => setDraft({ ...draft, min_total_open_issues: Number(e.target.value) })}
          />
          <p className="text-xs text-gray-600 mt-1">
            Repo must have at least this many open issues (active + closed-eligible).
            Bigger pool = higher chance of finding a reproducible bug. <strong>0 disables.</strong>
          </p>
        </div>
      </div>

      {error && <p className="text-oxblood text-sm mb-2">{error}</p>}

      <button
        className="btn"
        onClick={() => save.mutate(draft)}
        disabled={save.isPending || draft.languages.length === 0}
      >
        {save.isPending ? "Saving…" : "Save filters"}
      </button>
    </div>
  );
}


function OperatingModeCard({ current }: { current?: string }) {
  const qc = useQueryClient();
  const [err, setErr] = useState<string | null>(null);
  const mode = current ?? "commenting";
  const set = useMutation({
    mutationFn: (m: "commenting" | "dev") => putJson("/settings", { operating_mode: m }),
    onSuccess: () => {
      setErr(null);
      qc.invalidateQueries({ queryKey: ["settings"] });
    },
    onError: (e: any) => {
      setErr(e?.body?.detail?.message || "Could not switch mode");
    },
  });

  const isCommenting = mode === "commenting";
  return (
    <div className="card">
      <h3 className="font-serif text-lg mb-1">Operating mode</h3>
      <p className="text-xs text-gray-600 mb-4">
        Legacy pipeline selector used during migration. <strong>Commenting</strong> schedules
        the historical engagement path; <strong>Dev</strong> allows local fix stages. Neither
        mode bypasses the environment-only external-write switch.
      </p>
      <div className="flex gap-2">
        <button
          type="button"
          onClick={() => set.mutate("commenting")}
          disabled={set.isPending || isCommenting}
          className={`px-3 py-2 rounded-sm border text-sm ${
            isCommenting
              ? "border-forest bg-forest/10 text-forest"
              : "border-edge hover:bg-edge/40"
          }`}
        >
          Commenting mode {isCommenting && "·"} {isCommenting && <span className="ml-1">active</span>}
        </button>
        <button
          type="button"
          onClick={() => set.mutate("dev")}
          disabled={set.isPending || !isCommenting}
          className={`px-3 py-2 rounded-sm border text-sm ${
            !isCommenting
              ? "border-oxblood bg-oxblood/10 text-oxblood"
              : "border-edge hover:bg-edge/40"
          }`}
        >
          Dev mode {!isCommenting && "·"} {!isCommenting && <span className="ml-1">active</span>}
        </button>
      </div>
      {err && <p className="text-oxblood text-sm mt-2">{err}</p>}
    </div>
  );
}
