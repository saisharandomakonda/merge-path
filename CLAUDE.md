# CLAUDE.md

Instructions for Claude Code working in this repo.

## What this is

An autonomous OSS contribution agent. Scores GitHub repos, learns merge culture, picks reproducible issues, generates fixes via Codex CLI, opens PRs from a user-owned fork to upstream, tracks traction, adapts strategy.

**Single user, self-hosted, v1.**

## Build spec is canonical

Full spec lives in `build_docs/`. **Read it before changing anything non-trivial.**

Reading order:
1. `build_docs/prd/PRD.md` — what + why
2. `build_docs/specs/01_architecture.md` — system shape
3. `build_docs/data/DATA_MODEL.md` — schema
4. `build_docs/api/API_CONTRACT.md` — endpoints
5. Other specs as needed

If a request conflicts with the spec, **flag it before changing code**. Do not silently deviate.

## Stack

- **Backend:** Python 3.11+, FastAPI, synchronous SQLAlchemy, Alembic
- **Queue:** ARQ + Redis
- **DB:** SQLite with WAL mode
- **Frontend:** Next.js + React + TypeScript + Tailwind
- **Charts:** Recharts
- **Code agent:** Codex CLI (subprocess wrapper, see `specs/03`)
- **GitHub:** `httpx` REST wrapper in `services/github_client.py`

## Commands

```bash
# Backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
alembic upgrade head
uvicorn app.main:app --reload --port 8000

# Worker
arq app.pipeline.worker.WorkerSettings

# Outbox worker (separate process — the only path that writes to GitHub)
arq app.pipeline.worker.OutboxWorkerSettings

# Tests
pytest -x
pytest --cov=app --cov-report=term-missing

# Lint / type
ruff check .
mypy app/

# Frontend
npm --prefix web install
npm --prefix web run dev
npm --prefix web test
npm --prefix web run typecheck
npm --prefix web run lint
npm --prefix web run build

# Full stack
npm run dev
```

## Repo layout

```
app/                 # FastAPI backend
  api/               # routes (one file per resource)
  schemas/           # Pydantic req/res
  db/                # models, session
  services/          # business logic (one module per concern)
  pipeline/          # ARQ worker + state machine
  sandbox/           # subprocess + per-stack validators
  utils/
web/                 # Next.js frontend
  app/               # routes
  components/
  lib/
build_docs/          # specs (read these)
tests/               # pytest
```

## Hard rules

1. **One PR = one problem.** No drive-by changes. No "while I was here" cleanup.
2. **No new deps without justification.** If you need one, pause and explain why.
3. **Match existing style.** Don't reformat lines you didn't need to touch.
4. **Sync DB/service flow.** Keep long-running work in ARQ; only SSE and ARQ
   entrypoints are async.
5. **All external calls go through `services/github_client.py`.** Never call PyGithub directly elsewhere.
6. **PAT and secrets:** never log, never commit. Use `app/utils/crypto.py` for at-rest encryption.
7. **Migrations:** every schema change ships with an Alembic migration. Never edit a committed migration.
8. **Tests required for:** new service modules, bug fixes, new endpoints.
9. **Type hints required** on all public functions in `services/`.
10. **No `print()`** — use the structured logger.

## Things that look easy but aren't

- The two-URL repo model (`upstream_url` + `fork_url`) is load-bearing. Never collapse them. PRs go fork→upstream; issues are read from upstream. See `specs/04`.
- The pipeline state machine (`specs/02`) handles cancel/pause/retry. New stages must integrate with it, not bypass it.
- Codex calls run in a subprocess with timeout + scope allowlist. See `specs/03`. Don't add a second invocation path.
- Action thresholds are config (`volume_mode`, owner-approved 2026-07-31, see
  `docs/northstar/volume_plan.html`): PR attempts need confidence ≥
  `min_contribute_confidence` **plus a passing validated patch**; weaker-but-real
  evidence becomes one short comment (`evidence_comments_enabled`). Below
  `min_engageability_confidence` → skip silently. Floors that are NOT config:
  no claims beyond recorded evidence, no competing PR on an issue with a linked
  PR, daily global + per-repo action caps in `action_executor`.
- SSE endpoint reads from Redis pubsub + replays last 200 logs from DB on connect. See `specs/05`. Don't add WebSockets.
- **Two worker processes, deliberately.** `WorkerSettings` runs the pipeline;
  `OutboxWorkerSettings` (queue `mergepath:outbox`) is the only sender, one
  action per minute, and also hosts the hourly `autonomy_doctor`. Never move
  sending back into the main worker: contribution runs fill every slot, arq
  then starts no jobs at all — including crons — and output goes to zero for
  hours. Cron entrypoints must call `await offload(<fn>_sync)`; awaiting the
  sync body inline blocks arq's single event loop.
- **Validation is differential, never absolute.** A patch fails only for what
  it *introduces*: lint findings absent from the stashed baseline, or test
  failures beyond the baseline count. "We could not run it" (no toolchain, no
  baseline) is recorded honestly and never counted against the patch — but it
  must then never be claimed as validation in the PR body either. See
  `services/differential_validation.py`.
- **Our scaffolding must never enter a patch commit.** `.mergepath-venv/` and
  friends go in `.git/info/exclude` (never the repo's own `.gitignore`), and
  `reset_to_base` runs before every patch so one clone reused across issues
  cannot carry the previous fix into the next PR.
- **Repos whose CONTRIBUTING requires AI disclosure are skipped entirely**
  (`repo_requires_ai_disclosure`). Their rules and the owner's "no AI
  references in our content" rule cannot both hold, so we post nothing there.
  Never resolve this by injecting a disclosure or by posting without one.

## When stuck

1. Re-read the relevant `build_docs/specs/*.md`
2. Check `build_docs/policies/failure_modes.md` for the documented handling
3. Check `build_docs/checklists/acceptance_criteria.md` for the expected behavior
4. If still unclear, ask before guessing

## Definition of done

A change isn't done until:
- Tests pass (`pytest -x`)
- Lint passes (`ruff check .`)
- Types pass (`mypy app/`)
- Migration applied if schema changed
- Relevant section in `build_docs/checklists/acceptance_criteria.md` still holds
- For full features: `build_docs/checklists/done_checklist.md` items checked

## Don't

- Don't commit `.env` or any PAT
- Don't post real GitHub comments/PRs from local dev unless explicitly testing E2E (use a sandbox repo)
- Don't change buffer/traction math without updating spec
- Don't add a parallel code-agent path; extend the existing `CodexRunner` boundary
- Don't break the classic theme on frontend (see PRD §9)
