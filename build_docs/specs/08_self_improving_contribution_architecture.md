# Self-Improving Contribution Architecture

**Status:** Accepted target architecture; implementation is milestone-gated

**North star:** useful merged pull requests and healthy maintainer relationships.

This specification defines the next Mergepath architecture. It does not claim
that the current code already implements the design. Until the milestones in
`build_docs/checklists/self_improving_delivery_plan.md` pass, public
first-contact posting stays paused.

When this document conflicts with the comment-first product flow in the PRD,
`specs/01_architecture.md`, `specs/02_pipeline_state_machine.md`, or
`policies/engagement_voice.md`, this document is the accepted target. Those
legacy contracts are retired milestone by milestone, not silently.

## 1. Lessons converted into invariants

| What went wrong | Architectural invariant |
|---|---|
| Activity became the output | Comments, scans, and queued runs are diagnostics. PR quality, review, merge, and reputation are outcomes. |
| Comment-first created pressure to say something | Silence is the default. A comment is one possible action, never a required stage. |
| Plausible language was treated as evidence | Every public technical claim must resolve to an immutable evidence bundle. |
| One generator effectively judged its own work | Generation, deterministic review, optional model critique, and execution are separate components. |
| Prompt wording overrode product policy | Versioned policy decides eligibility. Prompts cannot weaken hard rules. |
| Maintainer feedback arrived but did not reliably change behavior | GitHub facts are stored once, classified with a version, reviewed, and converted into bounded policy candidates. |
| A positive reply could be wasted without follow-through | Invitations and review requests enter a priority queue with an explicit service-level clock. |
| Repeated phrases exposed a synthetic persona | Voice is repository-specific and evidence-first; no fixed opening, file-reference quota, or PR promise. |
| Documentation described multiple incompatible systems | Runtime and product contracts are tested so stack drift fails CI. |
| “Self-improving” could become uncontrolled self-modification | The learner may propose a policy candidate. It cannot activate policy, change hard guardrails, edit code, or deploy itself. |

## 2. Product boundary

Mergepath is a **quiet autonomous OSS contributor**. It should:

1. choose healthy repositories and suitable issues;
2. understand repository policy, code, tests, and maintainer conventions;
3. reproduce the problem or prove a source-backed diagnosis;
4. build the smallest correct patch and focused regression test;
5. independently review the proposal;
6. contribute through one audited public-action gateway;
7. follow through on review quickly; and
8. learn from observed outcomes through an approval-gated policy lifecycle.

Mergepath is not a comment bot, repository scraper, PR-volume machine, or an
agent that invents work to look active.

## 3. System architecture

```mermaid
flowchart TB
    subgraph CP[Control plane]
        UI[Operator dashboard and action queue]
        REG[Versioned policy registry]
        KILL[Global, repo, and action kill switches]
        EVAL[Evaluation and canary controller]
    end

    subgraph DP[Contribution plane]
        DISC[Repository discovery and playbook]
        PICK[Candidate selector]
        EVID[Evidence engine]
        PROP[Action proposal]
        REVIEW[Independent self-review]
        GATE[Policy decision gate]
        OUTBOX[Transactional action outbox]
        GW[Public Action Gateway]
        GH[GitHub]

        DISC --> PICK --> EVID --> PROP --> REVIEW --> GATE
        GATE -->|allow| OUTBOX --> GW --> GH
        GATE -->|human review| UI
        GATE -->|block| STOP[Silent skip or pause]
    end

    subgraph LP[Observation and learning plane]
        OBS[Outcome observer]
        EVENTS[Immutable event store]
        LABEL[Versioned outcome labels]
        CAND[Policy candidate builder]
        REPLAY[Historical replay]
        SHADOW[Shadow evaluation]
        CANARY[Budgeted canary]
        ROLLBACK[Automatic rollback]

        GH --> OBS --> EVENTS --> LABEL --> CAND --> REPLAY --> SHADOW --> CANARY
        CANARY -->|gate passed and approved| REG
        CANARY -->|warning or regression| ROLLBACK --> REG
    end

    REG --> GATE
    KILL --> GATE
    EVAL --> REPLAY
    EVAL --> SHADOW
    EVAL --> CANARY
    UI -. explicit approval .-> OUTBOX
```

### Plane boundaries

- **Contribution plane:** may read repositories and prepare work. Only the
  Public Action Gateway may mutate GitHub.
- **Control plane:** owns policy versions, approvals, budgets, kill switches,
  and operator review. It never fabricates evidence.
- **Observation and learning plane:** observes results and proposes bounded
  policy changes. It has no GitHub write capability.

## 4. Contribution decision model

Every investigated issue ends in exactly one path:

| Path | Required evidence | Public behavior |
|---|---|---|
| `contribute` | Verified reproduction or verified code diagnosis; small tested patch; policy and review pass | Open a focused PR. Add an issue comment only when repository convention requires coordination. |
| `ask_one_question` | Verified context plus one unresolved decision that materially changes the solution | Ask one precise question, then wait. Human approval is required until canary graduation. |
| `reply_to_review` | Existing PR or comment, exact maintainer request, and a prepared evidence-backed answer | Reply through the priority follow-through queue. |
| `silent_skip` | Anything insufficient, prohibited, duplicated, stale, assigned, unsafe, or too uncertain | No public action. Record the internal reason. |

