# Merge Path — Code Review

**Branch reviewed:** `codex/m3-independent-self-review` (latest Codex branch, tip commit `1f66cd2`, merges milestones m0→m4)
**Reviewed:** 2026-07-26
**Scope:** Full backend (`app/`), frontend (`web/`), pipeline/safety machinery, tests, and the AWS deploy template. Read-only — no code was changed.

---

## 1. What this project is (plain English)

**Merge Path is an autonomous open-source-contribution agent.** You give it two URLs for a repo — the real upstream project and *your* fork. It then:

1. **Scores the repo's health** (alive / weak / stale) and skips dead ones.
2. **Learns the repo's "merge culture"** by reading the last 20–40 merged PRs (do they require tests? how big are diffs? title style?).
3. **Picks a small, reproducible issue** and builds an **immutable evidence bundle** proving it can reproduce the bug.
4. **Generates the smallest possible fix** using the Codex CLI in a sandbox.
5. Runs the fix past an **independent self-review** (multiple gates: policy, scope, security, duplication) that can allow / send-to-human / block.
6. Only then, through **one audited gateway**, would it fork → open a PR → comment → follow up on review.
7. **Records the real GitHub outcome** and slowly learns a better strategy — but learning can only *propose* policy, never deploy itself.

**The guiding rules:** one PR = one problem, smallest diff, never act without proof, skip silently if confidence < 0.7, never spam a repo.

### Important: the current milestone is deliberately "hands-off"
At m3 the system is in a **fail-closed, local-only posture**. It does all the thinking, drafting, and reviewing, but **it does not push anything to GitHub yet** — every external write is neutered into a local draft, and the real gateway raises an error unconditionally. GitHub writing is gated behind an environment-only switch that is off. This is by design, and it's implemented well (see strengths).

---

## 2. Verdict

**Strong, disciplined work. No high-severity problems. Safe to build on.**

This is a genuinely well-engineered codebase — far above typical AI-generated output. The safety architecture isn't just described in docs, it actually holds when you grep for bypasses. The main issues are **claimed safety controls that aren't fully wired up yet** (scope enforcement, per-stage timeouts) and a handful of **AWS/deployment hardening gaps** on the dashboard that is *actually live right now*.

| Gate | Result |
|------|--------|
| `pytest` | ✅ **All ~418 tests pass** |
| `mypy app/` | ✅ **Clean** (97 files, 0 issues) |
| `ruff check .` | ⚠️ **1 trivial error** (`app/seed.py:3` import ordering, auto-fixable) |
| Commit hygiene | ✅ 31 focused commits, clear milestone arc |
| Spec adherence | ✅ High — matches `build_docs/` closely |

---

## 3. What's done well

