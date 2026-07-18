"use client";

import Link from "next/link";
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import type { CommentRow, CommentsPage } from "@/lib/types";

const KIND_LABELS: { value: string; label: string }[] = [
  { value: "", label: "All" },
  { value: "first_contact", label: "First contact" },
  { value: "engagement_nudge", label: "Nudge" },
  { value: "discussion_reply", label: "Reply" },
  { value: "pr_precursor", label: "PR precursor" },
];

const KIND_BADGE: Record<string, string> = {
  first_contact: "navy",
  engagement_nudge: "gray",
  discussion_reply: "navy",
  pr_precursor: "green",
};

function snippet(text?: string | null): string {
  if (!text) return "—";
  const collapsed = text.replace(/\s+/g, " ").trim();
  return collapsed.length > 160 ? collapsed.slice(0, 160) + "…" : collapsed;
}

function label(value?: string | null): string {
  return value ? value.replaceAll("_", " ") : "unclassified";
}

function signalTone(signal?: string | null): string {
  if (signal === "explicit_go_ahead" || signal === "positive_feedback") return "green";
  if (signal === "reputation_warning" || signal === "policy_objection" || signal === "rejected") return "red";
  if (signal === "needs_information" || signal === "direction_change" || signal === "question") return "navy";
  return "gray";
}

