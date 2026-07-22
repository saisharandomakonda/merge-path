# Pipeline State Machine

> **Migration status:** M2 implements the contribution-first runtime locally;
> M3 adds the non-executing independent review gate, and M4 observes resulting
> GitHub facts through a separate read-only outcome plane.
> `engagement` is a compatibility alias for `contribution`; neither path posts
> a first-contact comment. Public GitHub mutation remains paused until M3 review
> and the later shadow/canary gates pass.

## PipelineRun

A `PipelineRun` represents one execution of the **Onboarding**,
**Contribution**, **Issue Fix**, or **No-Brainer Fix** pipeline. Contribution
runs persist `decision_path`, `decision_reason`, and redacted
`decision_context` so the operator can inspect why a public action was not
attempted.

## Current M3/M4 strategy: contribution-first proposal plus read-only outcome observation

Every issue that reaches investigation selects exactly one path:

1. `contribute`: only after evidence supports a small patch, a local commit,
   persisted passing validation, and a prepared local PR draft. The output is
   an evidence-bound `open_pr` proposal, not a GitHub PR.
2. `ask_one_question`: one material unresolved decision with alternatives. The
   output is a local question proposal.
3. `reply_to_review`: an existing PR, exact maintainer request, and a prepared
   evidence-backed answer. The output is a local reply proposal.
4. `silent_skip`: insufficient, assigned, linked/duplicate, stale, prohibited,
   low-confidence, or unsafe work. The output is an internal reason only.

```
preflight -> reproduce -> investigate_issue -> decide_contribution_path
  -> [contribute only: plan_fix -> generate_patch -> validate -> guardrail
      -> prepare_branch -> draft_proposal]
  -> [question/reply/skip: draft_proposal]
  -> independent_review
  -> done
```

`draft_proposal` creates immutable evidence and a shadow action policy.
`independent_review` records deterministic policy, evidence, scope, validation,
duplication, security, reputation, and follow-through decisions plus an
advisory maintainer-style critique. The Public Action Gateway remains
intentionally non-executing in M3: no comment, fork, remote push, or PR
mutation is allowed from a pipeline service.

M4 does not add a public-action stage. Its observer periodically reads known
issue replies, tracked PR state/reviews, and CI workflow runs, appends redacted
immutable facts, assigns a versioned label, and derives a local follow-through
SLA queue. An invitation or review request can be fulfilled from an existing
local PR/reply record or explicitly escalated for the operator; the observer
cannot post, push, or open a PR.

## Historical legacy strategy: Comment-first (Engagement before Fix)

The remainder of this section records the replaced design so historical runs
and reports remain interpretable. It is not an allowed path for new work.

Substantive issues are **not fixed directly**. The flow is two-phase:

1. **Engagement pipeline** (`kind='engagement'`): reproduce the issue, build an
   `issue_investigations` decision row (`comment` or `skip`) with thread and
   safe local code evidence, then post one thoughtful first-contact comment only
   when the decision is `comment` (see
   `build_docs/policies/engagement_voice.md`). The issue moves to
   `status='commented'`. The pipeline ends here.
2. **Wait for an explicit signal.** A periodic poller (the engagement poller,
   alongside the traction poller) classifies versioned reply intent. Only an
   explicit maintainer invitation to open a PR or assignment to us moves the
   issue to `engaged`. Questions and corrections enter the review queue;
   duplicate/already-fixed/rejected signals move to `declined`; reputation or
   policy warnings also pause the repository. Silence expires to `stale`
   without an automatic nudge. See `specs/07_feedback_metrics.md`.
3. **Issue Fix pipeline** (`kind='issue_fix'`): runs only for issues in
   `status='engaged'`. Unchanged from before, except it no longer posts the
   first-contact comment (already done); its `post_comment` stage now posts the
   PR-precursor comment ("I have the fix in hand").

