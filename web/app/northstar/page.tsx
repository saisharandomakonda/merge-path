"use client";

import { useQuery } from "@tanstack/react-query";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import { api } from "@/lib/api";

type FunnelRow = { stage: string; count: number };

type NorthstarMetrics = {
  generated_at: string;
  north_star: {
    target: string;
    prs_opened: number;
    prs_merged: number;
    merge_rate: number;
    runs_last_7d: number;
  };
  funnel: FunnelRow[];
  reviewers: Record<string, Record<string, number>>;
  promises: Record<string, number>;
  runs: { by_status: Record<string, number>; dead_lettered: number };
  public_actions: Record<string, number>;
  learning: { shadow_policies: number };
  corpus: {
    counts: { good: number; neutral: number; bad: number };
    good_rate: number;
    conversion_rate: number;
    total: number;
  };
  pool: { repos_active: number; evidence_bundles: number };
};

const FUNNEL_COLORS = [
  "#76A9FA",
  "#76A9FA",
  "#8B9DFF",
  "#A78BFA",
  "#C084FC",
  "#F0ABFC",
  "#5EE28B",
  "#5EE28B",
];

function Stat({
  label,
  value,
  tone,
  hint,
}: {
  label: string;
  value: string | number;
  tone?: "good" | "warn" | "bad";
  hint?: string;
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
    <div className="rounded-md border border-edge bg-surface p-4">
      <div className="text-xs uppercase tracking-wide text-gray-500">{label}</div>
      <div className={`mt-1 font-mono text-2xl ${toneClass}`}>{value}</div>
      {hint ? <div className="mt-1 text-xs text-gray-600">{hint}</div> : null}
    </div>
  );
}

