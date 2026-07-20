"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";
import { api, postJson } from "@/lib/api";

type Review = {
  id: number;
  reviewer_type: string;
  verdict: "allow" | "human_review" | "block";
  reason_codes: string[];
  is_hard_gate: boolean;
};

type QueueItem = {
  proposal: {
    id: number;
    issue_id: number | null;
    action_type: string;
    status: string;
    payload: Record<string, unknown>;
  };
  repository: { id: number; full_name: string; paused: boolean; github_url?: string | null };
  evidence: {
    upstream_commit_sha: string;
    validation_summary: Record<string, unknown>;
    files_changed: string[];
    loc_added: number;
    loc_removed: number;
    verification: { verified: boolean; reason_codes: string[] };
  } | null;
  reviews: Review[];
};

type QueueResponse = { items: QueueItem[]; total: number };

export default function ReviewQueuePage() {
  const client = useQueryClient();
  const [token, setToken] = useState("");
  const [reasons, setReasons] = useState<Record<number, string>>({});
  const [message, setMessage] = useState<string | null>(null);
  const queue = useQuery({
    queryKey: ["review-queue"],
    queryFn: () => api<QueueResponse>("/review-queue"),
    refetchInterval: 15_000,
  });
  const refresh = () => client.invalidateQueries({ queryKey: ["review-queue"] });

  const action = useMutation({
    mutationFn: async ({ path, reason }: { path: string; reason: string }) => {
      if (!token) throw new Error("Enter the local control token first.");
      if (reason.trim().length < 3) throw new Error("Add a short decision reason.");
      return postJson(path, { reason: reason.trim() }, { headers: { "X-Mergepath-Control-Token": token } });
    },
    onSuccess: () => {
      setMessage("Control recorded locally. No GitHub action was sent.");
      refresh();
    },
    onError: (error: Error) => setMessage(error.message),
  });

  if (queue.isLoading) return <section className="state-panel">Loading the evidence-backed review queue…</section>;
  if (queue.isError || !queue.data) return <section className="state-panel">The review queue is unavailable. Retry when the local API is running.</section>;

  return (
    <div className="space-y-6">
      <header className="flex flex-col gap-3 border-b border-edge pb-5 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <p className="font-mono text-xs uppercase text-forest">Local control plane</p>
          <h1 className="mt-1 text-2xl">Review queue</h1>
          <p className="mt-2 max-w-2xl text-sm text-gray-600">
            Decide from stored evidence and independent reviewer reasons. GitHub writes remain disabled in this milestone.
          </p>
        </div>
        <span className="badge navy">{queue.data.total} open</span>
      </header>

      <section className="card">
        <label className="block text-sm font-medium" htmlFor="operator-token">Local control token</label>
        <div className="mt-2 flex flex-col gap-2 sm:flex-row sm:items-center">
          <input
            id="operator-token"
            className="min-h-11 min-w-0 flex-1 rounded-sm border border-edge bg-surface px-3 font-mono text-sm"
            type="password"
            value={token}
            autoComplete="off"
            placeholder="Held only in this browser tab"
            onChange={(event) => setToken(event.target.value)}
          />
          <p className="text-xs text-gray-600">Never saved, displayed, or sent with read requests.</p>
        </div>
        {message && <p className="mt-3 text-sm text-amber" role="status">{message}</p>}
      </section>

      {queue.data.items.length === 0 ? (
        <section className="card text-sm text-gray-600">Nothing needs an operator decision right now.</section>
      ) : (
        <div className="space-y-4">
          {queue.data.items.map((item) => {
            const proposal = item.proposal;
            const reason = reasons[proposal.id] ?? "";
            const actionReason = (fallback: string) => reason || fallback;
            const canApprove = proposal.status === "human_review";
            return (
              <article key={proposal.id} className="card border-l-4 border-l-amber">
                <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className={`badge ${badgeFor(proposal.status)}`}>{label(proposal.status)}</span>
                      <span className="font-mono text-xs text-gray-500">#{proposal.id} · {proposal.action_type}</span>
                    </div>
                    <h2 className="mt-2 break-words font-serif text-lg">{item.repository.full_name}</h2>
                    {item.repository.github_url && <a className="mt-1 text-sm underline" href={item.repository.github_url} target="_blank" rel="noreferrer">Open repository</a>}
                  </div>
                  {proposal.issue_id !== null && <Link href={`/issues/${proposal.issue_id}`} className="btn secondary whitespace-nowrap">Evidence source</Link>}
                </div>

                <EvidenceSummary evidence={item.evidence} />

                <div className="mt-4 border-t border-edge pt-4">
                  <h3 className="font-mono text-xs uppercase text-gray-500">Reviewer reasons</h3>
                  <ul className="mt-2 grid gap-2 sm:grid-cols-2">
                    {latestReviews(item.reviews).map((review) => (
                      <li key={review.reviewer_type} className="border border-edge bg-raised px-3 py-2 text-sm">
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-medium">{label(review.reviewer_type)}</span>
                          <span className={`badge ${badgeFor(review.verdict)}`}>{label(review.verdict)}</span>
                        </div>
                        <p className="mt-1 break-words font-mono text-xs text-gray-600">{review.reason_codes.join(", ") || "no reason recorded"}</p>
                      </li>
                    ))}
                  </ul>
                </div>

                <div className="mt-4 border-t border-edge pt-4">
                  <label className="block text-xs font-medium uppercase text-gray-500" htmlFor={`reason-${proposal.id}`}>Decision reason</label>
                  <textarea
                    id={`reason-${proposal.id}`}
                    className="mt-2 min-h-20 w-full rounded-sm border border-edge bg-surface p-3 text-sm"
                    value={reason}
                    placeholder="Why this decision is safe and useful"
                    onChange={(event) => setReasons((current) => ({ ...current, [proposal.id]: event.target.value }))}
                  />
                  <div className="mt-3 flex flex-wrap gap-2">
                    <button className="btn" disabled={!canApprove || action.isPending} onClick={() => action.mutate({ path: `/proposals/${proposal.id}/approve`, reason: actionReason("Operator approved after review") })}>Approve locally</button>
                    <button className="btn secondary" disabled={action.isPending} onClick={() => action.mutate({ path: `/proposals/${proposal.id}/reject`, reason: actionReason("Operator rejected proposal") })}>Reject</button>
                    <button className="btn secondary" disabled={action.isPending} onClick={() => api(`/proposals/${proposal.id}/review`, { method: "POST" }).then(refresh).catch((error: Error) => setMessage(error.message))}>Re-review</button>
                    <button className="btn secondary" disabled={action.isPending} onClick={() => action.mutate({ path: `/repos/${item.repository.id}/${item.repository.paused ? "resume" : "pause"}`, reason: actionReason(item.repository.paused ? "Resume repository after review" : "Pause repository for review") })}>{item.repository.paused ? "Resume repo" : "Pause repo"}</button>
                  </div>
                  {!canApprove && <p className="mt-2 text-xs text-gray-600">Approval is available only after deterministic review requests a human decision.</p>}
                </div>
              </article>
            );
          })}
        </div>
      )}
    </div>
  );
}

