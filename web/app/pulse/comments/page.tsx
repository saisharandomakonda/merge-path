"use client";

import { useInfiniteQuery } from "@tanstack/react-query";
import { useEffect, useMemo, useRef } from "react";

import { api } from "@/lib/api";
import { relativeTime } from "@/lib/relative-time";
import type { PulseComment, PulseCommentsPage } from "@/lib/types";

const PAGE_SIZE = 30;

function fetchPage(before: number | null): Promise<PulseCommentsPage> {
  const params = new URLSearchParams({ limit: String(PAGE_SIZE) });
  if (before !== null) params.set("before", String(before));
  return api<PulseCommentsPage>(`/pulse/comments?${params.toString()}`);
}

function StateBadge({ state }: { state: PulseComment["state"] }) {
  if (state === "removed") {
    return <span className="badge red">removed by maintainer</span>;
  }
  if (state === "failed") {
    return (
      <span className="badge" style={{ borderColor: "#8c641b", color: "#FBBF24" }}>
        not delivered
      </span>
    );
  }
  return null;
}

function Pill({ children }: { children: React.ReactNode }) {
  return <span className="badge gray">{children}</span>;
}

function CommentCard({ comment }: { comment: PulseComment }) {
  return (
    <article className="min-w-0">
      <a
        href={comment.url}
        target="_blank"
        rel="noopener noreferrer"
        className="block min-w-0 rounded-md border border-edge bg-surface px-3 py-3 no-underline"
      >
        <div className="flex min-w-0 items-baseline gap-2">
          <span className="min-w-0 truncate text-sm font-semibold text-ink">{comment.repo}</span>
          <span className="shrink-0 font-mono text-xs text-gray-600">#{comment.issue_number}</span>
          <span className="ml-auto shrink-0 text-xs text-gray-600">
            {relativeTime(comment.posted_at)}
          </span>
        </div>
        <p className="mt-1 truncate text-xs text-gray-600">{comment.issue_title}</p>

        {comment.state !== "live" ? (
          <p className="mt-2">
            <StateBadge state={comment.state} />
          </p>
        ) : null}

        <p className="pulse-prose mt-2 text-sm leading-relaxed text-ink">{comment.body}</p>

        {comment.replies > 0 || comment.mentions > 0 ? (
          <div className="mt-3 flex flex-wrap gap-2">
            {comment.replies > 0 ? (
              <Pill>
                {comment.replies} {comment.replies === 1 ? "reply" : "replies"}
              </Pill>
            ) : null}
            {comment.mentions > 0 ? (
              <Pill>
                {comment.mentions} {comment.mentions === 1 ? "mention" : "mentions"}
              </Pill>
            ) : null}
          </div>
        ) : null}
      </a>

      {comment.last_reply_excerpt ? (
        <blockquote className="ml-4 mt-2 border-l-2 border-edge pl-3 text-xs text-gray-600">
          {comment.last_reply_author ? (
            <span className="font-mono text-gray-500">{comment.last_reply_author}: </span>
          ) : null}
          {comment.last_reply_excerpt}
        </blockquote>
      ) : null}
    </article>
  );
}

export default function PulseCommentsPage() {
  const query = useInfiniteQuery({
    queryKey: ["pulse", "comments"],
    queryFn: ({ pageParam }) => fetchPage(pageParam),
    initialPageParam: null as number | null,
    getNextPageParam: (lastPage: PulseCommentsPage) => lastPage.next_before ?? null,
    refetchInterval: 60_000,
  });

  const { fetchNextPage, hasNextPage, isFetchingNextPage } = query;
  const sentinelRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const node = sentinelRef.current;
    if (!node || !hasNextPage || isFetchingNextPage) return;
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) void fetchNextPage();
      },
      { rootMargin: "320px 0px" },
    );
    observer.observe(node);
    return () => observer.disconnect();
  }, [fetchNextPage, hasNextPage, isFetchingNextPage]);

  const items = useMemo(
    () => query.data?.pages.flatMap((page) => page.items) ?? [],
    [query.data],
  );

  if (query.isLoading) {
    return <p className="text-sm text-gray-600">Loading…</p>;
  }

  if (query.isError) {
    return (
      <div className="space-y-3" role="alert">
        <p className="text-sm text-oxblood">Comments could not be loaded.</p>
        <button className="btn secondary" onClick={() => query.refetch()}>
          Retry
        </button>
      </div>
    );
  }

  if (items.length === 0) {
    return (
      <div className="card text-sm text-gray-600">
        Nothing posted yet. Comments the agent leaves on upstream issues show up here.
      </div>
    );
  }

  return (
    <div className="space-y-3">
      {items.map((comment) => (
        <CommentCard key={comment.id} comment={comment} />
      ))}

      <div ref={sentinelRef} aria-hidden="true" />

      {isFetchingNextPage ? (
        <div className="flex justify-center py-4" role="status" aria-label="Loading more comments">
          <span className="pulse-spinner" />
        </div>
      ) : hasNextPage ? (
        <div className="flex justify-center py-2">
          <button className="btn secondary" onClick={() => void fetchNextPage()}>
            Load more
          </button>
        </div>
      ) : (
        <p className="py-4 text-center text-xs text-gray-600">That&apos;s everything</p>
      )}
    </div>
  );
}
