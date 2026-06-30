# OSS Contributor Benchmark And Gap Analysis

Date: 2026-06-28

## Purpose

This document captures the current product benchmark for Mergepath: an agent that
acts like a careful open-source contributor. It compares that benchmark with the
repo's current implementation and identifies the gaps that matter before the
system should run autonomously against real third-party GitHub repositories.

This is an analysis artifact, not an implementation spec. Use it to decide the
next build slice.

## Current Product Direction

Latest owner direction:

- Long-term goal: fully autonomous OSS contribution system.
- `commenting` mode should autonomously investigate issues and post first-contact
  comments.
- `dev` mode should autonomously open PRs after the required signal.
- For the first few weeks, the owner will monitor the system periodically and
  adjust behavior if it makes mistakes.
- The system will use the owner's personal GitHub account.
- Actual third-party OSS repositories are in scope.
- Quality is preferred over speed. Slow, grounded investigation is better than
  fast, low-confidence comments.
- Comment mode is the immediate priority. PR automation should not be expanded
  until comment mode behaves like a strong contributor.
- The system should not take up an issue silently. It should comment first, then
  wait for a real maintainer signal before treating the issue as work to own.

## External Benchmark

Sources used to form the benchmark:

- GitHub Docs: Finding ways to contribute to open source on GitHub
- GitHub Docs: Contributing to open source
- GitHub Docs: Community profiles for public repositories
- Open Source Guides: How to Contribute to Open Source
- OpenSSF Scorecard: security and maintenance signals

A strong human OSS contributor generally does this:

1. Chooses repositories based on fit, activity, contribution rules, maintainer
   responsiveness, license, security posture, and issue quality.
2. Reads `README`, `CONTRIBUTING`, issue templates, PR templates, code of
   conduct, security policy, and recent merged PRs before acting.
3. Selects small, clear, unclaimed issues and avoids vague support requests,
   duplicates, blocked issues, large rewrites, or issues already owned by
   another contributor.
4. Reproduces or investigates the issue honestly. If full reproduction is not
   possible, they say exactly what they checked and where uncertainty remains.
5. Reads the existing thread before commenting, including maintainer replies,
   linked PRs, prior failed attempts, and project-specific context.
6. Comments with specific evidence: attempted commands, observed behavior,
   likely files/functions, one or two possible approaches, and a deferential
   offer to open a focused PR.
7. Waits for a real maintainer signal when the project context calls for it.
8. Creates a narrow fork branch, changes only what is needed, follows local
   style, and avoids drive-by cleanup.
9. Runs repo-relevant validation: install, tests, lint, typecheck, build, and a
   regression check when possible.
10. Opens a PR with a clear title/body, linked issue, testing notes, and
    maintainer-friendly branch settings.
11. Responds to review, updates the branch, closes or backs off when maintainers
    decline, and learns from traction.
12. Protects reputation with conservative rate limits, audit trails, and
    abstention when confidence is not high.

## Production Benchmark For Mergepath

For this product, "production-grade autonomous contributor" means:

| Area | Required behavior |
|---|---|
| Repo selection | Choose repos with clear contribution rules, active maintainers, healthy CI, acceptable license/security posture, and external contributor acceptance. |
| Issue selection | Prefer specific, unclaimed, reproducible, well-scoped issues; skip vague support, duplicates, conflicts, stale maintainer intent, and high-blast-radius changes. |
| Investigation | Build an evidence bundle from issue body, comments, labels, linked PRs, repo docs, code search, local clone, and safe command attempts. |
| First-contact comment | Post only when it can make a grounded, useful comment with evidence and a concrete next step. No generic "can I work on this" comments. |
| Maintainer signal | Promote to fix only on explicit or strongly implied maintainer interest, not on arbitrary thread activity. |
| PR generation | In dev mode, change only what was engaged, follow repo conventions, and never bypass the Codex runner or fork strategy. |
| Validation | Block PR creation unless validation proves the patch is at least locally coherent or the system records an explicit safe exception. |
| GitHub truth | Never show local fallback state as if it were a real GitHub comment, branch, or PR. |
| Reputation safety | Enforce caps, cooldowns, dry-run/approval modes, public action logs, and easy rollback/disable switches. |
| Learning loop | Track outcomes per repo/language/issue type and adapt selection strategy from real maintainer responses. |