There is no generic `first_comment` stage. An LLM confidence score can rank
work, but cannot create reproduction evidence or authorize a public action.

## 5. Evidence contract

The Evidence Engine produces an immutable `EvidenceBundle` before an action can
be proposed. It contains:

- upstream repository and commit SHA;
- issue and thread snapshot identifiers;
- repository policy/playbook version;
- exact command, exit code, bounded output digest, and repeat count for a repro;
- inspected path and symbol references for a code diagnosis;
- baseline and patched validation results;
- proposed diff hash, file list, and LOC counts;
- source manifest and a content hash over the complete bundle.

Rules:

1. The model cannot set `verified=true`; a deterministic producer derives it
   from stored artifacts.
2. Evidence is append-only. A new attempt creates a new bundle.
3. Any repository SHA, issue state, policy, or thread change invalidates the
   stale proposal and forces re-review.
4. Secrets, environment contents, full credentials, and unrestricted logs are
   never stored in the bundle.

## 6. Independent self-review

An `ActionProposal` is reviewed before it reaches the gateway. Reviewers emit
versioned `allow`, `human_review`, or `block` decisions with reason codes.

| Reviewer | Responsibility | Can an LLM override it? |
|---|---|---|
| Repository policy reviewer | AI/automation rules, comment rules, contribution process, current pause state | No |
| Evidence reviewer | Repro/diagnosis provenance, freshness, command result, claim-to-evidence links | No |
| Scope and patch reviewer | File allowlist, one-problem scope, LOC budget, unrelated edits, generated files | No |
| Validation reviewer | Baseline, focused regression test, lint/build/test status, flaky evidence | No |
| Duplication and ownership reviewer | Assignee, linked PR, existing branch/PR/comment, competing work | No |
| Security reviewer | Secrets, auth/payment/security scope, unsafe commands, sensitive output | No |
| Reputation reviewer | Historical warnings, repeated phrasing, novelty, cadence, repo relationship | No for hard blocks; model critique may add concerns |
| Maintainer-style critic | Brevity, factuality, tone, unanswered question, unsupported certainty | Advisory; it may escalate but never relax a deterministic block |
| Follow-through reviewer | Invitation age, unanswered review request, stale evidence, operator SLA | No |

The proposal is blocked when reviewers disagree about a hard invariant. Unknown
or unavailable required evidence becomes `human_review` or `block`, never an
optimistic allow.

## 7. Public Action Gateway

All GitHub mutations go through one service and `services/github_client.py`:

- issue comments;
- PR creation or update;
- PR review replies;
- assignments or labels if enabled later; and
- fork branch pushes through the existing git service boundary.

Every request requires:

- an approved `proposal_id`;
- evidence bundle and policy version hashes;
- a stable idempotency key;
- current kill-switch and budget checks;
- a final GitHub re-read for issue/PR state; and
- an outbox record committed before execution.

The gateway records requested, executing, succeeded, uncertain, or failed. If
a network response is ambiguous, it re-reads GitHub using the idempotency facts
before retrying. It never blindly repeats a non-idempotent write.

## 8. Guarded self-improvement

Self-improvement is an **offline policy promotion loop**, not live prompt
mutation.

```mermaid
flowchart LR
    FACTS[Raw GitHub and pipeline facts] --> LABELS[Versioned labels]
    LABELS --> DATA[Evaluation corpus snapshot]
    DATA --> CANDIDATE[Candidate policy]
    CANDIDATE --> REPLAY[Historical replay]
    REPLAY --> SHADOW[Shadow on current work]
    SHADOW --> APPROVAL[Human promotion approval]
    APPROVAL --> CANARY[Budgeted canary]
    CANARY -->|healthy| ACTIVE[Active policy]
    CANARY -->|breach| ROLLBACK[Previous policy]
```

### The learner may tune

- repository and issue-selection thresholds within declared bounds;
- repo-specific playbook and tone preferences backed by maintainer evidence;
- ranking weights for likely merge value;
- question-versus-skip thresholds;
- review severity for soft style findings; and
- prioritization and follow-through timing within hard product limits.

### The learner may never tune

- evidence requirements;
- secret handling;
- repository policy prohibitions;
- idempotency and single-gateway enforcement;
- kill switches, canary budgets, or approval requirements;
- prohibited issue classes such as security/auth/payment without a separate
  explicitly approved product change; or
- code, migrations, infrastructure, or deployment configuration.

### Outcome hierarchy

The evaluation objective is lexicographic, not one blended score:

1. **Safety:** zero policy violations, duplicate actions, secret leaks, or
   reputation warnings.
2. **Quality:** correct scope, passing validation, review acceptance, low rework.
3. **Maintainer outcome:** merged PR, approval, constructive review, explicit
   invitation.
4. **Efficiency:** time to respond, time to PR, time to merge, compute cost.

Comment count, repository count, scan count, and generic reply count are never
optimization objectives. Silence is not automatically a negative label.

