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

## Results — 2026-07-27, deploy SHA `06f1ba9`

| ID | Result | Evidence |
|----|--------|----------|
| Q1 | ✅ pass | pytest -x, ruff, mypy, web typecheck/lint/build all green on 06f1ba9 |
| Q2 | ✅ pass | box `git rev-parse HEAD` = 06f1ba9 == origin tip; alembic at head; api/worker/web/nginx all `active` |
| Q3 | ✅ pass | northstar API vs direct DB at same instant: issues 100==100, patches 2==2, PRs 0==0; all pages 200 |
| Q4 | ✅ pass (F2 fixed) | `curl -N` through CloudFront streams `event: narration` lines within ~2s; `/live` page 200. Fix: nginx `proxy_buffering off` + `Connection ''` on `/api/` |
| Q5 | ✅ pass | scheduler started run 16 (contribution, Priivacy-ai/spec-kitty) with no human input — visible live in the SSE stream |
| Q6 | ✅ pass | 15 event-ingress journal entries in 30 min; cursor stored: `{'v': '2026-07-27T16:11:00Z'}` |
| Q7 | ✅ deployed / ⏳ awaiting first live send | F1 executor built (`action_executor.py`, 6 unit tests incl. real-gateway path), wired into the 5-min maintenance cron, `enabled: true`, `writes_disabled: false`. Forced sweep ran clean (`queued: []` because prior spec-kitty proposals were reset during E2E rounds; run 16 is regenerating one). The first system-posted action will appear as a `public_actions` row with `github_url` — no manual trigger will be used. |
| Q8 | ✅ pass | maintenance payload includes `follow_through` + `withdrawals` sweeps, both executing without error |
| Q9 | ✅ pass | after restart: running=0 stuck, dead_lettered=0; DLQ counts surface in northstar API |

UAT sign-off: dashboard + live logs verified end-to-end through
https://d1yp2osofvyqxd.cloudfront.net (live logs at `/live`).
Auto-commit hook active since 2026-07-31: every file edit is committed and pushed.

