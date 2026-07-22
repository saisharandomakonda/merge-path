# Self-Improving Architecture Delivery Plan

**Reference branch:** `codex/self-improving-contribution-architecture`

**Implementation branches:** one `codex/mN-*` branch and implementation PR per
milestone, based on the accepted reference plus every completed predecessor.

**Rule:** each milestone is a separate implementation PR. Public first-contact
posting remains paused until Milestone 6 passes.

## Milestone map

```mermaid
flowchart LR
    M0[M0 Truthful baseline] --> M1[M1 Evidence and action ledger]
    M1 --> M2[M2 Contribution-first pipeline]
    M2 --> M3[M3 Independent self-review]
    M3 --> M4[M4 Outcome dashboard and follow-through]
    M4 --> M5[M5 Offline learning and replay]
    M5 --> M6[M6 Shadow, canary, rollback]
    M6 --> M7[M7 Controlled autonomy]
```

## M0 — Truthful baseline and freeze

Deliver:

- reconcile stack, product, pipeline, and deployment documentation;
- inventory every GitHub write call and current bypass;
- keep global first-contact writes disabled;
- record the active deployed commit, policy, prompts, and historical corpus;
- define baseline PR, reply, warning, and follow-through metrics.

Exit tests:

- documentation contract test passes;
- current feedback tests pass;
- no audit/report artifacts or secrets enter the branch;
- live state is unchanged by the architecture work.

## M1 — Evidence and action ledger

**Local status (July 20, 2026):** implemented and validated on
`codex/m1-evidence-action-ledger`; not deployed and incapable of executing a
GitHub action.

Deliver:

- immutable evidence bundles with deterministic verification;
- action proposals, reviewer decisions, policy versions, and public-action rows;
- transactional outbox and stable idempotency keys;
- migration and read-only API endpoints for evidence/proposal inspection.

Exit tests:

- an LLM-supplied boolean cannot create verified evidence;
- stale SHA, issue, thread, or repository policy invalidates a proposal;
- duplicate queue delivery creates at most one external-action record;
- secrets are redacted from evidence and logs.

## M2 — Contribution-first pipeline

**Local status (July 20, 2026):** implemented and validated on
`codex/m2-contribution-first-pipeline`; not deployed. The branch prepares
local evidence-bound proposals only. GitHub writes, forks, remote pushes,
issue comments, and PR creation remain disabled pending M3 review and the
later shadow/canary gates.

Deliver:

- replace the mandatory `first_comment` stage with four explicit decisions:
  contribute, ask one question, reply to review, or silent skip;
- build and test before proposing a direct PR;
- remove mutation callers from contribution services and reserve the
  non-executing Public Action Gateway as the sole future execution boundary;
- remove duplicate prompt definitions, forced phrases, fixed word bands, and
  automatic PR promises.

Exit tests:

- all four paths have state-machine coverage;
- no public action occurs without current evidence and policy;
- assigned, duplicated, prohibited, unsupported, or low-confidence issues skip;
- focused patch, baseline, regression, scope, and idempotency tests pass.

**M2 implementation notes:** `PipelineRun` records the selected path, reason,
and redacted context. A `contribute` path must have a current upstream SHA, a
small locally committed patch, a passing persisted validation result, and a
local PR draft before it can create an `open_pr` proposal. A missing fact
downgrades the run to an explicit `silent_skip` proposal.

## M3 — Independent self-review and operator approval

**Local status (July 20, 2026):** implemented and validated on
`codex/m3-independent-self-review`; not deployed. Every local proposal now
receives deterministic and advisory review before it enters the operator queue.
The queue can record authenticated local approve, reject, pause, and resume
decisions, but the Public Action Gateway remains non-executing and GitHub
writes remain disabled.

Deliver:

- deterministic policy, evidence, scope, validation, duplication, security,
  reputation, and follow-through reviewers;
- separate advisory maintainer-style critic;
- allow, human-review, and block decision aggregation;
- iPhone-friendly operator queue with evidence and reviewer reasons.