- **Fail-closed write safety is real, not aspirational.** No module in `app/` reaches a GitHub write; there is no `git push` anywhere; the one gateway (`public_action_gateway.execute_public_action`) raises unconditionally, and every legacy write function was converted into a local-draft alias so old code keeps working while being *provably incapable* of mutating GitHub. Verified by grep, not just by reading.
- **Independent self-review is correctly fail-closed.** Any hard `block` wins; a missing reviewer yields "keep reviewing" (never an optimistic allow); the advisory style-critic can only *escalate*, never relax; a human can approve a "needs review" but **cannot override a hard block**. All asserted in tests.
- **The evidence/action ledger is excellent.** Content-addressed hashes, `verified` derived deterministically (the model can't fake it), recursive secret-redaction before anything is stored, stale-hash invalidation, and idempotency keys bound to reviewed content.
- **Guarded learning is airtight for v1.** No learner code can author or activate a policy; only human-authored `shadow` policies (execution disabled) exist. Learning proposes; it never deploys itself.
- **`confidence < 0.7 ⇒ skip silently`** is actually enforced and tested.
- **Single Codex invocation path** honored — even the text-generation path routes back through the one `CodexRunner` instead of spawning a second agent.
- **The two-URL repo model** (upstream + fork) is preserved everywhere, never collapsed.
- **Frontend theme fidelity is exceptional** — the dark "Operations" theme matches the design spec token-for-token; strong accessibility (skip links, aria labels, reduced-motion, responsive tables).
- **Tests are mostly meaningful** (write-controls, independent-review, repro-engine, codex-runner genuinely exercise the safety logic), not superficial.

---

## 4. Findings

No **High** severity issues. Grouped by area, most actionable first.

### 4a. Safety controls that are claimed but not fully wired (fix before enabling GitHub writes)

| # | Sev | Where | Issue |
|---|-----|-------|-------|
| S1 | **Med** | `codex_runner.py:106-159`, `guardrails.py:27-38`, `independent_review.py:140-162` | **Scope allowlist is advisory only.** The list of files Codex is allowed to touch is injected as a *prompt line*, but Codex runs with whole-clone write access and nothing verifies afterward that it only changed the allowed files. Spec 03 promises a post-run `scope_violation` check + retry — that control doesn't exist. Harmless today (nothing is pushed) but **becomes load-bearing the moment writes are enabled.** |
| S2 | **Med** | `stages.py:65-93`, `orchestrator.py:136-166` | **Per-stage hard timeouts are dead code.** `STAGE_TIMEOUTS_SECONDS` is defined but never used; the orchestrator runs each stage with no timeout wrapper. Codex sub-steps have their own subprocess timeouts, but pure LLM/DB stages (investigate, decide, review) can hang unbounded. Spec 02 says every stage has a hard timeout. |
| S3 | Low | `orchestrator.py:115`, `validator.py:46-79`, `repro_engine.py:136` | **Cancel is only checked between stages, not inside long ones.** A Stop during a 10–15 min reproduce/validate isn't honored until the stage finishes. Spec 02 wants safe-point checks inside those loops. |
| S4 | Low | `worker.py:22-23` | **No SIGTERM handler / child cleanup.** On external kill, Codex/git subprocesses can orphan. Spec 02 asks the worker to kill children cleanly. |
| S5 | Low | `db.models RunStatus.paused`, `runs.py:126` | **Run-level pause is advertised but unimplemented** (only per-repo pause exists). Latent dead-state vs. the state-machine diagram. |

### 4b. Secrets & deployment (the AWS dashboard below is LIVE right now)

> Note: the template `deploy/aws-private-dashboard.yaml` corresponds to a **currently-running** deployment — EC2 `mergepath-prod-codex-20260706` (us-east-1) behind CloudFront "Mergepath private dashboard". So these are real, not hypothetical.

| # | Sev | Where | Issue |
|---|-----|-------|-------|
| D1 | **Med** | `deploy/aws-private-dashboard.yaml:109-111` | **CloudFront → origin hop is plaintext HTTP.** Viewer→CloudFront is HTTPS (good), but CloudFront→EC2 is `http-only` on port 80, so the Basic-Auth header *and* the `X-Mergepath-Origin` shared secret cross the public internet unencrypted. Anyone observing that hop recovers the dashboard password. |
| D2 | **Med** | `deploy/aws-private-dashboard.yaml:53-59` | **Basic-Auth token is inlined into the CloudFront Function source.** `NoEcho` only hides it in the CFN console; the published function body is readable via `cloudfront:GetFunction`. |
| D3 | **Med** | `app/utils/crypto.py:30-37` | **Encryption key auto-generated and written in plaintext next to the DB.** If `ENCRYPTION_KEY` is unset, a random key is saved to `./data/.encryption_key` — the same folder as the SQLite DB holding the encrypted PAT. A single backup/leak of `./data` defeats the encryption. Fine for throwaway local dev; risky otherwise. Recommend requiring an explicit key. |
| D4 | Low | `git_ops.py:56-57` | **PAT embedded in the `git clone` URL/argv**, so it lands in `.git/config` and is visible via `/proc/<pid>/cmdline`. Not logged today (good), but bypasses the crypto boundary. Use a git credential helper instead. |
| D5 | Low | `deploy/aws-private-dashboard.yaml:59` | Non-constant-time Basic-Auth comparison (timing side-channel). The backend correctly uses `hmac.compare_digest` — mirror that here. |
| D6 | Low | `deploy/aws-private-dashboard.yaml:117-124` | A read-only dashboard forwards `PUT/PATCH/POST/DELETE` to origin. Restrict to `GET/HEAD/OPTIONS`. |

### 4c. Frontend / live-streaming (SSE)

| # | Sev | Where | Issue |
|---|-----|-------|-------|
| F1 | **Med** | `web/app/queue/page.tsx:168` | **Possible crash on the review queue.** `upstream_commit_sha.slice(0,12)` assumes non-null, but the DB column is nullable. A null sha throws and takes down the queue card. The TS type also lies about nullability. |
| F2 | **Med** | `runs.py:164-166` | SSE `end` event **hardcodes `status:"succeeded"`** when a run is already finished on connect — even if it actually failed/cancelled. (User impact muted because the UI reads status from polling.) |
| F3 | **Med** | `runs.py:186`, `live.py:102` | SSE uses the **synchronous** Redis client inside the async event loop (`get_message(timeout=0.5)`), blocking the loop up to 0.5s per idle tick. Spec 05 expects `redis.asyncio`. Starves other requests under load. |
| F4 | **Med** | `runs.py`, `web/app/runs/[id]/page.tsx:18-35` | **No SSE reconnect dedup + no connection cap.** On EventSource's auto-reconnect the last-200 log buffer is re-appended → duplicate log lines; spec 05's "max 5 concurrent SSE / 429" isn't enforced. |
| F5 | Low | `web/app/runs/[id]/page.tsx:16` | `api<any>` / `run.data: any` — loses type safety on the run-detail page (rest of app is strongly typed). |
| F6 | Low | `web/app/live/page.tsx:99-111` | Repo-filter `<select>` has no accessible name (a11y). |

### 4d. Test coverage gaps (CLAUDE.md rule 8: services need tests)

Service modules with **no direct test** (some exercised indirectly, but the non-trivial ones deserve their own):

- **`git_ops.py`** (237 lines) — tokenized clone, 3-level fallback chain, branch naming. *Most significant gap.*
- **`codex_pipeline.py`** (303 lines) — the core patch-generation orchestration.
- **`validator.py`** (96 lines) — feeds the `_validation` hard reviewer, so safety-relevant.
- **`engagement_policy.py`** (98 lines) — rate/cadence caps.
- Others with no direct test: `contribution_decider`, `contribution_proposer`, `issue_evidence`, `public_action_gateway`, `strategy_adapter`, `traction_scorer`, `openai_client`.

Also minor: `test_crypto.py` doesn't assert ciphertext ≠ plaintext or nonce uniqueness; `test_guardrails.py` skips the DB-integrated budget path.

### 4e. Documentation drift (not code bugs, but will mislead reviewers)

- **`CLAUDE.md` "Stack" section is stale.** It says Postgres + Celery + *async* SQLAlchemy ("no sync DB calls"). The code is SQLite + ARQ + *sync* SQLAlchemy — which is explicitly ratified by `specs/08 §12`, so the **code is correct**, but a reviewer applying CLAUDE.md rule 4 literally would wrongly flag it. Update CLAUDE.md.
- `repro_engine.py` still carries the legacy generic "first_comment" concept that `specs/08 §4` says was retired.
- A few stale docstrings/return contracts (e.g. `comment_planner.run_first_contact` says it returns "True if posted" but always returns `False` now).
- `ruff` config ignores `UP038`, a rule that no longer exists (harmless warning).

---

## 5. Recommended order of fixes

1. **Before ever flipping the GitHub-write switch on:** implement post-run scope-allowlist verification (S1) and wire up per-stage timeouts (S2). These are the two controls the design promises but doesn't yet enforce.
2. **Harden the live AWS dashboard:** HTTPS on the CloudFront→origin hop (D1), stop inlining the Basic-Auth token (D2). These protect something running today.
3. **Require an explicit `ENCRYPTION_KEY`** instead of auto-saving one next to the DB (D3).
4. **Fix the null-sha crash** on the review queue (F1) and the SSE issues (F2–F4).
5. **Add tests** for `git_ops`, `codex_pipeline`, `validator`, `engagement_policy` (rule 8).
6. **Housekeeping:** `ruff --fix` on `app/seed.py`; update the stale `CLAUDE.md` stack section and docstrings.

---

## 6. One-line summary

Excellent, safety-first engineering with a genuinely fail-closed design; the real work left is enforcing the safety controls the spec already promises and hardening the live dashboard — not fixing broken code.