function CountTable({
  title,
  rows,
  toneFor,
}: {
  title: string;
  rows: [string, number][];
  toneFor?: (key: string) => string;
}) {
  return (
    <section
      aria-label={title}
      className="rounded-md border border-edge bg-surface p-4"
    >
      <h2 className="mb-3 font-serif text-lg">{title}</h2>
      {rows.length === 0 ? (
        <p className="text-sm text-gray-600">Nothing recorded yet.</p>
      ) : (
        <table className="w-full text-sm">
          <tbody>
            {rows.map(([key, count]) => (
              <tr key={key} className="border-t border-edge/60">
                <td className="py-1.5 pr-2 text-gray-600">{key.replace(/_/g, " ")}</td>
                <td
                  className={`py-1.5 text-right font-mono ${toneFor ? toneFor(key) : "text-ink"}`}
                >
                  {count}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}

export default function NorthStarPage() {
  const query = useQuery({
    queryKey: ["northstar"],
    queryFn: () => api<NorthstarMetrics>("/metrics/northstar"),
    refetchInterval: 30_000,
  });

  if (query.isLoading) {
    return <p className="text-sm text-gray-600">Loading North Star metrics…</p>;
  }
  if (query.isError || !query.data) {
    return (
      <div className="space-y-3" role="alert">
        <h1 className="font-serif text-2xl">North Star</h1>
        <p className="text-sm text-oxblood">Metrics could not be loaded.</p>
        <button className="btn secondary" onClick={() => query.refetch()}>
          Retry
        </button>
      </div>
    );
  }

  const m = query.data;
  const reviewerRows = Object.entries(m.reviewers).map(([name, verdicts]) => ({
    name,
    allow: verdicts.allow ?? 0,
    human_review: verdicts.human_review ?? 0,
    block: verdicts.block ?? 0,
  }));
  const promiseRows = Object.entries(m.promises);
  const runRows = Object.entries(m.runs.by_status);
  const actionRows = Object.entries(m.public_actions);

  return (
    <div className="space-y-6">
      <header>
        <h1 className="font-serif text-2xl">North Star</h1>
        <p className="text-sm text-gray-600">
          Target: {m.north_star.target} · updated{" "}
          {new Date(m.generated_at).toLocaleTimeString()}
        </p>
      </header>

      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <Stat
          label="PRs opened"
          value={m.north_star.prs_opened}
          tone={m.north_star.prs_opened > 0 ? "good" : undefined}
        />
        <Stat
          label="PRs merged"
          value={m.north_star.prs_merged}
          tone={m.north_star.prs_merged > 0 ? "good" : undefined}
        />
        <Stat
          label="Merge rate"
          value={`${Math.round(m.north_star.merge_rate * 100)}%`}
          tone={m.north_star.merge_rate >= 0.5 ? "good" : "warn"}
          hint="gate to scale: ≥50%"
        />
        <Stat label="Runs, last 7 days" value={m.north_star.runs_last_7d} />
      </div>

      <section
        aria-label="Contribution funnel"
        className="rounded-md border border-edge bg-surface p-4"
      >
        <h2 className="mb-1 font-serif text-lg">Contribution funnel</h2>
        <p className="mb-3 text-xs text-gray-600">
          Every stage an issue passes on the way to a merged PR.
        </p>
        <div className="h-64">
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={m.funnel} layout="vertical" margin={{ left: 8, right: 24 }}>
              <CartesianGrid stroke="#2A3441" strokeDasharray="3 3" horizontal={false} />
              <XAxis type="number" stroke="#8F9AA9" fontSize={11} allowDecimals={false} />
              <YAxis
                type="category"
                dataKey="stage"
                stroke="#AAB4C2"
                fontSize={11}
                width={130}
              />
              <Tooltip
                cursor={{ fill: "#151C26" }}
                contentStyle={{
                  background: "#10151D",
                  border: "1px solid #2A3441",
                  borderRadius: 4,
                  color: "#E7EDF4",
                  fontSize: 12,
                }}
              />
              <Bar dataKey="count" radius={[0, 3, 3, 0]}>
                {m.funnel.map((row, i) => (
                  <Cell key={row.stage} fill={FUNNEL_COLORS[i] ?? "#76A9FA"} />
                ))}
              </Bar>
            </BarChart>
          </ResponsiveContainer>
        </div>
      </section>

      <section
        aria-label="Independent reviewers"
        className="rounded-md border border-edge bg-surface p-4"
      >
        <h2 className="mb-3 font-serif text-lg">Independent reviewers</h2>
        {reviewerRows.length === 0 ? (
          <p className="text-sm text-gray-600">No proposals reviewed yet.</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr className="text-left text-xs uppercase tracking-wide text-gray-500">
                  <th className="py-1.5">Reviewer</th>
                  <th className="py-1.5 text-right text-forest">Allow</th>
                  <th className="py-1.5 text-right text-amber">Human</th>
                  <th className="py-1.5 text-right text-oxblood">Block</th>
                </tr>
              </thead>
              <tbody>
                {reviewerRows.map((r) => (
                  <tr key={r.name} className="border-t border-edge/60">
                    <td className="py-1.5 pr-2 text-gray-600">
                      {r.name.replace(/_/g, " ")}
                    </td>
                    <td className="py-1.5 text-right font-mono text-forest">{r.allow}</td>
                    <td className="py-1.5 text-right font-mono text-amber">
                      {r.human_review}
                    </td>
                    <td className="py-1.5 text-right font-mono text-oxblood">{r.block}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <div className="grid gap-4 md:grid-cols-2">
        <CountTable
          title="Promises (follow-through)"
          rows={promiseRows}
          toneFor={(k) =>
            k === "fulfilled"
              ? "text-forest"
              : k === "escalated"
                ? "text-oxblood"
                : "text-ink"
          }
        />
        <CountTable
          title="Runs by status"
          rows={[...runRows, ["dead lettered", m.runs.dead_lettered]]}
          toneFor={(k) =>
            k === "succeeded"
              ? "text-forest"
              : k === "failed" || k === "dead lettered"
                ? "text-oxblood"
                : "text-ink"
          }
        />
        <CountTable
          title="Public actions (gateway)"
          rows={actionRows}
          toneFor={(k) => (k === "succeeded" ? "text-forest" : "text-ink")}
        />
        <section
          aria-label="Learning and corpus"
          className="rounded-md border border-edge bg-surface p-4"
        >
          <h2 className="mb-3 font-serif text-lg">Learning &amp; corpus</h2>
          <table className="w-full text-sm">
            <tbody>
              <tr className="border-t border-edge/60">
                <td className="py-1.5 text-gray-600">Comment arcs graded</td>
                <td className="py-1.5 text-right font-mono">{m.corpus.total}</td>
              </tr>
              <tr className="border-t border-edge/60">
                <td className="py-1.5 text-gray-600">good / neutral / bad</td>
                <td className="py-1.5 text-right font-mono">
                  <span className="text-forest">{m.corpus.counts.good}</span>
                  {" / "}
                  <span>{m.corpus.counts.neutral}</span>
                  {" / "}
                  <span className="text-oxblood">{m.corpus.counts.bad}</span>
                </td>
              </tr>
              <tr className="border-t border-edge/60">
                <td className="py-1.5 text-gray-600">Conversion to PR</td>
                <td className="py-1.5 text-right font-mono">
                  {Math.round(m.corpus.conversion_rate * 100)}%
                </td>
              </tr>
              <tr className="border-t border-edge/60">
                <td className="py-1.5 text-gray-600">Learner shadow proposals</td>
                <td className="py-1.5 text-right font-mono">
                  {m.learning.shadow_policies}
                </td>
              </tr>
              <tr className="border-t border-edge/60">
                <td className="py-1.5 text-gray-600">Active repos</td>
                <td className="py-1.5 text-right font-mono">{m.pool.repos_active}</td>
              </tr>
              <tr className="border-t border-edge/60">
                <td className="py-1.5 text-gray-600">Evidence bundles</td>
                <td className="py-1.5 text-right font-mono">
                  {m.pool.evidence_bundles}
                </td>
              </tr>
            </tbody>
          </table>
        </section>
      </div>
    </div>
  );
}
