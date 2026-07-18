"use client";

import Link from "next/link";
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";

import { api } from "@/lib/api";
import { formatPercent, replyKindLabel, replyShares } from "@/lib/results-format.mjs";
import type {
  ResultConversation,
  ResultsByRepo,
  ResultsDashboard,
} from "@/lib/types";

const WINDOWS = [
  { days: 7, label: "7 days" },
  { days: 30, label: "30 days" },
  { days: 0, label: "All time" },
];

export default function ResultsPage() {
  const [days, setDays] = useState(30);
  const query = useQuery({
    queryKey: ["results-dashboard", days],
    queryFn: () => api<ResultsDashboard>(`/metrics/results?days=${days}`),
    refetchInterval: 60_000,
  });

  if (query.isLoading) return <ResultsSkeleton />;
  if (query.isError || !query.data) {
    return (
      <div className="space-y-4" role="alert">
        <h1 className="text-2xl">Results</h1>
        <p className="text-sm text-oxblood">Results could not be loaded.</p>
        <button className="btn secondary" onClick={() => query.refetch()}>
          Retry
        </button>
      </div>
    );
  }

  const data = query.data;
  const totals = data.totals;
  const shares = replyShares(
    totals.maintainer_replies,
    totals.contributor_replies,
    totals.bot_replies,
  );
  return (
    <div className="space-y-7">
      <header className="flex flex-col gap-4 border-b border-edge pb-5 md:flex-row md:items-end md:justify-between">
        <div>
          <p className="mb-1 font-mono text-xs uppercase text-forest">GitHub outcomes</p>
          <h1 className="text-2xl">Results</h1>
          <p className="mt-1 text-sm text-gray-600">
            Current replies and maintainer signals for comments posted in this window.
          </p>
        </div>
        <div
          className="inline-flex w-fit rounded-sm border border-edge bg-surface p-1"
          role="group"
          aria-label="Results time window"
        >
          {WINDOWS.map((window) => (
            <button
              key={window.days}
              type="button"
              onClick={() => setDays(window.days)}
              aria-pressed={days === window.days}
              className={`min-h-11 px-3 text-sm transition-colors ${
                days === window.days
                  ? "bg-ink text-cream"
                  : "text-gray-600 hover:bg-raised hover:text-ink"
              }`}
            >
              {window.label}
            </button>
          ))}
        </div>
      </header>

      <div className="flex flex-wrap items-center gap-x-5 gap-y-1 text-xs text-gray-600">
        <span>
          {data.sync.synced_first_contacts.toLocaleString()} first contacts synced
        </span>
        <span>
          {data.sync.pending_first_contacts.toLocaleString()} awaiting first sync
        </span>
        <span>{data.sync.last_synced_at ? `Updated ${formatDate(data.sync.last_synced_at)}` : "Not synced yet"}</span>
      </div>

      <section aria-labelledby="headline-results">
        <h2 id="headline-results" className="sr-only">Headline results</h2>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
          <ResultCard
            label="Comments posted"
            value={totals.comments_posted}
            note={`${totals.first_contacts_posted.toLocaleString()} first contacts, ${totals.followups_posted.toLocaleString()} follow-ups`}
            tone="blue"
          />
          <ResultCard
            label="Conversations started"
            value={totals.conversations_started}
            note={`${formatPercent(totals.engagement_rate)} of synced first contacts`}
            tone="green"
          />
          <ResultCard
            label="Human replies"
            value={totals.human_replies}
            note={`${totals.unique_human_responders.toLocaleString()} real people replied`}
            tone="amber"
          />
          <ResultCard
            label="Maintainer replies"
            value={totals.maintainer_replies}
            note={`${totals.unique_maintainers.toLocaleString()} distinct maintainers`}
            tone="rose"
          />
        </div>
      </section>

      <section className="result-section" aria-labelledby="outcomes-heading">
        <div className="mb-4 flex flex-wrap items-end justify-between gap-3">
          <div>
            <h2 id="outcomes-heading" className="text-lg">Comment outcomes</h2>
            <p className="mt-1 text-sm text-gray-600">Where first-contact conversations stand now.</p>
          </div>
          <span className="font-mono text-xs text-gray-600">
            {totals.unanswered_synced.toLocaleString()} synced without a reply
          </span>
        </div>
        <div className="grid grid-cols-2 border-y border-edge md:grid-cols-4">
          <Outcome label="Maintainer positive" value={data.outcomes.maintainer_positive} tone="text-forest" />
          <Outcome label="Declined" value={data.outcomes.declined} tone="text-oxblood" />
          <Outcome label="Awaiting" value={data.outcomes.awaiting} tone="text-navy" />
          <Outcome label="Stale" value={data.outcomes.stale} tone="text-gray-600" />
        </div>
      </section>

      <section className="result-section" aria-labelledby="reply-mix-heading">
        <div className="mb-4">
          <h2 id="reply-mix-heading" className="text-lg">Who replied</h2>
          <p className="mt-1 text-sm text-gray-600">
            {totals.external_replies.toLocaleString()} external replies across {totals.conversations_started.toLocaleString()} conversations.
          </p>
        </div>
        <div
          className="reply-mix"
          role="img"
          aria-label={`${totals.maintainer_replies} maintainer replies, ${totals.contributor_replies} contributor replies, ${totals.bot_replies} bot replies`}
        >
          <span className="bg-forest" style={{ width: `${shares.maintainer}%` }} />
          <span className="bg-amber" style={{ width: `${shares.contributor}%` }} />
          <span className="bg-navy" style={{ width: `${shares.bot}%` }} />
        </div>
        <div className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-3">
          <ReplyGroup
            label="Maintainers"
            replies={totals.maintainer_replies}
            people={totals.unique_maintainers}
            tone="bg-forest"
          />
          <ReplyGroup
            label="Contributors"
            replies={totals.contributor_replies}
            people={totals.unique_contributors}
            tone="bg-amber"
          />
          <ReplyGroup
            label="Bots"
            replies={totals.bot_replies}
            people={totals.unique_bots}
            tone="bg-navy"
          />
        </div>
      </section>

      <section className="result-section" aria-labelledby="recent-heading">
        <div className="mb-4 flex items-end justify-between gap-3">
          <div>
            <h2 id="recent-heading" className="text-lg">Recent responses</h2>
            <p className="mt-1 text-sm text-gray-600">Newest external replies to first-contact comments.</p>
          </div>
          <span className="font-mono text-xs text-gray-600">{data.recent.length} shown</span>
        </div>
        {data.recent.length ? <RecentResults rows={data.recent} /> : <EmptyResult text="No external replies in this window." />}
      </section>

      <section className="result-section" aria-labelledby="repo-results-heading">
        <div className="mb-4">
          <h2 id="repo-results-heading" className="text-lg">Results by repository</h2>
          <p className="mt-1 text-sm text-gray-600">Repositories ranked by conversations started.</p>
        </div>
        {data.by_repo.length ? <RepoResults rows={data.by_repo} /> : <EmptyResult text="No first-contact results in this window." />}
      </section>

      <section className="result-section" aria-labelledby="bot-heading">
        <div className="mb-4 flex flex-wrap items-end justify-between gap-3">
          <div>
            <h2 id="bot-heading" className="text-lg">Recent bot replies</h2>
            <p className="mt-1 text-sm text-gray-600">
              Kept separate from real contributor and maintainer engagement.
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            {data.responders.bots.map((bot) => (
              <span key={bot} className="badge navy">{bot}</span>
            ))}
          </div>
        </div>
        {data.bot_recent.length ? (
          <div className="table-wrap mobile-table">
            <table>
              <thead>
                <tr><th>Repository</th><th>Issue</th><th>Bots</th><th>Replies</th><th>Latest</th></tr>
              </thead>
              <tbody>
                {data.bot_recent.map((row) => (
                  <tr key={row.issue_id}>
                    <td data-label="Repository" className="font-mono text-xs">{row.repo_full_name}</td>
                    <td data-label="Issue"><Link href={`/issues/${row.issue_id}`} className="underline">#{row.issue_number}</Link></td>
                    <td data-label="Bots">{row.bots.length ? row.bots.join(", ") : "Unknown bot"}</td>
                    <td data-label="Replies" className="font-mono tabular">{row.bot_replies}</td>
                    <td data-label="Latest" className="whitespace-nowrap font-mono text-xs text-gray-600">{formatDate(row.latest_reply_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <EmptyResult text="No bot replies in this window." />
        )}
      </section>
    </div>
  );
}

function ResultCard({
  label,
  value,
  note,
  tone,
}: {
  label: string;
  value: number;
  note: string;
  tone: "blue" | "green" | "amber" | "rose";
}) {
  const border = {
    blue: "border-t-navy",
    green: "border-t-forest",
    amber: "border-t-amber",
    rose: "border-t-oxblood",
  }[tone];
  return (
    <div className={`card min-h-32 border-t-2 ${border}`}>
      <div className="text-xs uppercase text-gray-600">{label}</div>
      <div className="mt-2 font-mono text-3xl tabular">{value.toLocaleString()}</div>
      <p className="mt-2 text-xs text-gray-600">{note}</p>
    </div>
  );
}

function Outcome({ label, value, tone }: { label: string; value: number; tone: string }) {
  return (
    <div className="min-h-24 border-edge p-4 even:border-l md:border-l md:first:border-l-0">
      <div className="text-xs uppercase text-gray-600">{label}</div>
      <div className={`mt-2 font-mono text-2xl tabular ${tone}`}>{value.toLocaleString()}</div>
    </div>
  );
}

function ReplyGroup({
  label,
  replies,
  people,
  tone,
}: {
  label: string;
  replies: number;
  people: number;
  tone: string;
}) {
  return (
    <div className="flex items-start gap-3 border-l border-edge pl-3">
      <span className={`mt-1.5 h-2.5 w-2.5 shrink-0 ${tone}`} aria-hidden="true" />
      <div>
        <div className="text-sm text-ink">{label}</div>
        <div className="mt-1 font-mono text-xl tabular">{replies.toLocaleString()}</div>
        <div className="text-xs text-gray-600">{people.toLocaleString()} distinct responders</div>
      </div>
    </div>
  );
}

function RecentResults({ rows }: { rows: ResultConversation[] }) {
  return (
    <div className="table-wrap mobile-table">
      <table>
        <thead>
          <tr><th>Latest</th><th>Result</th><th>Repository / issue</th><th>Responder</th><th>Reply</th><th>Counts</th></tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.issue_id}>
              <td data-label="Latest" className="whitespace-nowrap font-mono text-xs text-gray-600">{formatDate(row.latest_reply_at)}</td>
              <td data-label="Result"><ResultKind kind={row.latest_reply_kind} /></td>
              <td data-label="Repository / issue" className="min-w-56">
                <div className="font-mono text-xs text-gray-600">{row.repo_full_name}</div>
                <Link href={`/issues/${row.issue_id}`} className="underline">
                  #{row.issue_number} {row.issue_title || "Untitled issue"}
                </Link>
              </td>
              <td data-label="Responder" className="whitespace-nowrap">{row.latest_reply_author || "Unknown"}</td>
              <td data-label="Reply" className="max-w-lg text-sm text-gray-600">{row.latest_reply_excerpt || "No text captured."}</td>
              <td data-label="Counts" className="whitespace-nowrap font-mono text-xs tabular">
                {row.human_replies} human / {row.bot_replies} bot
                {row.latest_reply_url && (
                  <a href={row.latest_reply_url} target="_blank" rel="noreferrer" className="ml-3 text-navy underline">
                    GitHub
                  </a>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function RepoResults({ rows }: { rows: ResultsByRepo[] }) {
  return (
    <div className="table-wrap mobile-table">
      <table>
        <thead>
          <tr><th>Repository</th><th>First contacts</th><th>Conversations</th><th>Rate</th><th>Human replies</th><th>Maintainers</th><th>Bots</th></tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.repo_id}>
              <td data-label="Repository"><Link href={`/repos/${row.repo_id}`} className="font-mono text-xs underline">{row.repo_full_name}</Link></td>
              <td data-label="First contacts" className="font-mono tabular">{row.first_contacts}</td>
              <td data-label="Conversations" className="font-mono tabular">{row.conversations}</td>
              <td data-label="Rate" className="font-mono tabular text-forest">{formatPercent(row.engagement_rate)}</td>
              <td data-label="Human replies" className="font-mono tabular">{row.human_replies}</td>
              <td data-label="Maintainers" className="font-mono tabular">{row.unique_maintainers}</td>
              <td data-label="Bots" className="font-mono tabular">{row.bot_replies}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function ResultKind({ kind }: { kind?: string | null }) {
  const badge = kind === "maintainer" ? "green" : kind === "bot" ? "navy" : "gray";
  return <span className={`badge ${badge}`}>{replyKindLabel(kind)}</span>;
}

function EmptyResult({ text }: { text: string }) {
  return <div className="border-y border-edge py-7 text-sm text-gray-600">{text}</div>;
}

function ResultsSkeleton() {
  return (
    <div className="space-y-6" aria-busy="true" aria-label="Loading results">
      <div className="h-16 animate-pulse border-b border-edge bg-surface" />
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
        {[0, 1, 2, 3].map((item) => <div key={item} className="h-32 animate-pulse border border-edge bg-surface" />)}
      </div>
      <div className="h-48 animate-pulse border-y border-edge bg-surface" />
      <div className="h-72 animate-pulse border border-edge bg-surface" />
    </div>
  );
}

function formatDate(value?: string | null): string {
  if (!value) return "Not synced";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "Unknown";
  return date.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}
