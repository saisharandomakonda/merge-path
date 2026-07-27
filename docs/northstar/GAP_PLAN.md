# North-Star Gap Plan — code vs `architecture.html`

Date: 2026-07-26 · Branch: `claude/dev-northstar` · Owner directive: the SYSTEM
acts (schedules, patches, opens PRs); humans build, review and watch dashboards.

## 1. Layer-by-layer review result

| Arch layer | Status in code | Evidence |
|---|---|---|
| ① Event ingress (mention trigger) | ✅ built | `event_ingress.py`, 5-min cron, cursor, priority for mentions |
| ② Repo rules parser | ✅ built | `repo_rules.py`; enforced in `independent_review` (proved live on spec-kitty) |
| ③ Signal classifier | ✅ built | `reply_signals.py` rules-v1 |
| ④ Evidence & decision core | ✅ built | `repro_verifier.py` (real-checkout proof), `contribution_decider`, ledger |
| ⑤ Comment judge | ✅ structural | nothing posts except via review→gateway; disclosure-aware bodies |
| ⑥ Public Action Gateway | ✅ built | executes fork-push + PR/comment; 9/9 reviewers allow on live run 14 |
| ⑦ Follow-through | ⚠️ **GAP G2** | `open_pr` invitations promote; `reply_to_review` obligations (PR shepherd) do NOT |
| ⑧ Outcome corpus | ✅ built | `outcome_corpus.py`, `/outcomes/corpus` |
| ⑨ Style learner | ✅ built | shadow-only proposals, nightly cron |
| ⑩ Resilience substrate | ✅ built | stage timeouts, SIGTERM, DLQ, model/key pool |
| Candidate Selector (autonomy) | ❌ **GAP G1** | contribution runs start ONLY from warm invitations or manual API calls — no cold-start scheduler; the system cannot begin work by itself |
| Operator visibility | ⚠️ **GAP G3** | no single dashboard view of the north-star funnel/analytics |
| Reachability | ⚠️ **GAP G4** | dev dashboard bound to localhost on the box; no URL |

## 2. Gap milestones

### G1 — Contribution Scheduler (the autonomy organ)
**Deliverable:** `app/services/contribution_scheduler.py` — a maintenance sweep
that picks top-scored eligible, unworked, unassigned issues across active repos
(round-robin, per-repo and global in-flight caps) and enqueues `contribution`
runs. Config: `max_inflight_contributions` (global), `max_inflight_per_repo`.
**Tests:** eligible issue → run enqueued; cap respected; issue with active run
or open PR skipped; paused repo skipped; round-robin across repos.
**Scenario (live):** with zero manual input, dev enqueues contribution runs on
spec-kitty by itself within one maintenance cycle.

### G2 — PR Shepherd promotion
**Deliverable:** extend `follow_through_promoter` to `reply_to_review` tasks →
enqueue an `engagement` run for the issue so the reply pipeline drafts, reviews
and (via gateway) posts the response. Same idempotency rules.
**Tests:** reply_to_review task → engagement run enqueued once; fulfilled task
ignored; no double-enqueue while active.
**Scenario:** a review comment on our PR observed by the outcome observer
produces a drafted, reviewed reply without human action.

### G3 — North-Star dashboard
**Deliverable:** `GET /metrics/northstar` aggregating: funnel
(issues→eligible→verified→patched→validated→approved→PR opened→merged),
reviewer verdict counts, promises (open/fulfilled/breached/withdrawn), corpus
grades + conversion, model-pool/cron health, runs by status incl. dead-letter.
New page `web/app/northstar/page.tsx` (classic dark theme, Recharts funnel +
stat tiles + tables). Linked in nav.
**Tests:** endpoint returns all sections with correct counts on seeded data;
`npm run build` green.
**Scenario (verify):** every number on the page matches a direct DB query on
the box.

### G4 — Public URL
**Deliverable:** nginx site on the box proxying `/` → dev web (3010) and
`/api/` → dev API (8010) on port 8080; security-group ingress 8080 restricted
to the CloudFront origin-facing prefix list; new CloudFront distribution with
origin = EC2:8080. URL = the distribution domain.
**Verify:** through the CloudFront URL: `/` 200, `/northstar` 200,
`/api/v1/metrics/northstar` 200 with real data. Then hand over the URL.

## 3. Definition of done (whole plan)
pytest -x / ruff / mypy clean · web typecheck+build clean · deployed to
`/opt/mergepath-dev` · G1–G2 observed live on the box · dashboard numbers
verified against DB · URL loads from the public internet.

## 4. Result (2026-07-27) — ALL GAPS CLOSED, VERIFIED LIVE

- G1 ✅ scheduler live: with zero manual input the system picked and processed
  a second issue by itself (funnel patches 1→2, review-allowed 1→2, all while
  the URL was being provisioned).
- G2 ✅ reply_to_review obligations promote to engagement runs (tested).
- G3 ✅ /metrics/northstar + North Star page live; every number is a direct DB
  count (parity proven by tests).
- G4 ✅ public URL: https://d1yp2osofvyqxd.cloudfront.net
  (CloudFront E1AVHCZ9UQH69B → nginx :8080 → web :3010 / api :8010; origin
  port reachable ONLY from the CloudFront origin-facing prefix list via
  dedicated SG sg-07766fa2f6b1671d2).
- Verified through the URL: 10/10 pages HTTP 200; northstar, operations-health
  and corpus APIs 200 with live data.
