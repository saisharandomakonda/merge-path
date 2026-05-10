# Mergepath Flow

This describes the current code path, not the older product sketch.

## 1. Processes

`npm run dev` starts three host processes:

- `dev:api` - FastAPI at `localhost:8000`
- `dev:worker` - ARQ worker using `app.pipeline.worker.WorkerSettings`, reloaded by `--watch app`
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

The sidebar exposes Dashboard, Repos, Discovery, Scores, Issues, PRs, Strategy,
Activity, and Settings.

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

## 6. Issue Fix Pipeline

Started by `POST /api/v1/issues/{issue_id}/retry`.

Stages:

1. `reproduce` - run reproduction checks; abandon if confidence is too low
2. `plan_fix` - ask Codex/OpenAI path for a fix plan
3. `generate_patch` - run Codex CLI in the cloned repo
4. `validate` - run detected test/build/lint commands
5. `guardrail` - reject risky or oversized changes
6. `push_branch` - commit and push to the user's fork when a PAT is available
7. `post_comment` - draft/post issue comment
8. `open_pr` - create or record the upstream PR
9. `schedule_traction` - add initial traction row

Branches use `mergepath/issue-{number}-{slug}`. Git operations are serialized
with a per-repo Redis lock.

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