export default function CommentsPage() {
  const [kind, setKind] = useState<string>("");
  const [status, setStatus] = useState<string>("");
  const [signal, setSignal] = useState<string>("");
  const [action, setAction] = useState<string>("");
  const [page, setPage] = useState(1);

  const params = new URLSearchParams();
  if (kind) params.set("kind", kind);
  if (status) params.set("status", status);
  if (signal) params.set("signal", signal);
  if (action) params.set("action_required", action);
  params.set("page", String(page));
  params.set("page_size", "50");

  const q = useQuery({
    queryKey: ["comments", kind, status, signal, action, page],
    queryFn: () => api<CommentsPage>(`/comments?${params.toString()}`),
  });

  const data = q.data;
  const counts = data?.counts_by_kind ?? {};
  const totalAll = Object.values(counts).reduce((a, b) => a + b, 0);

  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-2xl">Comments</h1>
        <p className="text-sm text-gray-600 mt-1">
          Every comment the bot has drafted or posted. Voice rules in{" "}
          <span className="font-mono text-xs">build_docs/policies/engagement_voice.md</span>.
        </p>
      </div>

      <div className="flex flex-wrap gap-2 items-center">
        {KIND_LABELS.map((k) => {
          const n = k.value ? counts[k.value] ?? 0 : totalAll;
          const active = kind === k.value;
          return (
            <button
              key={k.value || "all"}
              onClick={() => { setKind(k.value); setPage(1); }}
              className={`min-h-11 px-3 py-1 rounded-sm border text-sm ${
                active ? "border-ink bg-ink text-cream" : "border-edge hover:bg-edge/40"
              }`}
            >
              {k.label} <span className="text-xs opacity-70 ml-1">({n})</span>
            </button>
          );
        })}
        <div className="flex min-h-11 items-center gap-2 text-sm sm:ml-2">
          <label className="text-xs uppercase text-gray-600">Status:</label>
          <select
            className="input"
            value={status}
            onChange={(e) => { setStatus(e.target.value); setPage(1); }}
            style={{ width: 140 }}
          >
            <option value="">Any</option>
            <option value="posted">Posted</option>
            <option value="skipped">Skipped</option>
          </select>
        </div>
        <div className="flex min-h-11 items-center gap-2 text-sm">
          <label className="text-xs uppercase text-gray-600" htmlFor="comment-signal">Signal:</label>
          <select
            id="comment-signal"
            className="input"
            value={signal}
            onChange={(e) => { setSignal(e.target.value); setPage(1); }}
          >
            <option value="">Any</option>
            <option value="explicit_go_ahead">Explicit go-ahead</option>
            <option value="positive_feedback">Positive feedback</option>
            <option value="needs_information">Needs information</option>
            <option value="direction_change">Direction change</option>
            <option value="reputation_warning">Reputation warning</option>
            <option value="policy_objection">Policy objection</option>
            <option value="already_fixed">Already fixed</option>
            <option value="already_in_progress">Already in progress</option>
            <option value="rejected">Rejected</option>
            <option value="neutral">Neutral</option>
          </select>
        </div>
        <div className="flex min-h-11 items-center gap-2 text-sm">
          <label className="text-xs uppercase text-gray-600" htmlFor="comment-action">Action:</label>
          <select
            id="comment-action"
            className="input"
            value={action}
            onChange={(e) => { setAction(e.target.value); setPage(1); }}
          >
            <option value="">Any</option>
            <option value="open_pr">Open PR</option>
            <option value="review_reply">Review reply</option>
            <option value="pause_repo">Pause repo</option>
            <option value="stop">Stop</option>
            <option value="none">None</option>
          </select>
        </div>
      </div>

      {q.isLoading && <p className="text-sm">Loading…</p>}
      {q.isError && <p className="text-oxblood text-sm">Failed to load comments.</p>}

      {data && data.items.length === 0 && (
        <div className="card text-sm text-gray-600">
          No comments yet. Once the engagement pipeline posts a first-contact comment,
          it will show up here.
        </div>
      )}

      {data && data.items.length > 0 && (
        <>
          <div className="table-wrap mobile-table"><table>
            <thead>
              <tr>
                <th>When</th>
                <th>Kind</th>
                <th>Status</th>
                <th>Repo · Issue</th>
                <th>Replies</th>
                <th>Signal / action</th>
                <th>Text</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {data.items.map((c) => (
                <tr key={c.id}>
                  <td data-label="When" className="text-xs font-mono text-gray-600 whitespace-nowrap">
                    {c.posted_at
                      ? new Date(c.posted_at).toLocaleString()
                      : new Date(c.created_at).toLocaleString()}
                  </td>
                  <td data-label="Kind">
                    <span className={`badge ${KIND_BADGE[c.kind] || "gray"}`}>{c.kind}</span>
                  </td>
                  <td data-label="Status">
                    <span className={`badge ${c.status === "posted" ? "green" : c.status === "skipped" ? "red" : "gray"}`}>
                      {c.status ?? "—"}
                    </span>
                  </td>
                  <td data-label="Repository / issue" className="text-sm">
                    <div className="font-mono text-xs">{c.repo_full_name}</div>
                    <Link href={`/issues/${c.issue_id}`} className="underline">
                      #{c.issue_number ?? c.issue_id} {c.issue_title ? `— ${c.issue_title.slice(0, 60)}` : ""}
                    </Link>
                  </td>
                  <td data-label="Replies" className="text-xs font-mono tabular">
                    <div>{c.human_replies} human · {c.maintainer_replies} maintainer</div>
                    <div className="mt-1 text-gray-600">{c.mentions} mentions · {c.good_signals} good · {c.negative_signals} negative</div>
                  </td>
                  <td data-label="Signal / action" className="text-xs">
                    <div><span className={`badge ${signalTone(c.latest_signal)}`}>{label(c.latest_signal)}</span></div>
                    <div className="mt-1 text-gray-600">{label(c.latest_action_required)}</div>
                  </td>
                  <td data-label="Text" className="text-sm max-w-md">
                    {snippet(c.posted_text || c.drafted_text)}
                  </td>
                  <td data-label="Link" className="whitespace-nowrap">
                    {c.posted_url && (
                      <a
                        href={c.posted_url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="underline text-sm"
                      >
                        GitHub
                      </a>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table></div>

          <div className="flex items-center justify-between mt-2 text-sm">
            <span className="text-gray-600">
              {data.total} comment{data.total === 1 ? "" : "s"} · page {data.page}
            </span>
            <div className="flex gap-2">
              <button
                className="btn secondary"
                onClick={() => setPage((p) => Math.max(1, p - 1))}
                disabled={data.page <= 1}
              >
                Prev
              </button>
              <button
                className="btn secondary"
                onClick={() => setPage((p) => p + 1)}
                disabled={data.page * data.page_size >= data.total}
              >
                Next
              </button>
            </div>
          </div>
        </>
      )}
    </div>
  );
}