function EvidenceSummary({ evidence }: { evidence: QueueItem["evidence"] }) {
  if (!evidence) return <p className="mt-4 text-sm text-oxblood">No executable evidence bundle is attached.</p>;
  const validation = evidence.validation_summary;
  return (
    <dl className="mt-4 grid gap-3 border-t border-edge pt-4 text-sm sm:grid-cols-2 lg:grid-cols-4">
      <Metric label="Evidence" value={evidence.verification.verified ? "verified" : evidence.verification.reason_codes.join(", ")} />
      <Metric label="Commit" value={evidence.upstream_commit_sha.slice(0, 12)} />
      <Metric label="Validation" value={`${String(validation.baseline ?? "unknown")} / ${String(validation.regression ?? "unknown")}`} />
      <Metric label="Patch" value={`${evidence.files_changed.length} files · +${evidence.loc_added}/-${evidence.loc_removed}`} />
    </dl>
  );
}

function Metric({ label, value }: { label: string; value: string }) {
  return <div><dt className="text-xs uppercase text-gray-500">{label}</dt><dd className="mt-1 break-words font-mono text-xs">{value}</dd></div>;
}

function latestReviews(reviews: Review[]) {
  const latest = new Map<string, Review>();
  for (const review of reviews) latest.set(review.reviewer_type, review);
  return [...latest.values()];
}

function label(value: string) {
  return value.replaceAll("_", " ");
}

function badgeFor(value: string) {
  if (value === "allow" || value === "allowed") return "green";
  if (value === "block" || value === "blocked") return "red";
  return "navy";
}
