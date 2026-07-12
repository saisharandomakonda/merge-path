# Mergepath Flow

This describes the current code path, not the older product sketch.

## 1. Processes

`npm run dev` starts three host processes:

- `dev:api` - FastAPI at `localhost:8000`
- `dev:worker` - ARQ worker using `app.pipeline.worker.WorkerSettings`. No `--watch` on
  Windows — arq's reloader uses `SIGUSR1` which doesn't exist on Windows and crashes
  the worker. Restart the worker manually after edits to `app/services/*` or
  `app/pipeline/*`.
- `dev:web` - Next.js at `localhost:3000`

Memurai must already be running as the Redis-compatible broker on
`redis://127.0.0.1:6379/0`. `npm run dev:redis` checks the Windows service
status.

## 2. Startup

FastAPI loads `.env` through `app/config.py`, configures logging, runs
`alembic upgrade head`, creates `data/mergepath.db` if needed, and seeds one
local user. There is no JWT or login gate. API handlers use that seeded user.

SQLite runs with WAL, `synchronous=NORMAL`, a 30 second busy timeout, and foreign
keys enabled.

## 3. Frontend To API

The web app calls `/api/v1/*` through `web/lib/api.ts`. Next.js rewrites those
requests to the backend URL from `NEXT_PUBLIC_API_BASE`, defaulting to
`http://localhost:8000`.

The sidebar exposes Dashboard, Live, Repos, Discovery, Scores, Issues, PRs,
Strategy, Activity, and Settings. A mode badge in the sidebar and a banner in
the main content area show the current operating mode (see §3a).

### 3a. Operating modes

`operating_mode` is stored in `settings_kv` (hot-swappable from Settings):

- **commenting** (default): the bot fetches, reproduces, posts first-contact
  comments, runs the engagement poller, and runs the discussion engager. It
  **does not open PRs** — `enqueue_run` rejects `issue_fix` and
  `no_brainer_fix` with `ModeGateError`, which surfaces as HTTP 409
  `mode_blocked` from `/issues/{id}/retry` and `/fast-track`. The engagement
  poller still promotes engaged issues but skips the fix queue.
- **dev**: full pipeline. PRs may be opened on engaged issues.

### 3b. Live commentary

`/live` (page) subscribes to `/api/v1/live` (SSE). Every log event the workers
emit is republished to the `live:global` Redis channel by `log_bus.emit_log`;
the endpoint runs each through `app.services.narrator.narrate`, which turns
raw stage/message pairs into friendly one-liners with a category icon
(🔎 search, 🔬 repro, 💬 comment, 📨 posted, ⚠️ warn, ✅ done…). Internal
noise is filtered out. On connect the page replays the most recent ~40
narratable events.

## 4. Adding A Repository

Manual path:

1. User opens `/repos` and clicks `Add repo`.
2. UI posts `upstream_url` and `fork_url` to `POST /api/v1/repos`.
3. Backend parses both GitHub URLs.
4. `GitHubClient` fetches upstream and fork metadata.
5. Backend verifies the fork points at the upstream and rejects archived repos.
6. A `repositories` row is created.
7. `enqueue_run(... kind="onboarding")` creates a `pipeline_runs` row.
8. The run is queued through ARQ. If ARQ/Redis is unavailable, it falls back to
   an inline background thread.

Discovery path:

1. User opens `/discovery` or clicks auto-fetch on `/repos`.
2. `POST /api/v1/discovery/refresh` searches GitHub with saved filters.
3. Results land in `discovered_repositories`.
4. Promotion calls GitHub fork API, creates a `repositories` row, marks the pool
   row promoted, and starts onboarding.
5. The ARQ worker also has a daily discovery cron at 09:00.

## 5. Onboarding Pipeline

`app.pipeline.orchestrator.run_pipeline_sync` drives the state machine. A run
moves from `pending` to `running`, records each stage, emits logs, and finishes
as `succeeded`, `failed`, `abandoned`, or `cancelled`.

Onboarding and rescan stages:

