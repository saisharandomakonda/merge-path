"use client";

import { useEffect, useMemo, useRef, useState } from "react";

type Narration = {
  run_id: number;
  stage: string | null;
  level: string;
  category: string;
  icon: string;
  text: string;
  repo?: string | null;
  issue_num?: number | null;
  ts?: string | null;
  id?: number;
};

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

export default function LivePage() {
  const [events, setEvents] = useState<Narration[]>([]);
  const [paused, setPaused] = useState(false);
  const [filter, setFilter] = useState<string>("");
  const [connected, setConnected] = useState(false);
  const bottomRef = useRef<HTMLDivElement | null>(null);
  const pausedRef = useRef(paused);
  pausedRef.current = paused;

  useEffect(() => {
    // Bypass the Next.js dev proxy for SSE (it buffers `text/event-stream`).
    // Backend already has CORS for localhost:3000, so direct connect is fine.
    const apiBase = process.env.NEXT_PUBLIC_API_BASE || "http://localhost:8000";
    const es = new EventSource(`${apiBase}/api/v1/live`);
    es.addEventListener("narration", (e) => {
      if (pausedRef.current) return;
      try {
        const ev = JSON.parse((e as MessageEvent).data) as Narration;
        setEvents((prev) => {
          const next = [...prev, ev];
          // keep last 500 for memory
          return next.length > 500 ? next.slice(next.length - 500) : next;
        });
      } catch {}
    });
    es.onopen = () => setConnected(true);
    es.onerror = () => setConnected(false);
    return () => es.close();
  }, []);

  useEffect(() => {
    if (paused) return;
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [events, paused]);

  const repos = useMemo(() => {
    const set = new Set<string>();
    for (const e of events) if (e.repo) set.add(e.repo);
    return Array.from(set).sort();
  }, [events]);

  const shown = useMemo(
    () => (filter ? events.filter((e) => e.repo === filter) : events),
    [events, filter],
  );

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl">Live commentary</h1>
          <p className="text-sm text-gray-600 mt-1">
            What the bot is doing, right now, in plain English.
            {connected ? (
              <span className="ml-2 badge green">connected</span>
            ) : (
              <span className="ml-2 badge red">disconnected</span>
            )}
          </p>
        </div>
        <div className="flex items-center gap-2">
          <select
            className="input"
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
            style={{ width: 220 }}
          >
            <option value="">All repos</option>
            {repos.map((r) => (
              <option key={r} value={r}>
                {r}
              </option>
            ))}
          </select>
          <button
            className={`btn ${paused ? "" : "secondary"}`}
            onClick={() => setPaused((p) => !p)}
          >
            {paused ? "Resume" : "Pause"}
          </button>
          <button
            className="btn secondary"
            onClick={() => setEvents([])}
            title="Clear screen (won't affect server-side history)"
          >
            Clear
          </button>
        </div>
      </div>

      <div className="card" style={{ minHeight: 480 }}>
        {shown.length === 0 ? (
          <p className="text-sm text-gray-600">
            Waiting for activity… run discovery or trigger a pipeline to see the bot in action.
          </p>
        ) : (
          <ul className="space-y-1">
            {shown.map((e, idx) => (
              <li
                key={`${e.id ?? e.run_id}-${idx}`}
                className={`text-sm leading-snug flex gap-3 ${CATEGORY_COLOR[e.category] || "text-ink"}`}
              >
                <span className="text-xs text-gray-600 font-mono shrink-0" style={{ minWidth: 64 }}>
                  {e.ts ? new Date(e.ts).toLocaleTimeString() : ""}
                </span>
                <span className="shrink-0">{e.icon}</span>
                <span className="flex-1">{e.text}</span>
                {e.run_id ? (
                  <a
                    href={`/runs/${e.run_id}`}
                    className="text-xs text-gray-600 underline shrink-0"
                  >
                    run {e.run_id}
                  </a>
                ) : null}
              </li>
            ))}
            <div ref={bottomRef} />
          </ul>
        )}
      </div>
    </div>
  );
}
