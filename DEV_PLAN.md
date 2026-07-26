# Dev North-Star Plan (branch: claude/dev-northstar)

Owner-approved directives (2026-07-26):
- Follow `architecture.html` exactly. One amendment, owner-ordered: **no fixed global
  actions/day cap** — volume is gated by quality (judge) and per-repo cadence only.
- **Live from day one. No shadow / dry-run / mock modes.**
- Model pool with fallback on rate-limit; "no progress" is a failure state.
- Territory split: dev owns reply-triggered work + new repos; prod (EC2 legacy
  commenting bot) keeps its first-contact pool until retired. Single-writer per thread.
- Deliverables and outcomes must be measured (metrics in architecture.html §9).

## Reality map: architecture.html zones → this codebase

| Zone | Layer | Status on this branch |
|---|---|---|
| Sensing ① | Event ingress | EXISTS: `engagement_poller` (poll-based). Later: notifications API for true mentions. |
| Sensing ② | Repo rules parser | MISSING (WP5) |
| Decision ③ | Signal classifier | EXISTS: `reply_signals.py` rules-v1 (go-ahead/rejection/reputation-warning/etc.) |
| Decision ④ | Evidence & decision core | EXISTS: `action_ledger`, `contribution_decider`, `independent_review` |
| Decision ⑤ | Comment judge | PARTIAL: independent review + style critic exist for proposals (WP4 extends) |
| Action ⑥ | Public Action Gateway | **STUB — `execute_public_action` raises unconditionally. WP1.** |
| Follow-through ⑦ | Promotion path | EXISTS up to enqueue (`_promote_engaged` → `issue_fix`); dies at the stub gateway. Promise registry MISSING (WP3). |
| Learning ⑧⑨ | Corpus + learner | MISSING (WP6) |
| Substrate ⑩ | Resilience/model pool | MISSING (WP2) |

## Work packages (each = reviewable commit block on this branch)

- **WP1 — Activate the Public Action Gateway.** Implement real execution for the
  outbox actions (issue comment, thread reply, fork, branch push, PR open) through
  `github_client`, idempotent via the ledger's stable keys, full audit rows.
  Writes controlled by the existing env switch (`GITHUB_WRITES_ENABLED=true` on dev).
  Outcome measure: first real PR posted on a warm thread by dev.
- **WP2 — Resilience substrate.** Wire `STAGE_TIMEOUTS_SECONDS` (currently dead),
  SIGTERM child cleanup, DLQ + backoff retry, **model pool**: Codex CLI → OpenAI API
  → configured model list, per-model circuit breaker, rotate on 429/limit. Outcome:
  zero stalled runs in a week of operation.
- **WP3 — Promise registry + SLAs.** Every public commitment tracked; reply ≤ 48 h,
  promised PR ≤ 7 d, breach → auto-drafted withdrawal through judge + gateway.
  Outcome: broken-promises-outstanding = 0.
- **WP4 — Comment judge hardening.** No unjudged text through the gateway; a
  commitment is postable only if its fix run is already queued. Outcome: judge
  approval rate tracked; bad-comment rate < 5%.
- **WP5 — Repo rules parser.** CONTRIBUTING/templates/labels → per-repo rules object
  consulted by decider + judge. Outcome: zero posts that violate a repo's stated rules.
- **WP6 — Corpus + learner (guarded).** Joined view of every action's full arc,
  nightly grading, rubric candidates via replay → owner approval → canary.
- **WP7 — Deploy dev to EC2** beside prod (own service, port, DB; hourly read-only
  copy of prod DB), writes ON, territory split enforced by config. Deployed via SSM.

Order: WP1 → WP2 → WP7 (live fast) → WP3 → WP4 → WP5 → WP6.

## Definition of done per WP
pytest -x, ruff, mypy clean; migration if schema changed; outcome metric wired into
`/metrics` or dashboard; entry ticked here with commit SHA.

| WP | Status | Commit |
|---|---|---|
| WP1 | done (gateway live path) | see git log |
| WP2 | done (timeouts, SIGTERM, DLQ, model pool) | see git log |
| WP3 | done (promoter; auto-withdrawal deferred to WP4) | 4cf9e32 |
| WP4 | partial (judge structural via review chain; TODO auto-withdrawal drafting for escalated obligations — needs minimal evidence-bundle design) | |
| WP5 | done (parser + review enforcement + onboarding sync) | 23ae707 |
| WP6 | done (corpus + grading + /outcomes/corpus; learner=post-deploy) | |
| WP7 | pending | |

## Milestones (owner directive 2026-07-26: build everything, test E2E real)

- **M-A Resilient core** = WP2. E2E proof: kill worker mid-run → run resumes; force a
  429/limit → model pool rotates; hung stage → timeout kills it; failed run lands in DLQ.
- **M-B Follow-through live** = WP3 promise registry + WP4 judge hardening. E2E proof:
  a positive reply signal auto-promotes → fix run → judged → gateway executes.
- **M-C Rules + real-world E2E** = WP5 rules parser + full-pipeline E2E against a REAL
  GitHub repo pair (saisharan0103-owned upstream+fork first: real issue → evidence →
  patch → review → REAL PR opened → traction observed). Then warm-thread PRs.
- **M-D Deploy** = WP7 dev service on EC2 beside prod via SSM, writes ON, territory
  split config. E2E proof: dev posts a real reply + real PR from the box.
- **M-E Learning** = WP6 corpus + grading + learner with guarded promotion.

E2E policy: real GitHub, no mocks (owner directive). First real writes target
owner-controlled repos, then the 120 warm third-party threads.

## WP7 deploy design (decided)
- /opt/mergepath-dev on the EC2, branch claude/dev-northstar, own venv.
- Own SQLite (/opt/mergepath-dev/data/dev.db), own redis DB index (…/1), API port 8010.
- GITHUB_WRITES_ENABLED=true on dev only. Legacy comment paths are draft-only on this
  branch (m0 neutering), so dev cannot double-post prod's territory; only the gateway writes.
- systemd units: mergepath-dev-api, mergepath-dev-worker.
- E2E target: onboard Priivacy-ai/spec-kitty (upstream) + saisharan0103/spec-kitty (fork);
  drive contribution runs for issues #2878/#2879 (maintainer-confirmed, owner-approved)
  through evidence → review → gateway → REAL PR. That is the M-C proof.