Exit tests:

- advisory critique cannot override a deterministic block;
- reviewer disagreement on a hard invariant blocks;
- policy changes between review and execution force re-review;
- approve/reject/pause actions are authenticated and audited.

**M3 implementation notes:** reviewer decisions bind the proposal payload,
evidence, and policy content hashes. Policy-hash drift makes prior reviews
non-current and returns the proposal to `reviewing`. The `maintainer_style`
critic is advisory only: it can escalate to human review but cannot relax or
override a deterministic block. State-changing local controls require the
environment-held `OPERATOR_CONTROL_TOKEN`; the token is never stored in the
database, returned by an API, or placed in frontend code.

## M4 — Outcome observer, follow-through, and dashboard

**Local status (July 20, 2026):** implementation and regression validation are
complete on `codex/m4-outcome-observer-dashboard`. The milestone now enters a
multi-day local observation soak; it is local-only and read-only against
GitHub. AWS and the deployed dashboard remain unchanged.

Deliver:

- immutable GitHub facts plus versioned derived classifications;
- PR review, CI, merge/close, tags, invitations, and unanswered requests;
- priority queue for maintainer invitations and review requests;
- outcome-first dashboard with exact GitHub evidence links.

Exit tests:

- totals reconcile against fresh GitHub reads;
- bots, contributors, and maintainers remain separate;
- deleted/edited events preserve history and current-state semantics;
- every invitation either produces a timely PR/reply or an explicit operator
  escalation.

## M5 — Offline learning and historical replay

Deliver:

- immutable evaluation-corpus snapshots;
- outcome labeler with human override and classifier version;
- bounded policy-candidate builder;
- baseline-versus-candidate replay report over the full historical corpus.

Exit tests:

- all known warning-producing cases are blocked;
- zero unverified public actions and zero duplicates in replay;
- safety never regresses against the active policy;
- sparse or uncertain data keeps the active policy unchanged;
- learner has no code, deployment, secret, or GitHub write capability.

## M6 — Shadow, canary, and rollback

Deliver:

- shadow decisions on live candidates without public writes;
- configurable model routing through the existing `CodexRunner` boundary:
  routine generation may use `gpt-5.3-codex-spark` after an availability check,
  while complex work uses an operator-configured stronger model;
- deterministic validation remains mandatory regardless of model choice;
- human promotion approval;
- canary budgets by repo and action type;
- automatic rollback to the last known-good immutable policy.

Initial canary:

- first complete a 48–72 hour local shadow soak with GitHub writes disabled;
- sandbox repository first;
- then at most five approved upstream repositories;
- maximum one public action per repository;
- every action manually approved;
- no first-contact comment unless it is the approved one-question path.

Immediate rollback triggers:

- any policy or reputation warning;
- duplicate action;
- unsupported or unverified public claim;
- secret exposure;
- action-budget breach; or
- missing GitHub reconciliation.

Exit tests:

- injected trigger restores the previous policy and pauses writes;
- queued actions under the rolled-back policy cannot execute;
- canary dashboard shows denominator, budget, reviewer decision, and evidence.

## M7 — Controlled autonomy

Deliver only after a successful canary:

- increase autonomous budget one dimension at a time;
- keep local read-only discovery, replay, and shadow operation free of any
  artificial daily action quota; machine concurrency remains bounded;
- keep policy promotion human-approved in v1;
- keep question comments manual until enough labeled examples exist;
- review outcome and safety metrics after every budget change.

Exit gate:

- zero safety violations;
- demonstrated PR follow-through;
- trustworthy GitHub reconciliation;
- operator can pause globally in one action; and
- rollback drill has been completed successfully.

## Validation suite for every implementation PR

```powershell
.\.venv\Scripts\python.exe -m pytest -x
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m mypy app
npm --prefix web test
npm --prefix web run typecheck
npm --prefix web run lint
npm --prefix web run build
```

Run external-action E2E tests only in a dedicated sandbox repository. Never use
an upstream public repository as a development fixture.
