# Data Model

**Status:** Canonical domain map for the current schema plus the accepted
self-improving architecture. Existing columns remain defined by SQLAlchemy and
Alembic until each target table is implemented.

## Current domain groups

| Domain | Current tables | Purpose |
|---|---|---|
| User and settings | `users`, `settings` | Single operator identity, encrypted PAT, runtime controls |
| Repository | `repositories`, `repository_health_signals`, `repository_profiles`, `repository_scans`, `repository_pr_patterns`, `repository_understanding` | Two-URL identity, health, code/test map, policy and PR culture |
| Discovery | `discovery_candidates`, `no_brainer_opportunities`, `issues` | Candidate pool and issue lifecycle |
| Fix production | `fix_plans`, `patches`, `validation_results` | Plan, diff, Codex result, and command outcomes |
| Engagement | `issue_comments`, `issue_investigations`, `issue_engagement_replies`, `issue_engagement_snapshots` | Outbound comments, raw/derived replies, current aggregates |
| Contribution outcome | `pull_requests`, `pr_traction`, `repo_strategy` | Fork-to-upstream PR lifecycle and repository strategy |
| Outcome observation | `observed_events`, `outcome_labels`, `follow_through_tasks` | Immutable redacted GitHub revisions, versioned classifications, and local invitation/review SLA state |
| Evidence and action ledger | `repo_playbook_versions`, `policy_versions`, `evidence_bundles`, `action_proposals`, `review_decisions`, `operator_control_audits`, `public_actions` | Versioned proof, exact-content review, authenticated local controls, and non-executing transactional outbox |
| Operations | `pipeline_runs`, `log_events` | State-machine runs, cancellation, errors, local contribution decisions, and live logs |

The two-URL model is load-bearing: `repositories.upstream_*` is the source of
issues and PR targets; `repositories.fork_*` is the push target.

## Self-improving architecture records

The evidence/action records below are implemented by migrations `0008` through
`0010`. M4 implements immutable observation, classification, and local
follow-through state through `0011_add_outcome_observer`. Evaluation and canary
records remain target contracts for later milestones.

### `evidence_bundles`

Immutable proof used by one or more action proposals.

| Field | Type | Rule |
|---|---|---|
| `id` | integer PK | |
| `repo_id`, `issue_id`, `run_id` | FK | Issue may be null for repo-level work |
| `upstream_commit_sha` | string(40) | Required for code claims |
| `issue_snapshot_hash`, `thread_snapshot_hash` | string(64) | Detect stale external state |
| `repo_playbook_version_id` | FK | Exact policy/context used |
| `reproduction` | JSON | Command, exit code, bounded output digest, repeats |
| `diagnosis` | JSON | Inspected paths, symbols, source-backed claims |
| `validation_summary` | JSON | Baseline, regression, lint/build/test results |
| `diff_hash`, `files_changed`, `loc_added`, `loc_removed` | mixed | Patch scope |
| `source_manifest` | JSON | Durable provenance identifiers |
| `content_hash` | string(64), unique | Hash of canonical payload |
| `created_at` | timestamp | Append-only |

Verification is derived by deterministic code; there is no writable
model-authored `verified` flag.

### `repo_playbook_versions`

Immutable repository-specific policy and conventions.

| Field | Type | Rule |
|---|---|---|
| `id`, `repo_id` | PK/FK | |
| `version` | integer | Unique per repo |
| `source_commit_sha`, `source_hash` | string | Policy freshness |
| `hard_rules` | JSON | AI rules, comment/PR policy, prohibited areas |
| `commands`, `pr_conventions`, `voice_profile` | JSON | Verified repository facts |
| `status` | enum | `candidate`, `active`, `retired` |
| `created_at` | timestamp | Immutable |

### `policy_versions`

Global bounded behavior policy.

| Field | Type | Rule |
|---|---|---|
| `id`, `parent_id` | PK/self FK | Immutable lineage |
| `policy_type` | enum | selection, action, style, follow-through |
| `version`, `content_hash` | string | Unique immutable identity |
| `parameters` | JSON | Schema-validated and bounded |
| `status` | enum | `candidate`, `shadow`, `canary`, `active`, `rolled_back`, `retired` |
| `created_by` | enum | `human`, `learner` |
| `approved_by`, `approved_at` | nullable | Required before canary/active |
| `created_at` | timestamp | |

Only one version per policy type may be active. Activation changes a pointer or
status transactionally; it never mutates prior versions.