## Current Strengths

- The overall product direction is strong: comment first, wait for signal, then
  PR.
- The codebase already has separate operating modes through `app/services/mode.py`.
- The state machine and pipeline logs provide a useful audit trail.
- GitHub access is centralized through `app/services/github_client.py`.
- The Codex path is centralized through `app/services/codex_runner.py`.
- Repository onboarding already includes health scoring, profile detection, code
  mapping, PR pattern analysis, no-brainer scanning, issue detection, and
  engagement kickoff.
- `build_docs/policies/engagement_voice.md` is a good tone policy for comments.
- The frontend exposes useful operator surfaces: repos, issues, comments, live
  logs, PRs, strategy, discovery, and settings.
- Comment mode blocks normal PR creation, which is the right default while the
  system is being hardened.

## Critical Gaps

### 1. Reproduction is not real reproduction

Current file: `app/services/repro_engine.py`

The current "reproduce" stage is primarily an LLM engageability judgment. That
can help decide whether a comment is possible, but it is not equivalent to a
real contributor reproducing or investigating the issue. The field names still
use reproduction/confidence language, which can make the system appear more
grounded than it is.

Required direction:

- Split "engageability" from "reproduction".
- Store an investigation evidence bundle.
- Attempt safe local reproduction when possible.
- When reproduction is not possible, record exactly what was checked and what is
  still uncertain.
- Comments must honestly distinguish "reproduced", "partially verified", and
  "not reproduced but code path looks likely".

Priority: P0 for comment mode.

### 2. Commenting can still harm the owner's personal GitHub reputation

Current files: `app/services/comment_planner.py`,
`app/services/engagement_poller.py`, `app/services/discussion_engager.py`

The voice rules are good, but the decision to comment needs stronger evidence
and abstention. Since the system uses the owner's personal account, a few weak
comments on real projects can damage trust.

Required direction:

- Add a public-action ledger before every comment.
- Add stronger pre-comment gates: repo rules, issue thread state, linked PRs,
  assignee, duplicate signals, existing maintainer stance, and confidence.
- Add an approval or shadow mode for the first monitored period.
- Store why a comment was allowed, not only the final comment body.

Priority: P0 for comment mode.

### 3. Maintainer signal detection is too shallow

Current file: `app/services/engagement_poller.py`

The current model can promote based on broad maintainer replies. A senior
contributor distinguishes between "thanks", "not planned", "maybe", "needs more
info", "PR welcome", and "assigned".

Required direction:

- Classify maintainer replies into explicit go-ahead, soft interest, question,
  rejection, duplicate, already fixed, needs reproduction, and no-action.
- Do not queue fixes on ambiguous replies.
- Treat assignment to another person, linked PRs, and maintainer-owned plans as
  stop signals.

Priority: P0 before dev mode autonomy.

### 4. Validation does not yet enforce a production PR bar

Current file: `app/services/validator.py`

Validation is too limited for fully autonomous PRs. It does not yet guarantee
install, lint, typecheck, build, test, regression, and baseline comparison.

Required direction:

- In dev mode, failed/skipped validation should block PR creation unless an
  explicit policy exception applies.
- Capture commands, exit codes, stderr/stdout excerpts, and environment.
- Prefer repo-defined commands from docs and config over guessed commands.

Priority: P0 before dev mode autonomy. Not required for the first comment-mode
slice except as an investigation signal.

### 5. Local fallback can look like real GitHub success

Current files: `app/services/git_ops.py`, `app/services/pr_writer.py`

The system can continue locally after clone/push/PR creation failures. This is
useful for tests, but production must not show a local placeholder branch or
local PR row as if it were a real upstream GitHub PR.

Required direction:

- Separate offline/test fallback state from real GitHub state.
- Never mark a PR as open unless GitHub returned a real PR URL/number.
- Make fake/local-only actions visually obvious in the UI and logs.

Priority: P0 before dev mode autonomy.

### 6. Repo health is useful but incomplete

Current file: `app/services/health_scorer.py`

The current health score focuses on activity and PR history, but a contributor
also checks community and policy signals.

Required direction:

