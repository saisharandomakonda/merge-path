# Milestone 0 — Truthful Baseline and Freeze

**Captured:** July 20, 2026 IST
**Implementation branch:** `codex/m0-truthful-baseline`
**Live-state impact:** none; every AWS, CloudFront, API, and EC2 check was read-only.

## Decision

The accepted architecture is the target. The deployed comment-first runtime is
historical behavior, not the foundation for new public actions. Local work now
fails closed for every GitHub mutation while read-only discovery, observation,
replay, patch preparation, tests, and dashboard development continue.

Machine-readable evidence lives in:

- `build_docs/baselines/m0_runtime_snapshot.json`;
- `build_docs/baselines/m0_prompt_manifest.json`; and
- the existing migration-0007 reply corpus in the production database. Raw
  production comments and credentials are intentionally not copied into Git.

## Verified deployment baseline

| Area | Verified state |
|---|---|
| AWS | Profile `codex-cli`; deployment in `us-east-1` even though the profile default is `ap-south-1` |
| CloudFormation | `mergepath-private-dashboard`, `UPDATE_COMPLETE` |
| CloudFront | `E16NSOWTNUWWH7`, deployed, public access, dashboard HTTP 200 |
| Health | `/health` and `/api/v1/operations/health` return 200 |
| EC2 checkout | `/opt/mergepath`, branch `codex/comment-mode-hardening`, commit `337476e2e5ea930509fa1d399d5e27f31454392c` |
| Services | API, web, worker, nginx, and Redis are active |
| Worktree | Only generated `web/tsconfig.tsbuildinfo` plus an untracked backup directory |

The running policy remains `commenting` with automatic engagement enabled. It
posted 10 comments in the preceding 24 hours. This milestone does not deploy or
change that runtime because the requested sequence is local build and soak
first.

Public CloudFront access is recorded here as the current state, not the target
security posture. The future operator control surface must not be deployed
until an authenticated boundary is in place.

## Outcome baseline

| Outcome | Count |
|---|---:|
| Repositories | 149 |
| First-contact comments | 700 |
| Conversations started | 161 |
| Human-engaged comments | 157 |
| Maintainer-engaged comments | 83 |
| Maintainer-positive outcomes | 80 |
| Declined outcomes | 19 |
| Unanswered | 539 |
| PRs raised | 0 |
| PRs merged | 0 |

The diagnostic conclusion is unchanged: activity did not become contribution.
Comment count is not a success metric in the new system.

## Current GitHub write inventory

| Mutation | Production caller | Existing boundary | M0 state |
|---|---|---|---|
| Issue comment | `comment_planner.py`, `discussion_engager.py` | `GitHubClient.create_issue_comment` | Blocked by the environment-only master switch |
| Pull request | `pr_writer.py` | `GitHubClient.create_pull` | Blocked; draft may still persist locally |
| Fork creation | `promote_pool.py` | `GitHubClient.fork_repo` | Blocked |
| Branch push | `git_ops.py` | `_commit_and_push` | Local commit allowed; remote push blocked |

`GitHubClient._request` rejects every non-read HTTP method before network I/O
unless `GITHUB_WRITES_ENABLED=true`. Git pushes independently consult the same
switch. This is the process-level kill switch, not the future per-proposal
authorization gateway.

## Local defaults

- `GITHUB_WRITES_ENABLED=false`
- `AUTO_ENGAGE_AFTER_ONBOARDING=false`
- `DISCUSSION_ENGAGER_ENABLED=false`
- read-only GitHub calls remain enabled;
- local branches, patches, tests, evidence, replay, and shadow decisions remain
  enabled; and
- execution concurrency stays bounded for machine stability, not as a daily
  contribution quota.

## Contract drift found and resolved in M0

The old checklists mixed JWT, Celery, PostgreSQL, mandatory first-contact
comments, and direct PR creation with the actual single-user FastAPI, ARQ,
SQLite, contribution-first architecture. M0 contract tests prohibit those
obsolete runtime claims from re-entering canonical implementation guidance.

## Baseline validation

- complete backend suite: **313 passed** in 238 seconds;
- repo-wide Ruff gate: **passed**;
- mypy application gate: **passed, 86 source files**;
- frontend unit suite: **3 passed**;
- frontend TypeScript and ESLint gates: **passed**; and
- optimized Next.js production build: **passed, 16 routes generated**.

The initial pre-change backend command exceeded a five-minute wrapper ceiling.
It was correctly recorded as a timeout, then rerun after M0 with a larger
window; the authoritative post-change result is the 313-test pass above.

## M0 exit

M0 exits only when documentation contract tests pass, the write switch is
fail-closed, the prompt/runtime manifests validate, unrelated audit artifacts
remain excluded, and the full validation results are recorded truthfully.
