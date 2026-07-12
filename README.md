# Mergepath

Autonomous OSS contribution agent. Mergepath finds suitable GitHub repositories,
discovers small fixable work, generates patches with Codex, opens pull requests
from your fork to upstream, and tracks maintainer traction.

**Single-user. Self-hosted. Local-first. No login layer.**

The canonical planning docs live in [`build_docs/`](./build_docs/). Current
implementation decisions are tracked in [`trash_docs/DECISIONS.md`](./trash_docs/DECISIONS.md).

## Current Stack

| Layer | Current implementation |
|---|---|
| Backend | Python 3.11+, FastAPI, synchronous request handlers |
| Live logs | Server-Sent Events at `/api/v1/runs/{id}/stream` |
| Database | SQLite with WAL mode, managed by Alembic |
| Worker | ARQ worker, with inline threaded fallback if ARQ/Redis is unavailable |
| Broker | Memurai on Windows, Redis-compatible at `redis://127.0.0.1:6379/0` |
| Frontend | Next.js 14, React, TypeScript, Tailwind, React Query, Recharts |
| GitHub | `httpx` REST wrapper in `app/services/github_client.py` |
| Code agent | Codex CLI subprocess through `app/services/codex_runner.py` |

## Prerequisites

- Python 3.11+
- Node 18+
- Git
- Memurai running as a Windows service on `127.0.0.1:6379`
- Codex CLI installed and logged in:

```powershell
npm install -g @openai/codex
codex login
```

## Install

```powershell
git clone <this-repo>
cd merge-path

python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

copy .env.example .env

npm install
npm --prefix web install
```

The API runs Alembic migrations automatically on startup. You can also run them
manually:

```powershell
.\.venv\Scripts\python.exe -m alembic upgrade head
```

## Environment

Set secrets and runtime paths in `.env`:

```env
GITHUB_TOKEN=ghp_...
OPENAI_API_KEY=sk-...
ENCRYPTION_KEY=

DATABASE_URL=sqlite:///./data/mergepath.db
REDIS_URL=redis://127.0.0.1:6379/0
WORKDIR=./workspace

CODEX_BINARY=codex
```

GitHub token resolution is: encrypted PAT saved in the UI first, then
`GITHUB_TOKEN` from `.env`. Secrets are never logged.

## Run Locally

Check Memurai:

```powershell
npm run dev:redis
```

Expected output includes:

```text
Memurai Running
```

Start the full local stack:

```powershell
npm run dev
```

This starts:

- API: <http://localhost:8000>
- API docs: <http://localhost:8000/docs>
- ARQ worker connected to Memurai
- Web UI: <http://localhost:3000>

The frontend proxies `/api/v1/*` to the backend through `web/next.config.mjs`.

## What The App Does

1. A repo is added manually with both an upstream URL and your fork URL, or found
   by GitHub discovery and promoted.
2. Mergepath verifies/forks as needed, saves the repo, and enqueues an
   onboarding run.
3. Onboarding fetches metadata, scores health, profiles README/config, builds a
   code map, learns PR patterns, scans no-brainer fixes, and detects issues.
4. An issue-fix run reproduces the issue, asks Codex to plan and patch, validates
   the patch, runs guardrails, pushes a branch, comments, opens a PR, and
   schedules traction tracking.
5. A no-brainer run prepares a small docs/setup fix, asks Codex for the patch,
   runs guardrails, pushes, opens a PR, and schedules traction.
6. The worker polls open PRs for comments, reviews, approval, merge/close state,
   updates traction, and adapts repo strategy.
7. Working-pool maintenance recovers stale jobs, promotes repositories in
   bounded batches, resumes incomplete onboarding, and rescans exhausted repos.

## UI Pages

- `/` - system health, worker/scheduler blockers, dashboard metrics, funnel, recent activity
- `/repos` - add repos, auto-fetch candidates, list active repositories
- `/repos/{id}` - profile, scan, PR patterns, issues, no-brainers, PRs, runs
- `/discovery` - GitHub Search pool, filters, promote/skip candidates
- `/scores` - repository health ranking
- `/issues` and `/issues/{id}` - issue candidates, reproduction, fix plan, patch, PR
- `/prs` and `/prs/{id}` - opened PRs and traction history
- `/strategy` - green/yellow/red/blacklist repo strategy summary
- `/activity` - pipeline run feed
- `/runs/{id}` - run detail and live log stream
- `/settings` - GitHub PAT, tuning, Codex health, discovery filters

## API Shape

All routes are under `/api/v1`. There is no real auth; `/auth/me` returns the
seeded local user and `/auth/login` is a compatibility no-op.

Main route groups:

- Repos: `/repos`, `/repos/{id}`, `/repos/{id}/rescan`, pause/resume, health/profile/scan/PR patterns/strategy
- Discovery: `/discovery/filters`, `/discovery/refresh`, `/discovery/pool`
- Issues: `/repos/{id}/issues`, `/issues/{id}`, skip/retry
- No-brainers: `/repos/{id}/no-brainers`, approve/skip
- PRs: `/prs`, `/prs/{id}`, `/prs/{id}/traction`
- Runs: `/runs`, `/runs/{id}`, logs, stop, SSE stream
- Metrics: overview, timeseries, by-repo, funnel
- Settings: `/settings`, `/settings/pat`
- Operations: `/operations/health` for worker heartbeat, queue health, pool
  progress, candidate availability, and latest comment evidence

## Runtime Data

- SQLite database: `data/mergepath.db`
- Alembic migrations: `alembic/versions/`
- Per-repo clones: `workspace/repos/{repo_id}/`
- Logs: persisted in `log_events`, streamed live through Redis pubsub when available
- UI screenshots/artifacts: `UI_SCREENSHOTS/` and `trash_docs/`

## Useful Commands

```powershell
npm run dev              # API + ARQ worker + web
npm run dev:redis        # check Memurai service status
npm run dev:api          # API only
npm run dev:worker       # ARQ worker only, auto-reloads on app/ changes
npm run dev:web          # Next.js only

pytest
pytest --cov=app --cov-report=term-missing
ruff check .
mypy app/

npm --prefix web run typecheck
npm --prefix web run build
```

## Notes

- Do not use Docker for normal Windows Redis dev. Memurai is the intended local
  broker.
- `docker-compose.yml` is a legacy/optional Redis-only helper and is not part of
  the normal Windows flow.
- The app is local-only. Do not expose it on a public network.
- Real GitHub comments and PRs require a valid PAT and should be tested against a
  sandbox repository.
