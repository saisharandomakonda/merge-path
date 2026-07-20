"use client";

import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, postJson } from "@/lib/api";

type OutcomeDashboard = {
  generated_at: string;
  existing_results: {
    totals: {
      comments_posted: number;
      human_replies: number;
      unique_mentioners: number;
      good_signals: number;
      negative_signals: number;
    };
    pull_requests: { raised: number; merged: number; merge_rate: number };
  };
  observation: {
    current_facts: number;
    ci_passed: number;
    ci_failed: number;
    review_requests: number;
    reviews_approved: number;
    changes_requested: number;
  };
  follow_through: {
    pending: number;
    escalated: number;
    fulfilled: number;
    items: FollowThroughItem[];
  };
  recent_facts: ObservedFact[];
};

type FollowThroughItem = {
  id: number;
  status: "pending" | "fulfilled" | "escalated";
  action_type: string;
  due_at: string;
  repo_id: number;
  issue_id: number | null;
  pr_id: number | null;
  reason_codes: string[];
  evidence_url: string | null;
};

type ObservedFact = {
  id: number;
  event_type: string;
  label: string;
  action_required: string;
  repo_id: number | null;
  issue_id: number | null;
  pr_id: number | null;
  occurred_at: string;
  evidence_url: string | null;
  actor: string | null;
  summary: string | null;
};

export default function OutcomesPage() {
  const queryClient = useQueryClient();
  const outcomes = useQuery({
    queryKey: ["outcome-dashboard"],
    queryFn: () => api<OutcomeDashboard>("/outcomes"),
    refetchInterval: 60_000,
  });
  const sync = useMutation({
    mutationFn: () => postJson("/outcomes/sync", {}),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["outcome-dashboard"] }),
  });

  if (outcomes.isLoading) return <section className="state-panel">Loading observed GitHub outcomes…</section>;
  if (outcomes.isError || !outcomes.data) {
    return <section className="state-panel">Outcome observation is unavailable. Keep the local API running, then retry.</section>;
  }

  const data = outcomes.data;
  const totals = data.existing_results.totals;
  const prs = data.existing_results.pull_requests;
  return (
    <div className="space-y-7">
      <header className="flex flex-col gap-4 border-b border-edge pb-5 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <p className="font-mono text-xs uppercase text-forest">Observed GitHub truth</p>
          <h1 className="mt-1 text-2xl">Outcomes &amp; follow-through</h1>
          <p className="mt-2 max-w-2xl text-sm text-gray-600">
            Immutable, redacted GitHub facts and versioned classifications. Refresh is read-only; it never posts, pushes, or opens a PR.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <span className="font-mono text-xs text-gray-600">Updated {formatDate(data.generated_at)}</span>
          <button className="btn" disabled={sync.isPending} onClick={() => sync.mutate()}>
            {sync.isPending ? "Refreshing…" : "Refresh facts"}
          </button>
        </div>
      </header>

      <section aria-labelledby="outcome-headline">
        <h2 id="outcome-headline" className="sr-only">Outcome headline</h2>
        <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
          <Metric label="Comments added" value={totals.comments_posted} note="Posted Mergepath comments" tone="blue" />
          <Metric label="Human replies" value={totals.human_replies} note="Bots remain separate" tone="amber" />
          <Metric label="People tagged us" value={totals.unique_mentioners} note="Distinct external logins" tone="blue" />
          <Metric label="Good reply signals" value={totals.good_signals} note={`${totals.negative_signals} negative signals`} tone="green" />
        </div>
      </section>

      <section className="result-section" aria-labelledby="pr-outcomes">
        <div className="mb-4 flex flex-wrap items-end justify-between gap-3">
          <div>
            <h2 id="pr-outcomes" className="text-lg">PR and review outcomes</h2>
            <p className="mt-1 text-sm text-gray-600">Observed lifecycle, review, and CI facts—not activity targets.</p>
          </div>
          <Link href="/prs" className="min-h-11 content-center text-sm text-navy underline">Open PR ledger</Link>
        </div>
        <div className="grid grid-cols-2 border-y border-edge md:grid-cols-4 lg:grid-cols-6">
          <Outcome label="PRs raised" value={prs.raised} tone="text-navy" />
          <Outcome label="PRs merged" value={prs.merged} tone="text-forest" />
          <Outcome label="CI passed" value={data.observation.ci_passed} tone="text-forest" />
          <Outcome label="CI failed" value={data.observation.ci_failed} tone="text-oxblood" />
          <Outcome label="Approved" value={data.observation.reviews_approved} tone="text-forest" />
          <Outcome label="Changes asked" value={data.observation.changes_requested} tone="text-amber" />
        </div>
      </section>

      <section className="result-section" aria-labelledby="follow-through">
        <div className="mb-4 flex flex-wrap items-end justify-between gap-3">
          <div>
            <h2 id="follow-through" className="text-lg">Maintainer follow-through</h2>
            <p className="mt-1 text-sm text-gray-600">Invitations and review requests receive an explicit local SLA; escalation is not a public response.</p>
          </div>
          <div className="flex flex-wrap gap-2">
            <span className="badge navy">{data.follow_through.pending} pending</span>
            <span className="badge red">{data.follow_through.escalated} escalated</span>
            <span className="badge green">{data.follow_through.fulfilled} fulfilled</span>
          </div>
        </div>
        {data.follow_through.items.length ? <FollowThroughList items={data.follow_through.items} /> : (
          <p className="border-y border-edge py-7 text-sm text-gray-600">No maintainer invitation or review request needs follow-through.</p>
        )}
      </section>

      <section className="result-section" aria-labelledby="fact-ledger">
        <div className="mb-4 flex flex-wrap items-end justify-between gap-3">
          <div>
            <h2 id="fact-ledger" className="text-lg">Recent source facts</h2>
            <p className="mt-1 text-sm text-gray-600">{data.observation.current_facts} current facts. Each row links to its GitHub source when GitHub provides one.</p>
          </div>
          <span className="badge navy">{data.observation.review_requests} review invitations</span>
        </div>
        {data.recent_facts.length ? <FactList facts={data.recent_facts} /> : (
          <p className="border-y border-edge py-7 text-sm text-gray-600">No GitHub facts have been observed yet. Use Refresh facts after connecting a repository.</p>
        )}
      </section>
    </div>
  );
}