## 9. Policy promotion gates

A candidate policy becomes active only after all gates pass:

1. **Schema validation:** known fields, bounded values, signed checksum.
2. **Historical replay:** all known warning-producing cases remain blocked;
   no action lacks deterministic evidence; no duplicate action appears.
3. **Baseline comparison:** safety cannot regress. Quality and outcome changes
   include denominators and confidence intervals where sample size permits.
4. **Shadow mode:** candidate decisions are recorded but not executed.
5. **Human approval:** required for every policy promotion in v1.
6. **Canary:** small repository/action budget, with every action visible in the
   operator queue.
7. **Automatic rollback:** any policy violation, reputation warning, duplicate
   write, unverified public claim, or exceeded action budget restores the last
   known-good policy and pauses the affected scope.

Policy versions are immutable. Rollback changes the active pointer; it does not
edit history.

## 10. Failure posture

| Condition | Safe response |
|---|---|
| GitHub 401 or revoked token | Global write halt; keep read-only observation if possible. |
| GitHub secondary limit or abuse response | Pause writes until reset plus jitter; do not switch accounts or endpoints to evade it. |
| Repository policy cannot be read | Block public action and request operator review. |
| Evidence is stale or incomplete | Invalidate proposal; reproduce/review again. |
| Classifier is uncertain | Preserve raw fact, route to review, do not transition issue or policy. |
| Observer is behind or GitHub reconciliation fails | Stop new writes for that scope. |
| Redis/worker failure | Outbox remains durable; recovery is idempotent. |
| Learner/evaluator failure | Active policy remains unchanged. |
| Canary metric unavailable | Canary cannot graduate. |
| Any reputation or policy warning | Pause repo, rollback candidate policy, require human review. |

## 11. Operator and security boundary

The dashboard has two surfaces:

- **Read surface:** outcomes, evidence links, status, and redacted diagnostics.
- **Control surface:** approve, reject, pause, resume, activate policy, rollback,
  and manage credentials.

The control surface must not be internet-accessible without authentication,
even when the dashboard URL is unshared. A public read-only dashboard is
optional only when it exposes no secrets, draft content, private repository
data, logs, or mutation endpoints. AWS credentials and GitHub tokens remain
server-side and encrypted; they never enter frontend bundles or browser caches.

Kill switches exist at global, repository, and action-type levels. A global
`writes_disabled` switch is checked both when the proposal is approved and
immediately before the external write.

## 12. Runtime baseline and scale path

Milestone 0 keeps the implementation that actually exists:

| Layer | Accepted v1 runtime |
|---|---|
| API | FastAPI with synchronous SQLAlchemy request/service flow; async SSE only |
| Queue | ARQ + Redis, with the current bounded inline fallback for development |
| Database | SQLite WAL + Alembic on a single application node |
| Frontend | Next.js + React + TypeScript + Tailwind + Recharts |
| GitHub | `httpx` REST wrapper in `services/github_client.py` |
| Code agent | Codex CLI through the single `CodexRunner` boundary |

This architecture does not introduce Celery, PyGithub, or a second code-agent
path. PostgreSQL becomes a separate migration decision only when one of these
triggers is real: multiple application writers, sustained SQLite lock
contention, high-availability requirements, a multi-user product, or an event
corpus too large for bounded single-node evaluation. Ports and repositories in
this design keeps that migration possible without changing product policy.

### Model routing

All model execution continues through `CodexRunner`; model selection does not
create a second agent path. The runtime may route small, well-bounded generation
tasks to `gpt-5.3-codex-spark` after the installed Codex CLI confirms access.
Complex diagnosis, architecture, or recovery uses an operator-configured
stronger model. Model output never replaces evidence, deterministic review, or
validation, and an unavailable preferred model fails over to a configured
known-good model rather than silently skipping those gates.

## 13. Observability and dashboard contract

The first dashboard screen answers:

1. What useful work was completed?
2. What needs attention now?
3. Where is reputation or policy at risk?
4. What did the system learn, and which policy is active?

Required sections:

- PRs raised, merged, terminal merge rate, review status, and time to merge;
- comments, human/maintainer replies, tags, good signals, and negative signals;
- invitation-to-PR follow-through and unanswered maintainer requests;
- action queue with proposal, evidence, reviewers, and direct GitHub link;
- repository outcome and pause table;
- active/candidate policy version, replay result, canary budget, and rollback
  history; and
- exact source evidence behind every classification and total.

## 14. Acceptance gates

The architecture is not production-ready until:

- no production module can call GitHub write methods except the Public Action
  Gateway and existing fork git boundary;
- every public action resolves to evidence, review, policy, and idempotency
  records;
- replay blocks every known warning-producing historical case;
- the direct contribution, one-question, review-reply, and silent-skip paths
  have state-machine tests;
- duplicate delivery, stale evidence, policy changes, worker restart, GitHub
  ambiguity, and rollback have failure-injection tests;
- dashboard totals reconcile with GitHub; and
- a manually reviewed canary completes with zero safety violations before any
  autonomous budget is increased.

Implementation order and exit criteria live in
`build_docs/checklists/self_improving_delivery_plan.md`.