No-brainers (typo/doc fixes) **skip this dance** — a 2-line doc PR is welcome
anywhere; making someone respond to "can I fix this typo?" is worse. They keep
their existing direct pipeline.

Engagement kickoff is intentionally round-robin across active repositories. The
minute-level sweep orders repos by oldest/no recent engagement first, queues at most
one first-contact engagement at a time, and respects the global comment cadence
interval plus per-repo/global outstanding-comment caps. "Outstanding" means a
recent unanswered first-contact comment inside the configured outstanding window,
plus active engagement runs; old unanswered comments are still monitored, but
they do not freeze new round-robin comments forever. Stale active engagement
runs are failed before budget checks so abandoned worker state does not consume
capacity. Before a run is queued, the scheduler applies a cheap local candidate
prefilter: obvious feature/support/question issues and low-evidence non-bug
issues are abandoned locally so weak candidates do not repeatedly consume the
round-robin slot.

A separate five-minute working-pool maintenance job releases stale pipeline
state, promotes only a bounded number of discovered repositories, resumes
incomplete onboarding, and rescans old ready repositories that have no eligible
candidates. This keeps a 100-200 repository pool productive without launching a
hundred clone/onboarding jobs simultaneously. New work is not added when the
active queue reaches four times worker concurrency.

### Issue lifecycle

```
detected ──(scored eligible, repro ≥ 0.7)──→ (engagement run) ──→ commented
   │                                                                  │
   │ repro < 0.7 or ineligible → skipped (silent)        maintainer reply / assigned
   │                                                                  ↓
   │                                                              engaged ──(issue_fix run)──→ pr_open → ...
   │                                                                  │
   │                                            duplicate / won't fix / out of scope
   │                                                                  ↓
   │                                                              declined (cooldown)
   │
   │  commented + no response past the response and grace windows
   ↓
 stale (no automatic follow-up comment)
```

Issue `status` values: `detected`, `skipped`, `commented`, `engaged`, `declined`,
`stale`, plus the pre-existing fix-flow values (`fixing`, `pr_open`, etc.).
`fast_track`: a manual UI action can move a `detected` (or `commented`) issue
straight to `engaged`, bypassing the wait — for when the maintainer interest is
already obvious.

### Status enum

```python
class RunStatus(str, Enum):
    pending     = "pending"      # queued, not yet started
    running     = "running"      # actively executing a stage
    paused      = "paused"       # user clicked pause
    succeeded   = "succeeded"    # all stages completed
    failed      = "failed"       # unrecoverable error
    abandoned   = "abandoned"    # logically gave up (e.g., low repro confidence)
    cancelled   = "cancelled"    # user clicked stop mid-run
```

### Stage enum (current stage within a run)

**Onboarding pipeline:**
```
fetch_metadata → score_health → fetch_profile → build_code_map
→ analyze_pr_patterns → scan_no_brainers → detect_issues → done
```

**Engagement pipeline:**
```
reproduce → first_comment → mark_commented → done
```

**Issue Fix pipeline** (runs only for `status='engaged'` issues):
```
reproduce → plan_fix → generate_patch → validate → guardrail
→ push_branch → post_comment → open_pr → schedule_traction → done
```

## Transitions

```
   ┌────────┐
   │pending │
   └───┬────┘
       │ worker picks up
       ↓
   ┌─────────┐  user clicks pause   ┌────────┐
   │ running ├─────────────────────→│ paused │
   └───┬─────┘  user clicks resume  └────┬───┘
       │ ←────────────────────────────────┘
       │
       ├─ all stages OK ────────→ succeeded
       │
       ├─ unrecoverable err ────→ failed
       │
       ├─ logical skip (low conf)→ abandoned
       │
       └─ user clicks stop ─────→ cancelled
```

## Stop Controller (mid-run interrupt)

User clicks "Stop" on a running pipeline:

