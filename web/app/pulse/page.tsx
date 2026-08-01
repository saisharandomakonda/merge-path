"use client";

import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { api } from "@/lib/api";
import type { PulseSummary, PulseWindow } from "@/lib/types";

const DEFAULT_WINDOW = "24h";

function Tile({
  label,
  value,
  tone,
}: {
  label: string;
  value: number;
  tone?: "good" | "warn" | "bad";
}) {
  const toneClass =
    tone === "good"
      ? "text-forest"
      : tone === "warn"
        ? "text-amber"
        : tone === "bad"
          ? "text-oxblood"
          : "text-ink";
  return (
    <div className="min-w-0 rounded-md border border-edge bg-surface px-3 py-3">
      <div className={`font-mono text-3xl leading-none tabular ${toneClass}`}>{value}</div>
      <div className="mt-2 text-[11px] uppercase leading-tight tracking-wide text-gray-500">
        {label}
      </div>
    </div>
  );
}

function SectionHeading({ children }: { children: React.ReactNode }) {
  return (
    <h2 className="mb-2 font-serif text-base text-ink">{children}</h2>
  );
}

export default function PulseSummaryPage() {
  const [windowKey, setWindowKey] = useState(DEFAULT_WINDOW);

  const query = useQuery({
    queryKey: ["pulse", "summary"],
    queryFn: () => api<PulseSummary>("/pulse/summary"),
    refetchInterval: 30_000,
  });

  if (query.isLoading) {
    return <p className="text-sm text-gray-600">Loading…</p>;
  }

  if (query.isError || !query.data) {
    return (
      <div className="space-y-3" role="alert">
        <p className="text-sm text-oxblood">The pulse summary could not be loaded.</p>
        <button className="btn secondary" onClick={() => query.refetch()}>
          Retry
        </button>
      </div>
    );
  }

  const summary = query.data;
  const windows = summary.windows ?? [];

  if (windows.length === 0) {
    return (
      <div className="card text-sm text-gray-600">
        No activity windows reported yet. Once the agent starts working, the numbers
        appear here.
      </div>
    );
  }

  const current: PulseWindow =
    windows.find((w) => w.key === windowKey) ?? windows[0];
  const troubleTotal =
    current.negative_signals + current.comments_removed + current.actions_failed;

  return (
    <div className="space-y-6">
      <div
        role="tablist"
        aria-label="Time window"
        className="grid gap-1 rounded-md border border-edge bg-surface p-1"
        style={{ gridTemplateColumns: `repeat(${windows.length}, minmax(0, 1fr))` }}
      >
        {windows.map((w) => {
          const active = w.key === current.key;
          return (
            <button
              key={w.key}
              type="button"
              role="tab"
              aria-selected={active}
              title={w.label}
              onClick={() => setWindowKey(w.key)}
              className={`flex min-h-11 items-center justify-center rounded-sm px-2 text-sm transition-colors ${
                active ? "bg-ink font-medium text-cream" : "text-gray-600"
              }`}
            >
              {w.key}
            </button>
          );
        })}
      </div>

      <section aria-label="Work shipped">
        <SectionHeading>{current.label}</SectionHeading>
        <div className="grid grid-cols-3 gap-2">
          <Tile
            label="Comments posted"
            value={current.comments_posted}
            tone={current.comments_posted > 0 ? "good" : undefined}
          />
          <Tile
            label="PRs raised"
            value={current.prs_opened}
            tone={current.prs_opened > 0 ? "good" : undefined}
          />
          <Tile
            label="PRs merged"
            value={current.prs_merged}
            tone={current.prs_merged > 0 ? "good" : undefined}
          />
        </div>
      </section>

      <section aria-label="Responses to our work">
        <SectionHeading>Responses to our work</SectionHeading>
        <div className="grid grid-cols-3 gap-2">
          <Tile label="Replies" value={current.replies_received} />
          <Tile label="Mentions" value={current.mentions} />
          <Tile label="Reviews" value={current.reviews_received} />
        </div>
      </section>

      <section aria-label="Blocked or flagged activity">
        <SectionHeading>Trouble</SectionHeading>
        {troubleTotal === 0 ? (
          <p className="rounded-md border border-forest/40 bg-forest/10 px-3 py-3 text-sm text-forest">
            No blocked or flagged activity
          </p>
        ) : (
          <div className="grid grid-cols-3 gap-2">
            <Tile
              label="Negative signals"
              value={current.negative_signals}
              tone={current.negative_signals > 0 ? "bad" : undefined}
            />
            <Tile
              label="Comments removed"
              value={current.comments_removed}
              tone={current.comments_removed > 0 ? "bad" : undefined}
            />
            <Tile
              label="Failed actions"
              value={current.actions_failed}
              tone={current.actions_failed > 0 ? "warn" : undefined}
            />
          </div>
        )}
      </section>

      {summary.health && summary.health.verdict !== "unknown" && (
        <section
          aria-label="Self-check"
          className={`rounded-md border px-3 py-3 ${
            summary.health.verdict === "healthy"
              ? "border-forest/40 bg-forest/10"
              : summary.health.verdict === "recovering"
                ? "border-amber/50 bg-amber/10"
                : "border-oxblood/50 bg-oxblood/10"
          }`}
        >
          <div className="text-[11px] uppercase tracking-wide text-gray-500">
            Hourly self-check
          </div>
          <p className="mt-1 text-sm text-ink">
            {summary.health.verdict === "healthy"
              ? "Working normally — output in the last hour."
              : summary.health.verdict === "recovering"
                ? `Stall detected at "${summary.health.first_broken_link}" — repairing.`
                : `Stalled at "${summary.health.first_broken_link}" — no automatic fix available.`}
          </p>
          {summary.health.actions_taken.length > 0 && (
            <ul className="mt-2 space-y-0.5 text-[12px] text-gray-600">
              {summary.health.actions_taken.map((action) => (
                <li key={action}>· {action}</li>
              ))}
            </ul>
          )}
        </section>
      )}

      <section
        aria-label="Working pool"
        className="rounded-md border border-edge bg-surface px-3 py-3"
      >
        <div className="text-[11px] uppercase tracking-wide text-gray-500">Working pool</div>
        <dl className="mt-2 grid grid-cols-3 gap-2 text-center">
          <div>
            <dd className="font-mono text-lg text-forest tabular">{summary.pool.repos_active}</dd>
            <dt className="mt-1 text-[11px] text-gray-600">repos working</dt>
          </div>
          <div>
            <dd className="font-mono text-lg text-ink tabular">{summary.pool.issues_indexed}</dd>
            <dt className="mt-1 text-[11px] text-gray-600">issues indexed</dt>
          </div>
          <div>
            <dd className="font-mono text-lg text-ink tabular">{summary.pool.prs_open}</dd>
            <dt className="mt-1 text-[11px] text-gray-600">PRs open</dt>
          </div>
        </dl>
        <dl className="mt-2 grid grid-cols-2 gap-2 border-t border-edge/60 pt-2 text-center">
          <div>
            <dd className="font-mono text-lg text-gray-500 tabular">{summary.pool.repos_resting}</dd>
            <dt className="mt-1 text-[11px] text-gray-600">resting (out of issues)</dt>
          </div>
          <div>
            <dd className="font-mono text-lg text-ink tabular">
              {summary.pool.candidates_waiting}
            </dd>
            <dt className="mt-1 text-[11px] text-gray-600">queued to join</dt>
          </div>
        </dl>
      </section>

      <p className="text-[11px] text-gray-600">
        Updated {new Date(summary.generated_at).toLocaleTimeString()}
      </p>
    </div>
  );
}