1. `fetch_metadata` - fetch GitHub metadata and health signals
2. `score_health` - compute health score/verdict
3. `fetch_profile` - read README/config and infer commands/stack
4. `build_code_map` - clone/scan repo structure
5. `analyze_pr_patterns` - sample merged PR conventions
6. `scan_no_brainers` - detect small docs/setup opportunities
7. `detect_issues` - fetch and score open issues
8. `build_repo_understanding` - synthesize profile, health, code map, PR
   culture, issue landscape, and policy files into a structured repo dossier
   plus Markdown summary
9. `kickoff_engagement` - if `auto_engage_after_onboarding` is on, queue
   engagement runs for the top eligible issues (respecting comment caps)

## 6. Comment-First Strategy: Engagement → Signal → Fix

Substantive issues are **not fixed directly**. The bot acts like a senior
contributor: it comments first, waits for a real signal, then writes code.
Voice spec: `build_docs/policies/engagement_voice.md`. State machine:
`build_docs/specs/02_pipeline_state_machine.md`.

### 6a. Engagement pipeline (`kind='engagement'`)

Triggered by `POST /api/v1/issues/{id}/engage` (manual), or auto by the
`kickoff_engagement` onboarding stage. Stages:

1. `reproduce` - **engageability judgment via LLM** (replaces the old regex
   5-check). Asks the model whether a senior contributor can write a useful
   first-contact comment on this issue without making things up — JSON reply
   with `engage`, `confidence` (0-1), `reason`, `file_hint`. Confidence < 0.7
   abandons silently (no comment, no PR). Regex fallback for offline/CI.
2. `investigate_issue` - gather issue API state, comments, maintainer stance,
   assignee/locked/label signals, linked PR refs, repo understanding, and safe
   local code evidence.
   Persist an `issue_investigations` row with `decision=comment` or
   `decision=skip`. A skip abandons silently.
3. `first_comment` - draft + post a grounded, deferential first-contact comment
   (root-cause hypothesis, 1-2 approaches, an offer to PR — no code, no
   greeting, never "can I work on this"); records an `issue_comments` row with
   `kind='first_contact'`
3. `mark_commented` - issue → `commented`; the pipeline ends here

### 6a-bis. Auto-engage sweep (ARQ cron, every minute + on worker boot)

`app.services.engagement_poller.auto_kickoff_engagement` walks every alive,
unpaused repo and, for each, queues engagement runs on the top-scored
`detected` + `eligible` issues — bounded by `max_outstanding_comments_per_repo`
(default 2) and `max_outstanding_comments_global` (default 100). This is what
makes the bot *autonomously* comment without anyone clicking anything; the
onboarding-only `kickoff_engagement` stage only fires once per onboarding, so
repos that were onboarded before auto-engage was enabled would otherwise sit
idle forever.

No-op unless `settings.auto_engage_after_onboarding=True`. The LLM
engageability gate inside each engagement run still applies — issues that
the model judges as too vague to engage with skip silently.

Every five minutes, `pipeline_maintenance.maintain_working_pool` releases stale
pipeline rows, promotes a small batch toward the configured active cap, resumes
incomplete onboarding, or rescans old repos whose eligible candidates are
exhausted. The production target can be 100-200 repositories while expensive
pipeline concurrency remains independently bounded.

### 6b. Engagement poller (ARQ cron, ~4×/day)

In **commenting** mode the poller still runs the classification but does not
queue the fix on `engaged`; you flip to dev and call `/issues/{id}/retry` to
ship code. In **dev** mode, `engaged` triggers an `issue_fix` run automatically.

`app.services.engagement_poller.poll_engagement` scans `commented` issues:

- maintainer reply (substantive, `author_association` OWNER/MEMBER/COLLABORATOR)
  or issue assigned to us → issue → `engaged`, an `issue_fix` run is queued
- maintainer says duplicate / won't fix / out of scope → issue → `declined`
- assigned to someone else → `declined` (taken)
- silence past `engagement_response_days` (10) → post one nudge comment
- silence past `engagement_nudge_days` (5) after the nudge → issue → `stale`

`POST /api/v1/issues/{id}/fast-track` skips the wait: issue → `engaged` and the
fix is queued immediately (use when maintainer interest is already obvious).
Both `/retry` and `/fast-track` return 409 `mode_blocked` in commenting mode.