1. Frontend → `POST /runs/:id/stop`
2. Backend writes `runs.cancel_requested = true` in DB
3. ARQ worker checks `cancel_requested` flag **between every stage and at every safe point inside long stages**
4. On detection: cleanup (kill subprocess, close git ops), set `status = cancelled`, emit final log

**Safe-point checks inside long stages:**
- `clone_repo` → after clone completes, before next op
- `install_deps` → after install completes
- `run_tests` → check before each test command
- `codex_call` → cannot interrupt mid-Codex; check immediately after returns

The worker sets a SIGTERM handler that kills child subprocesses cleanly.

## Retry Policy

| Failure | Action | Max retries | Backoff |
|---|---|---|---|
| GitHub API 5xx | Retry | 3 | exponential 2s, 8s, 30s |
| GitHub rate limit (403 + remaining=0) | Wait until reset | 1 | until reset header |
| Network / DNS | Retry | 3 | exponential |
| Clone fail (fatal: repo not found) | No retry | 0 | — |
| Install deps fail | Retry once | 1 | 5s |
| Test run fail (non-zero exit) | Treat as failure signal, NOT retry | 0 | — |
| Codex CLI returns malformed output | Retry with stricter prompt | 1 | 0s |
| Codex CLI timeout | Retry once with smaller scope hint | 1 | 0s |
| Patch validation fail | Regenerate patch | 2 | 0s |
| Guardrail rejection | Ask Codex to shrink | 1 | 0s |
| Push branch fail (auth) | Fail fast | 0 | — |
| Push branch fail (non-fast-forward) | Force-with-lease, retry | 1 | 0s |
| Open PR fail (already exists) | Update existing, don't error | 0 | — |

After max retries → run goes to `failed` or `abandoned` (depending on whether it's an error or a logical skip).

## Sample DB row lifecycle

```sql
-- T0: user adds repo
INSERT pipeline_runs (id=1, repo_id=42, kind='onboarding', status='pending', stage=null);

-- T1: worker picks up, starts fetch_metadata
UPDATE pipeline_runs SET status='running', stage='fetch_metadata', started_at=now() WHERE id=1;

-- T2: stage done, moves to score_health
UPDATE pipeline_runs SET stage='score_health' WHERE id=1;

-- T3: all stages succeeded
UPDATE pipeline_runs SET status='succeeded', stage='done', finished_at=now() WHERE id=1;
```

For issue-fix pipeline, on abandonment (low repro confidence):
```sql
UPDATE pipeline_runs SET status='abandoned', stage='reproduce',
    abandon_reason='reproduction_confidence_below_threshold' WHERE id=99;
```

## Stage Timeouts

Each stage has a hard timeout. If exceeded, the stage fails:

| Stage | Timeout |
|---|---|
| fetch_metadata | 30s |
| score_health | 60s |
| fetch_profile | 60s |
| build_code_map | 120s |
| analyze_pr_patterns | 180s |
| scan_no_brainers | 120s |
| detect_issues | 180s |
| reproduce | 600s (10m) |
| plan_fix (Codex) | 300s |
| generate_patch (Codex) | 600s |
| validate (run tests) | 900s (15m) |
| guardrail | 30s |
| push_branch | 60s |
| post_comment | 30s |
| open_pr | 30s |

Configurable via env or settings.

## Idempotency

Every stage must be idempotent — re-running it on the same input must produce the same effect. This is critical for retries:

- `fetch_metadata` — reads from GitHub, writes to DB with upsert
- `score_health` — recomputes from signals, overwrites
- `push_branch` — `git push --force-with-lease` (safe even if branch exists)
- `open_pr` — first checks if PR for this issue/branch already exists; if so, updates instead of creating
- `post_comment` — checks `issue_comments` table for existing comment by us; if exists, no-op (does NOT post again)

## Pause Semantics

Pause is per-repo, not per-run. When a repo is paused:
- No new runs are enqueued for that repo
- In-flight runs continue to completion (not cancelled)
- Scheduled traction checks for that repo are skipped until unpaused
