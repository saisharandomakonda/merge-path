"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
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
  promises: Record<string, number>;
  runs: { by_status: Record<string, number>; dead_lettered: number };
  public_actions: Record<string, number>;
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

export default function NorthStarPage() {
  const query = useQuery({
    queryKey: ["northstar"],
    queryFn: () => api<NorthstarMetrics>("/metrics/northstar"),
    refetchInterval: 30_000,
  });

  if (query.isLoading) {
    return <p className="text-sm text-gray-600">Loading…</p>;
  }
  if (query.isError || !query.data) {
    return (
      <div className="space-y-3" role="alert">
        <h1 className="font-serif text-2xl">Overview</h1>
        <p className="text-sm text-oxblood">Metrics could not be loaded.</p>
        <button className="btn secondary" onClick={() => query.refetch()}>
          Retry
        </button>
      </div>
    );
  }

  const m = query.data;
  const posted = m.public_actions.succeeded ?? 0;
  const queuedActions = m.public_actions.requested ?? 0;
  const failedActions = m.public_actions.failed ?? 0;
  const inFlight =
    (m.runs.by_status.running ?? 0) + (m.runs.by_status.pending ?? 0);
  const attention =
    m.runs.dead_lettered + failedActions + (m.promises.escalated ?? 0);

  return (
    <div className="space-y-6">
      <header>
        <h1 className="font-serif text-2xl">Overview</h1>
        <p className="text-sm text-gray-600">
          Autonomous open-source contributions · updated{" "}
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
          label="Posted to GitHub"
          value={posted}
          tone={posted > 0 ? "good" : undefined}
          hint="comments + PRs sent by the agent"
        />
        <Stat
          label="Working now"
          value={inFlight}
          hint={
            queuedActions > 0
              ? `${queuedActions} action${queuedActions === 1 ? "" : "s"} ready to send`
              : "pipelines in flight"
          }
        />
      </div>

      {attention > 0 && (
        <div
          className="rounded-md border border-oxblood/50 bg-oxblood/10 p-4 text-sm"
          role="alert"
        >
          <strong className="text-oxblood">Needs your attention:</strong>{" "}
          {m.runs.dead_lettered > 0 && (
            <span>{m.runs.dead_lettered} dead-lettered run(s) · </span>
          )}
          {failedActions > 0 && <span>{failedActions} failed action(s) · </span>}
          {(m.promises.escalated ?? 0) > 0 && (
            <span>{m.promises.escalated} escalated promise(s) · </span>
          )}
          <Link href="/activity" className="underline">
            see activity
          </Link>
        </div>
      )}

      <section
        aria-label="Contribution funnel"
        className="rounded-md border border-edge bg-surface p-4"
      >
        <h2 className="mb-1 font-serif text-lg">Issue → merged PR funnel</h2>
        <p className="mb-3 text-xs text-gray-600">
          How far the current work has travelled, end to end.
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

      <div className="flex flex-wrap gap-3 text-sm">
        <Link href="/live" className="btn secondary">
          Watch it work live →
        </Link>
        <Link href="/prs" className="btn secondary">
          Pull requests →
        </Link>
        <Link href="/activity" className="btn secondary">
          Everything it posted →
        </Link>
      </div>
    </div>
  );
}
