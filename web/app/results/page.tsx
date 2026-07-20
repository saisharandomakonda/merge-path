"use client";

import Link from "next/link";
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";

import { api } from "@/lib/api";
import { formatPercent, replyShares } from "@/lib/results-format.mjs";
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
  const [showAllAttention, setShowAllAttention] = useState(false);
  const [showAllResponses, setShowAllResponses] = useState(false);
  const [showAllRepos, setShowAllRepos] = useState(false);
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
          <Link href="/outcomes" className="mt-2 inline-block min-h-11 content-center text-sm text-navy underline">Open immutable outcome observer</Link>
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
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-3">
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
            label="People replied"
            value={totals.unique_human_responders}
            note={`${totals.human_replies.toLocaleString()} human replies`}
            tone="amber"
          />
          <ResultCard
            label="People tagged us"
            value={totals.unique_mentioners}
            note={`${totals.mentions.toLocaleString()} replies mentioned our login`}
            tone="blue"
          />
          <ResultCard
            label="Good signals"
            value={totals.good_signals}
            note={`${totals.explicit_go_ahead.toLocaleString()} explicit PR invitations`}
            tone="green"
          />
          <ResultCard
            label="Negative signals"
            value={totals.negative_signals}
            note={`${totals.action_required.toLocaleString()} classified replies require review`}
            tone="rose"
          />
        </div>
      </section>

      <section className="result-section" aria-labelledby="pr-results-heading">
        <div className="mb-4 flex flex-wrap items-end justify-between gap-3">
          <div>
            <h2 id="pr-results-heading" className="text-lg">Pull request outcomes</h2>
            <p className="mt-1 text-sm text-gray-600">Contribution conversion and current readiness.</p>
          </div>
          <Link href="/prs" className="min-h-11 content-center text-sm text-navy underline">Review PRs</Link>
        </div>
        <div className="grid grid-cols-2 border-y border-edge md:grid-cols-5">
          <Outcome label="Raised" value={data.pull_requests.raised} tone="text-navy" />
          <Outcome label="Open" value={data.pull_requests.open} tone="text-amber" />
          <Outcome label="Merged" value={data.pull_requests.merged} tone="text-forest" />
          <Outcome label="Closed" value={data.pull_requests.closed} tone="text-oxblood" />
          <Outcome label="Ready for PR" value={data.pull_requests.ready_for_pr} tone="text-forest" />
        </div>
      </section>

      <section className="result-section" aria-labelledby="attention-heading">
        <div className="mb-4 flex flex-wrap items-end justify-between gap-3">
          <div>
            <h2 id="attention-heading" className="text-lg">Needs attention</h2>
            <p className="mt-1 text-sm text-gray-600">Warnings, requested replies, and explicit PR invitations.</p>
          </div>
          <span className="badge red">{data.needs_attention.length} queued</span>
        </div>
        {data.needs_attention.length ? (
          <>
            <RecentResults
              rows={showAllAttention ? data.needs_attention : data.needs_attention.slice(0, 5)}
            />
            {data.needs_attention.length > 5 && (
              <button
                type="button"
                className="btn secondary mt-3"
                aria-expanded={showAllAttention}
                onClick={() => setShowAllAttention((value) => !value)}
              >
                {showAllAttention
                  ? "Show fewer action items"
                  : `Show all ${data.needs_attention.length} action items`}
              </button>
            )}
          </>
        ) : (
          <EmptyResult text="No classified replies currently require attention." />
        )}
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
        <div className="grid grid-cols-2 border-y border-edge md:grid-cols-5">
          <Outcome label="Explicit go-ahead" value={data.outcomes.explicit_go_ahead} tone="text-forest" />
          <Outcome label="Positive feedback" value={data.outcomes.positive_feedback} tone="text-forest" />
          <Outcome label="Needs review" value={data.outcomes.needs_review} tone="text-amber" />
          <Outcome label="Stop signal" value={data.outcomes.stop_signal} tone="text-oxblood" />
          <Outcome label="Awaiting" value={data.outcomes.awaiting} tone="text-navy" />
        </div>
        <p className="mt-3 text-xs text-gray-600">
          Other reconciled outcomes: {data.outcomes.neutral_maintainer} neutral maintainer, {data.outcomes.contributor_only} contributor-only, {data.outcomes.bot_only} bot-only, {data.outcomes.stale} stale, {data.outcomes.unsynced} unsynced.
        </p>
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
        {data.recent.length ? (
          <>
            <RecentResults rows={showAllResponses ? data.recent : data.recent.slice(0, 8)} />
            {data.recent.length > 8 && (
              <button className="btn secondary mt-3" onClick={() => setShowAllResponses((value) => !value)}>
                {showAllResponses ? "Show fewer responses" : `Show all ${data.recent.length} responses`}
              </button>
            )}
          </>
        ) : <EmptyResult text="No external replies in this window." />}
      </section>

      <section className="result-section" aria-labelledby="repo-results-heading">
        <div className="mb-4">
          <h2 id="repo-results-heading" className="text-lg">Results by repository</h2>
          <p className="mt-1 text-sm text-gray-600">Repositories ranked by conversations started.</p>
        </div>
        {data.by_repo.length ? (
          <>
            <RepoResults rows={showAllRepos ? data.by_repo : data.by_repo.slice(0, 12)} />
            {data.by_repo.length > 12 && (
              <button className="btn secondary mt-3" onClick={() => setShowAllRepos((value) => !value)}>
                {showAllRepos ? "Show fewer repositories" : `Show all ${data.by_repo.length} repositories`}
              </button>
            )}
          </>
        ) : <EmptyResult text="No first-contact results in this window." />}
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
          <tr><th>Latest</th><th>Signal</th><th>Action</th><th>Repository / issue</th><th>Responder</th><th>Reply</th><th>Evidence</th></tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.issue_id}>
              <td data-label="Latest" className="whitespace-nowrap font-mono text-xs text-gray-600">{formatDate(row.latest_reply_at)}</td>
              <td data-label="Signal"><SignalBadge signal={row.latest_signal} /></td>
              <td data-label="Action"><ActionBadge action={row.latest_action_required} /></td>
              <td data-label="Repository / issue" className="min-w-56">
                <div className="font-mono text-xs text-gray-600">{row.repo_full_name}</div>
                <Link href={`/issues/${row.issue_id}`} className="underline">
                  #{row.issue_number} {row.issue_title || "Untitled issue"}
                </Link>
              </td>
              <td data-label="Responder" className="whitespace-nowrap">{row.latest_reply_author || "Unknown"}</td>
              <td data-label="Reply" className="max-w-lg text-sm text-gray-600">{row.latest_reply_excerpt || "No text captured."}</td>
              <td data-label="Evidence" className="whitespace-nowrap font-mono text-xs tabular">
                {row.human_replies} human / {row.mentions} mentions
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
          <tr><th>Repository</th><th>Comments</th><th>Reply rate</th><th>Good</th><th>Negative</th><th>Mentions</th><th>PRs</th></tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.repo_id}>
              <td data-label="Repository"><Link href={`/repos/${row.repo_id}`} className="font-mono text-xs underline">{row.repo_full_name}</Link></td>
              <td data-label="Comments" className="font-mono tabular">{row.first_contacts}</td>
              <td data-label="Reply rate" className="font-mono tabular text-forest">{formatPercent(row.engagement_rate)}</td>
              <td data-label="Good signals" className="font-mono tabular text-forest">{row.good_signals}</td>
              <td data-label="Negative signals" className="font-mono tabular text-oxblood">{row.negative_signals}</td>
              <td data-label="Mentions" className="font-mono tabular">{row.mentions}</td>
              <td data-label="PRs" className="font-mono tabular">{row.prs_raised} raised / {row.prs_merged} merged</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function SignalBadge({ signal }: { signal?: string | null }) {
  const tone = signal === "explicit_go_ahead" || signal === "positive_feedback"
    ? "green"
    : signal === "reputation_warning" || signal === "policy_objection" || signal === "rejected"
      ? "red"
      : signal === "bot"
        ? "navy"
        : "gray";
  return <span className={`badge ${tone}`}>{signal ? signal.replaceAll("_", " ") : "unclassified"}</span>;
}

function ActionBadge({ action }: { action?: string | null }) {
  const tone = action === "open_pr" ? "green" : action === "pause_repo" ? "red" : action === "review_reply" ? "navy" : "gray";
  return <span className={`badge ${tone}`}>{action ? action.replaceAll("_", " ") : "none"}</span>;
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