### `action_proposals`

One intended external action or explicit silent skip.

| Field | Type | Rule |
|---|---|---|
| `id`, `repo_id`, `issue_id`, `pr_id`, `run_id` | keys | Context |
| `action_type` | enum | `open_pr`, `ask_one_question`, `reply_to_review`, `silent_skip` |
| `evidence_bundle_id`, `policy_version_id` | FK | Required except internal skip |
| `payload` | JSON | Draft title/body/branch metadata, redacted |
| `payload_hash` | string(64) | Review binds to exact content |
| `risk_tier` | enum | `low`, `medium`, `high`, `prohibited` |
| `status` | enum | `draft`, `reviewing`, `allowed`, `human_review`, `blocked`, `queued`, `executed`, `invalidated` |
| `invalidated_reason` | string | Stale SHA, policy, issue, or thread |
| `created_at`, `reviewed_at`, `expires_at` | timestamp | Freshness window |

### `review_decisions`

Append-only reviewer result for an exact proposal payload.

| Field | Type | Rule |
|---|---|---|
| `id`, `proposal_id` | PK/FK | |
| `reviewer_type`, `reviewer_version` | string | Deterministic or advisory reviewer |
| `proposal_payload_hash`, `evidence_content_hash`, `policy_content_hash` | string(64) | Prevent payload, evidence, and policy time-of-check/time-of-use drift |
| `verdict` | enum | `allow`, `human_review`, `block` |
| `reason_codes`, `findings` | JSON | Auditable explanation |
| `is_hard_gate` | boolean | Advisory reviewers cannot relax hard gates |

### `operator_control_audits`

Append-only receipt for a local authenticated operator action. It contains the
actor, exactly one target (`proposal_id` or `repo_id`), `approve`, `reject`,
`pause`, or `resume`, the redacted human reason, and previous/resulting state.
The environment-held operator-control token is deliberately not persisted.
| `created_at` | timestamp | Append-only |

### `public_actions`

Transactional outbox plus execution receipt.

| Field | Type | Rule |
|---|---|---|
| `id`, `proposal_id` | PK/FK | One executable receipt per proposal |
| `idempotency_key` | string, unique | Stable across retries |
| `action_type` | enum | Mirrors allowed proposal |
| `status` | enum | `requested`, `executing`, `succeeded`, `uncertain`, `failed`, `cancelled` |
| `github_resource_id`, `github_url` | nullable | External identity after reconciliation |
| `attempt_count`, `last_error_code` | mixed | Bounded retry audit |
| `policy_version_id`, `evidence_content_hash` | keys/hash | Execution provenance |
| `requested_at`, `executed_at`, `reconciled_at` | timestamp | |

### M1 and M2 enforcement details

- Evidence input uses a strict schema with no `verified` field. Verification is
  recomputed from content hashes, repository/playbook ownership, exact SHA
  shapes, source provenance, diagnosis/reproduction, patch scope, and validation
  artifacts.
- Evidence and review rows reject ORM update/delete operations; a new attempt or
  decision appends a new row.
- Credential-shaped keys and GitHub/AWS/auth-header/private-key patterns are
  redacted before hashing and persistence.
- Repository playbook versions are unique by `(repo_id, version)`.
- Policy identity is unique by `(policy_type, version)` and `content_hash`; a
  partial unique SQLite index permits only one `active` policy of each type.
- External proposals require evidence and policy foreign keys. `silent_skip`
  intentionally has neither and cannot create a public-action row.
- Each proposal and stable idempotency key can map to at most one public action.
  Queueing records `requested` state only; M1 contains no GitHub executor.
- Stale upstream SHA, issue hash, thread hash, or playbook version changes the
  proposal to `invalidated` before it can enter the outbox.
- M2 adds nullable `pipeline_runs.decision_path`, `decision_reason`, and
  `decision_context` through `0009_add_contribution_decisions`. They make one
  of the four contribution paths auditable without storing sensitive raw data.
- A non-skip M2 proposal is created only after deterministic evidence checks.
  Missing SHA, missing validated patch, or failed guardrail downgrades to the
  same run's idempotent internal `silent_skip` record.
- M3 adds `review_decisions.policy_content_hash` and
  `operator_control_audits` through `0010_add_self_review_controls`. A policy
  hash mismatch makes all earlier review decisions non-current and forces a
  fresh deterministic review.