- Add license, `CONTRIBUTING`, code of conduct, security policy, issue/PR
  templates, stale bot behavior, maintainer response time, external contributor
  merge rate, and CI reliability.
- Use OpenSSF-style signals where practical.

Priority: P1 for better repo selection.

### 7. Issue scoring needs stronger thread intelligence

Current file: `app/services/issue_scorer.py`

The scoring has sensible first-pass filters, but it does not deeply understand
the discussion state. It can overvalue comment count without knowing whether a
maintainer actually engaged.

Required direction:

- Parse all issue comments before engagement.
- Detect maintainer stance, linked PRs, duplicate references, failed attempts,
  stack traces, environment details, and whether the issue is still actionable.
- Prefer issues where the next useful comment is obvious.

Priority: P0 for comment mode.

### 8. Traction loop is not fully wired

Current file: `app/pipeline/worker.py`

The worker exposes traction polling, but the scheduled cron list does not appear
to include it. That means learning from PR outcomes may not run automatically.

Required direction:

- Ensure traction polling is scheduled.
- Track outcomes by repo, language, issue type, comment style, and PR type.
- Feed those outcomes back into repo/issue selection.

Priority: P1; higher once dev mode is active.

### 9. Dev-mode shortcuts are too easy

Current files: `app/api/issues.py`, `web/app/issues/[id]/page.tsx`

Fast-track and retry actions are useful for manual control, but dangerous when
the system is connected to a personal GitHub account and real OSS repos.

Required direction:

- Add explicit confirmation and reason capture for fast-track.
- Hide or disable fast-track by default in public-account mode.
- Require evidence before manual override.

Priority: P1.

### 10. Project docs are partly stale or conflicting

Current files: `build_docs/README.md`, `README.md`, `flow.md`, `trash_docs/*`

Some docs describe PostgreSQL/Celery/JWT/PyGithub, while current code and
`flow.md` describe SQLite/ARQ/no auth/httpx. This makes autonomous development
riskier because agents can follow stale specs.

Required direction:

- Treat `flow.md` plus current code as implementation truth for now.
- Update canonical `build_docs` after decisions are finalized.
- Move stale historical docs clearly out of the implementation path.

Priority: P1 for agent reliability.

## Comment Mode First: Recommended Next Build Slice

The next implementation should focus on making comments genuinely high quality
before expanding PR autonomy.

Recommended slice:

1. Create an `IssueInvestigation` service that gathers:
   - issue body, labels, assignee, linked PRs, and timeline signals
   - all comments with author association
   - repo docs: `README`, `CONTRIBUTING`, issue/PR templates, code of conduct,
     security policy
   - code search/code map hints
   - safe local clone and command attempts where possible
2. Store a structured investigation bundle in the database.
3. Replace the current comment gate with:
   - repo allowed?
   - issue still actionable?
   - thread safe to enter?
   - enough evidence for a useful comment?
   - confidence >= threshold?
4. Generate the first-contact comment from the evidence bundle only.
5. Add a comment review/approval queue or shadow mode for the monitored period.
6. Add a daily audit view: comments posted, skipped issues, reasons, maintainer
   replies, and any risky decisions.

Success criteria for comment mode:

- The bot skips more often than it comments.
- Every posted comment can point to evidence.
- Comments never claim reproduction unless reproduction evidence exists.
- Comments never ask to be assigned.
- Comments never post on duplicate, claimed, stale, rejected, or maintainer-owned
  issues.
- The owner can review all public actions quickly each day.

## Deferred Until Comment Mode Is Solid

Do not prioritize these until the comment system is trustworthy:

- More no-brainer PR automation.
- Faster dev-mode PR creation.
- Aggressive repo discovery.
- Larger patch generation.
- Fully autonomous PR posting without approval.

## Open Product Questions

These decisions affect the implementation:

1. During the first monitored period, should comments require explicit approval,
   or should they post autonomously with a daily audit?
2. Should there be a hard global comment cap per day while using the personal
   GitHub account?
3. Which ecosystems should be preferred first: Python, JavaScript/TypeScript,
   docs-only, or API/library repos?
4. Should the system avoid issues requiring paid external services, cloud
   accounts, browsers, mobile emulators, or private APIs?
5. What is the minimum acceptable evidence level for a comment when full local
   reproduction is not possible?