### 6d. Discussion engager (ARQ cron, 2×/day)

`app.services.discussion_engager.run_discussion_engager` is the second wave of
engagement: it watches issues we've already first-contacted, finds substantive
comments from non-maintainer contributors (within the past
`discussion_window_days = 7`), and **auto-posts a short reply** that shares
repro steps or ties the comment back to the root cause. Strictly capped:

- `discussion_max_per_day = 5` global ceiling
- `discussion_min_days_between_replies_per_issue = 7` per-issue cooldown
- Skip threads where a maintainer has spoken since our first-contact (the
  engagement poller handles those)
- Validation rejects banned phrases, hype, and missing `file.py:function`
  references (see [policies/engagement_voice.md](build_docs/policies/engagement_voice.md))

This runs in **both** modes — replies are commenting either way.

### 6c. Issue Fix pipeline (`kind='issue_fix'`)

Runs only for issues in `status='engaged'` (gate enforced both at the enqueue
endpoints and in the orchestrator — a fix on a non-engaged issue is abandoned).
`POST /api/v1/issues/{id}/retry` re-queues it. Stages:

1. `reproduce` - gate check + re-run reproduction
2. `plan_fix` - ask Codex/OpenAI path for a fix plan
3. `generate_patch` - run Codex CLI in the cloned repo
4. `validate` - run detected test/build/lint commands
5. `guardrail` - reject risky or oversized changes
6. `push_branch` - commit and push to the user's fork when a PAT is available
7. `post_comment` - post the PR-precursor comment ("I have the fix in hand")
8. `open_pr` - create or record the upstream PR
9. `schedule_traction` - add initial traction row

Branches use `mergepath/issue-{number}-{slug}`. Git operations are serialized
with a per-repo Redis lock. No-brainers skip the engagement dance entirely (a
2-line doc PR is welcome anywhere) — see §7.

## 7. No-Brainer Pipeline

Started by approving an item from `/repos/{id}` no-brainers.

Stages:

1. `prepare`
2. `generate_patch`
3. `guardrail`
4. `push_branch`
5. `open_pr`
6. `schedule_traction`

This path skips the explicit issue reproduction and validation stages because
the opportunities are small docs/setup changes.

## 8. Codex And GitHub

Codex is invoked only through `app/services/codex_runner.py`. The current
working path is the Codex CLI subprocess:

```text
codex exec --cwd <repo> --prompt-file <temp prompt> --non-interactive
```

The runner forwards `OPENAI_API_KEY` and `CODEX_API_KEY` from `.env`.

GitHub access goes through `app/services/github_client.py`. It uses the
encrypted PAT saved in Settings first, then `GITHUB_TOKEN` from `.env`, then
anonymous requests where possible.

## 9. Logs And Cancellation

Each stage emits log rows into `log_events` and publishes to Redis channel
`runs:{run_id}`. The run detail page first replays recent database logs, then
subscribes to Redis pubsub through Server-Sent Events.

`POST /api/v1/runs/{run_id}/stop` sets `cancel_requested`. The orchestrator
checks that flag before each stage and marks the run `cancelled`.

## 10. PR Traction And Strategy

The ARQ worker exposes `poll_traction`. It scans open/draft PRs, fetches GitHub
comments/reviews/state, appends `pr_traction` rows, and updates repo strategy.

Traction signals include maintainer comments, reactions, changes requested,
approval, merge, close without merge, and radio silence after the grace window.

Strategy verdicts:

- `green` - good traction, continue/escalate
- `yellow` - mixed or not enough signal
- `red` - low traction, cooldown
- `blacklist` - hostile or consistently bad signal

Repo phase is updated from strategy: `C_continue`, `B_buffer`, `cooldown`, or
`blacklist`.

## 11. Where Data Lives

- Settings/secrets metadata: SQLite tables, PAT encrypted at rest
- Main database: `data/mergepath.db`
- Working clones: `workspace/repos/{repo_id}/`
- Pipeline logs: `log_events`
- Redis-compatible broker: Memurai on `127.0.0.1:6379`

Only GitHub/OpenAI/Codex network calls and intentional GitHub PR/comment actions
leave the machine.