- M4 adds `observed_events`, `outcome_labels`, and `follow_through_tasks`
  through `0011_add_outcome_observer`. Only `is_current` and `last_seen_at`
  may change on an observed fact; raw payload and hashes are append-only.

### `observed_events`

Immutable, deduplicated external and pipeline facts.

| Field | Type | Rule |
|---|---|---|
| `id` | integer PK | |
| `source`, `event_type`, `external_id` | string | Unique immutable revision identity |
| `subject_external_id` | string | Stable GitHub resource identity across revisions/deletion reconciliation |
| `repo_id`, `issue_id`, `pr_id`, `public_action_id` | nullable FK | Context |
| `raw_payload_redacted`, `payload_hash` | JSON/string | Exact fact without secrets |
| `occurred_at`, `first_seen_at`, `last_seen_at` | timestamp | |
| `is_current` | boolean | Deleted/edited facts remain auditable |

`external_id` includes the redacted payload hash, so an edited GitHub comment or
PR state appends a new immutable revision. The old fact is marked
`is_current=false`; its raw payload is never rewritten. Missing resources are
likewise marked non-current, preserving a deleted-event audit trail.

### `outcome_labels`

Versioned interpretation of observed facts.

| Field | Type | Rule |
|---|---|---|
| `id`, `observed_event_id` | PK/FK | |
| `taxonomy_version`, `classifier_version` | string | Reproducible label |
| `label`, `reason_codes`, `action_required` | mixed | Feedback taxonomy |
| `confidence` | numeric | Never authorizes a public write by itself |
| `human_override`, `overridden_by`, `overridden_at` | nullable | Preserves original label |
| `created_at` | timestamp | Append-only |

### `follow_through_tasks`

Current local SLA state derived only from a labelled maintainer invitation,
review request, or reputation warning. It never sends a reply or opens a PR.

| Field | Type | Rule |
|---|---|---|
| `source_event_id`, `repo_id`, `issue_id`, `pr_id` | FK | Exact observed fact and work context |
| `action_type` | enum | `open_pr`, `reply_to_review`, or `pause_repo` |
| `status` | enum | `pending`, `fulfilled`, or explicit local `escalated` |
| `reason_codes`, `due_at` | JSON/timestamp | Versioned source reason and configurable SLA deadline |
| `fulfilled_at`, `escalated_at`, `last_evaluated_at` | timestamp | Current reconciliation state; no public mutation implied |

### `evaluation_corpora` and `evaluation_runs`

Freeze training/evaluation inputs and compare candidate policy to baseline.

`evaluation_corpora` stores the included proposal/event/label IDs, filters,
sampling rules, split, and content hash. `evaluation_runs` stores candidate and
baseline policy IDs, code revision, corpus hash, metric denominators, safety
violations, result, and created/finished timestamps.

### `canary_runs`

| Field | Type | Rule |
|---|---|---|
| `id`, `policy_version_id`, `baseline_policy_version_id` | keys | |
| `repo_budget`, `action_budget`, `allowed_action_types` | JSON | Immutable limits |
| `status` | enum | `planned`, `running`, `passed`, `failed`, `rolled_back`, `cancelled` |
| `actions_used`, `warnings`, `violations` | integer | Live counters |
| `rollback_reason`, `started_at`, `finished_at` | nullable | Audit |

## Cross-table invariants

1. A `public_actions` row requires an allowed proposal, current evidence,
   complete hard-gate reviews, an active/canary policy, and an idempotency key.
2. A proposal cannot execute when its payload, evidence, or policy hash differs
   from the hashes in any required review decision.
3. A rolled-back policy cannot authorize new outbox rows.
4. Observed facts are never rewritten to match a later classification.
5. Human override creates a new label or override record; it does not erase the
   classifier output.
6. Learning/evaluation tables have no credentials and no GitHub write path.
7. All schema additions ship through new Alembic migrations; committed
   migrations are never edited.

## Required indexes

- proposals by `(status, risk_tier, created_at)` and `(repo_id, status)`;
- reviews by `(proposal_id, reviewer_type, created_at)`;
- public actions by unique `idempotency_key` and `(status, requested_at)`;
- observed events by unique source identity and `(repo_id, occurred_at)`;
- labels by `(label, taxonomy_version, created_at)`;
- policy versions by `(policy_type, status)`; and
- canaries by `(status, started_at)`.

Detailed column constraints are added to this document together with each
implementation migration so code, Alembic, and the canonical model do not
drift again.
