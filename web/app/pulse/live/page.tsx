"use client";

import { useCallback, useEffect, useRef, useState } from "react";

type Narration = {
  run_id?: number;
  stage?: string | null;
  level?: string | null;
  category?: string | null;
  icon?: string | null;
  text: string;
  repo?: string | null;
  issue_num?: number | null;
  ts?: string | null;
  id?: number;
};

const MAX_EVENTS = 300;
const BOTTOM_SLACK_PX = 96;

const CATEGORY_COLOR: Record<string, string> = {
  search: "text-navy",
  fetch: "text-navy",
  health: "text-forest",
  profile: "text-ink",
  code: "text-ink",
  patterns: "text-ink",
  nobrainer: "text-forest",
  issue: "text-ink",
  repro: "text-forest",
  comment: "text-navy",
  post: "text-forest",
  wait: "text-gray-600",
  fix: "text-navy",
  validate: "text-navy",
  pr: "text-forest",
  traction: "text-navy",
  warn: "text-oxblood",
  done: "text-forest",
  info: "text-gray-600",
};

function toneFor(event: Narration): string {
  if (event.level === "error") return "text-oxblood";
  if (event.level === "warning") return "text-amber";
  return CATEGORY_COLOR[event.category ?? ""] ?? "text-ink";
}

function clockOf(ts?: string | null): string {
  if (!ts) return "--:--:--";
  const at = new Date(ts);
  return Number.isNaN(at.getTime()) ? "--:--:--" : at.toLocaleTimeString([], { hour12: false });
}

export default function PulseLivePage() {
  const [events, setEvents] = useState<Narration[]>([]);
  const [connected, setConnected] = useState(false);
  const [atBottom, setAtBottom] = useState(true);
  const [attempt, setAttempt] = useState(0);
  const bottomRef = useRef<HTMLDivElement | null>(null);
  const atBottomRef = useRef(true);

  useEffect(() => {
    const onScroll = () => {
      const scrolled = window.innerHeight + window.scrollY;
      const stuck = scrolled >= document.documentElement.scrollHeight - BOTTOM_SLACK_PX;
      atBottomRef.current = stuck;
      setAtBottom(stuck);
    };
    onScroll();
    window.addEventListener("scroll", onScroll, { passive: true });
    window.addEventListener("resize", onScroll);
    return () => {
      window.removeEventListener("scroll", onScroll);
      window.removeEventListener("resize", onScroll);
    };
  }, []);

  useEffect(() => {
    // Same private origin as the desktop live page; the rewrite proxies to the API.
    const source = new EventSource("/api/v1/live");
    source.addEventListener("narration", (event) => {
      try {
        const parsed = JSON.parse((event as MessageEvent).data) as Narration;
        setEvents((prev) => {
          const next = [...prev, parsed];
          return next.length > MAX_EVENTS ? next.slice(next.length - MAX_EVENTS) : next;
        });
      } catch {
        // A malformed frame should never take the stream down.
      }
    });
    source.onopen = () => setConnected(true);
    source.onerror = () => setConnected(false);
    return () => source.close();
  }, [attempt]);

  useEffect(() => {
    if (!atBottomRef.current) return;
    bottomRef.current?.scrollIntoView({ block: "end" });
  }, [events]);

  const jumpToLatest = useCallback(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, []);

  return (
    <div className="space-y-3">
      <div className="flex items-center gap-2 text-xs">
        <span className="pulse-dot" data-state={connected ? "on" : "off"} aria-hidden="true" />
        <span className={connected ? "text-forest" : "text-oxblood"}>
          {connected ? "connected" : "disconnected"}
        </span>
        <span className="ml-auto font-mono text-gray-600 tabular">{events.length}</span>
        {!connected ? (
          <button
            type="button"
            className="btn secondary"
            style={{ minHeight: 32, padding: "4px 10px" }}
            onClick={() => setAttempt((n) => n + 1)}
          >
            Reconnect
          </button>
        ) : null}
      </div>

      {events.length === 0 ? (
        <p className="card text-sm text-gray-600">
          Waiting for activity… the stream fills in as the agent works.
        </p>
      ) : (
        <ul className="pulse-stream space-y-2">
          {events.map((event, index) => (
            <li
              key={`${event.id ?? event.run_id ?? "e"}-${index}`}
              className={`min-w-0 text-sm leading-snug ${toneFor(event)}`}
            >
              <span className="mr-2 font-mono text-[11px] text-gray-600 tabular">
                {clockOf(event.ts)}
              </span>
              {event.icon ? <span className="mr-1">{event.icon}</span> : null}
              <span>{event.text}</span>
              {event.repo ? (
                <span className="ml-1 font-mono text-[11px] text-gray-600">
                  {event.repo}
                  {event.issue_num ? `#${event.issue_num}` : ""}
                </span>
              ) : null}
            </li>
          ))}
        </ul>
      )}

      <div ref={bottomRef} />

      {!atBottom && events.length > 0 ? (
        <button type="button" className="btn pulse-jump" onClick={jumpToLatest}>
          Jump to latest ↓
        </button>
      ) : null}
    </div>
  );
}
