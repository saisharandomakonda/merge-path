# End-to-End QA / UAT Plan — north-star system

Date: 2026-07-27 · Everything verified through the PUBLIC URL where possible.
Principle: the SYSTEM acts on its own cadence; QA observes, never hand-fires.

## Suites

| ID | Suite | How verified | Status at plan time |
|----|-------|--------------|---------------------|
| Q1 | Unit/static: pytest -x, ruff, mypy, web typecheck+lint+build | CI-style run on the deploy SHA | ✅ green |
| Q2 | Deploy parity: box SHA == origin tip; alembic head; 4 services active | SSM | to run |
| Q3 | Dashboard UAT via URL: all pages 200; northstar numbers == direct DB counts (same instant) | curl + SSM | partial (pages 200 done) |
| Q4 | **Live logs**: /live page streams events through nginx+CloudFront (SSE must not be buffered) | curl -N through URL | to run — **suspected broken (nginx buffering)** |
| Q5 | Autonomy: scheduler starts work with no human input | observed live (funnel 1→2) + re-check maintenance journal | ✅ observed, re-verify |
| Q6 | Reply trigger: event-ingress cron runs, cursor stored, matched issues re-polled | worker journal + settings_kv cursor | to run |
| Q7 | **Action execution**: allowed proposals are queued and EXECUTED by the system (comment/PR posted by the worker, recorded in public_actions with github_url) | **FAILED — no executor exists in the codebase (nothing calls the gateway)** | fix then observe |
| Q8 | Promises/withdrawals sweeps run in maintenance | maintenance result payload | to run |
| Q9 | Resilience live: DLQ counts surface; no stuck 'running' runs after restart | northstar API + journal | to run |

## Fixes required before UAT can pass

### F1 — Outbox action executor (blocks Q7; root cause of "system can't post")
`app/services/action_executor.py`: maintenance sweep that
1. for each proposal with status `allowed` and no outbox row: build freshness
   from its evidence bundle and `queue_public_action`;
2. for each `public_actions` row in status `requested`: call
   `execute_public_action` (idempotent, review re-checked inside the gateway).
Config `action_executor_enabled` (default true on dev). Unit tests: allowed →
queued → executed via stubbed gateway; blocked/human_review never queued;
failed execution recorded, not retried hot.

### F2 — SSE through the proxy (blocks Q4)
nginx dev site: `proxy_buffering off`, `proxy_cache off`,
`proxy_set_header Connection ''`, `proxy_http_version 1.1` for `/api/` so
EventSource streams reach the browser through CloudFront.

## Exit criteria
Q1–Q9 all pass, with Q7 evidenced by a `public_actions` row in status
`succeeded` carrying a real `github_url`, created by the WORKER (no manual
trigger anywhere in the chain).