function Metric({ label, value, note, tone }: { label: string; value: number; note: string; tone: "blue" | "green" | "amber" }) {
  const border = tone === "green" ? "border-t-forest" : tone === "amber" ? "border-t-amber" : "border-t-navy";
  return <div className={`card min-h-28 border-t-2 ${border}`}><p className="text-xs uppercase text-gray-600">{label}</p><p className="mt-2 font-mono text-3xl tabular">{value.toLocaleString()}</p><p className="mt-2 text-xs text-gray-600">{note}</p></div>;
}

function Outcome({ label, value, tone }: { label: string; value: number; tone: string }) {
  return <div className="min-h-24 border-edge p-4 even:border-l md:border-l md:first:border-l-0"><p className="text-xs uppercase text-gray-600">{label}</p><p className={`mt-2 font-mono text-2xl tabular ${tone}`}>{value.toLocaleString()}</p></div>;
}

function FollowThroughList({ items }: { items: FollowThroughItem[] }) {
  return <div className="space-y-3">{items.map((item) => (
    <article key={item.id} className="card flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-2"><span className={`badge ${taskTone(item.status)}`}>{item.status}</span><span className="font-mono text-xs text-gray-600">{item.action_type.replaceAll("_", " ")}</span></div>
        <p className="mt-2 break-words text-sm">{item.reason_codes.join(", ") || "No reason recorded"}</p>
        <p className="mt-1 font-mono text-xs text-gray-600">Due {formatDate(item.due_at)}</p>
      </div>
      <div className="flex shrink-0 flex-wrap gap-3 text-sm">
        {item.issue_id !== null && <Link className="min-h-11 content-center underline" href={`/issues/${item.issue_id}`}>Issue</Link>}
        {item.pr_id !== null && <Link className="min-h-11 content-center underline" href={`/prs/${item.pr_id}`}>PR</Link>}
        {item.evidence_url && <a className="min-h-11 content-center text-navy underline" href={item.evidence_url} target="_blank" rel="noreferrer">GitHub evidence</a>}
      </div>
    </article>
  ))}</div>;
}

function FactList({ facts }: { facts: ObservedFact[] }) {
  return <div className="table-wrap mobile-table"><table><thead><tr><th>When</th><th>Fact</th><th>Classification</th><th>Actor</th><th>Evidence</th></tr></thead><tbody>{facts.map((fact) => (
    <tr key={fact.id}>
      <td data-label="When" className="whitespace-nowrap font-mono text-xs text-gray-600">{formatDate(fact.occurred_at)}</td>
      <td data-label="Fact"><div className="font-mono text-xs">{fact.event_type.replaceAll("_", " ")}</div><p className="mt-1 max-w-lg text-sm text-gray-600">{fact.summary || "No summary captured."}</p></td>
      <td data-label="Classification"><span className={`badge ${labelTone(fact.label)}`}>{fact.label.replaceAll("_", " ")}</span></td>
      <td data-label="Actor">{fact.actor || "—"}</td>
      <td data-label="Evidence">{fact.evidence_url ? <a href={fact.evidence_url} target="_blank" rel="noreferrer" className="text-navy underline">GitHub</a> : "—"}</td>
    </tr>
  ))}</tbody></table></div>;
}

function taskTone(status: string) { return status === "fulfilled" ? "green" : status === "escalated" ? "red" : "navy"; }
function labelTone(label: string) { return label.includes("failed") || label.includes("changes") ? "red" : label.includes("merged") || label.includes("approved") || label.includes("go_ahead") ? "green" : "navy"; }
function formatDate(value: string) { return new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" }).format(new Date(value)); }
