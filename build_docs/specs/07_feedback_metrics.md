# Feedback Intelligence and Review Dashboard

## Purpose

Mergepath must measure contribution outcomes, not activity alone. A comment is
not successful merely because someone replied, and a maintainer reply is not a
go-ahead unless it explicitly authorizes contribution work.

This spec is canonical for reply classification, comment review metrics, and
the dashboard review queues.

## Source of truth

- `issue_comments`: comments drafted or posted by Mergepath.
- `issue_engagement_replies`: one auditable row per external GitHub reply,
  uniquely keyed by issue and GitHub comment id.
- `issue_engagement_snapshots`: fast current aggregates for one contacted
  issue. Snapshots are derived from the GitHub thread and may be rebuilt.
- `pull_requests` and `pr_traction`: PR lifecycle and review outcomes.

GitHub remains authoritative. Deleted replies are retained for audit but marked
`is_current=false` and excluded from current dashboard metrics.

## Reply taxonomy

| Signal | Meaning | Operator action | Good signal | Stops work |
|---|---|---|---|---|
| `explicit_go_ahead` | Maintainer explicitly invites a PR | `open_pr` | yes | no |
| `positive_feedback` | Maintainer validates the contribution without authorizing a PR | none | yes | no |
| `needs_information` | Maintainer asks for evidence or reproduction details | `review_reply` | no | no |
| `question` | Maintainer asks a material question | `review_reply` | no | no |
| `direction_change` | Maintainer corrects the diagnosis or requests another approach | `review_reply` | no | no |
| `reputation_warning` | Maintainer calls the activity spam/low-value or threatens a block | `pause_repo` | no | yes |
| `policy_objection` | Maintainer cites an AI, automation, or contribution-policy conflict | `pause_repo` | no | yes |
| `duplicate` | Work is duplicated | `stop` | no | yes |
| `already_fixed` | The issue has already been resolved | `stop` | no | yes |
| `already_in_progress` | Another PR/person already owns the work | `stop` | no | yes |
| `rejected` | Out of scope, unsupported, by design, or not planned | `stop` | no | yes |
| `neutral` | Maintainer context without explicit intent | none | no | no |
| `contributor_context` | Non-maintainer human reply | review only when it mentions us | no | no |
| `bot` | Automated response | none | no | no |

Classification is deterministic, versioned, and stores the matching reason.
Reclassification must be possible without changing the raw GitHub fact.

## Promotion rule

Only either of these transitions `commented -> engaged`:

1. `explicit_go_ahead` from an owner, member, or collaborator.
2. The issue is assigned to the authenticated Mergepath GitHub user.

Questions, acknowledgements, corrections, and generic maintainer replies remain
in review. Reputation and policy warnings pause the entire repository.

## Public-comment value gate

An LLM engageability score is not reproduction evidence. Mergepath may post a
first-contact comment only when an investigation records at least one of:

- a targeted command that independently reproduced the reported failure; or
- a verified code diagnosis that adds a new, source-backed fact to the thread.

Issue summaries, speculative implementation suggestions, and generic requests
for more information are internal drafts only. Automatic nudges are disabled;
silence expires to `stale` after the response plus grace window.

Repository policy files and prior maintainer feedback are hard gates. A stored
AI/automation prohibition, no-comment rule, or prior reputation/policy warning
pauses the repository before another public action.

## KPI definitions

All dashboard windows are based on first-contact post time unless a metric is
explicitly an event metric.

| KPI | Definition | Denominator / target |
|---|---|---|
| Comments posted | Count of posted Mergepath comments, split by kind and repo | absolute |
| Conversations started | First contacts with at least one external reply | synced first contacts |
| Human reply rate | First contacts with maintainer or contributor replies | synced first contacts |
| Maintainer reply rate | First contacts with a maintainer reply | synced first contacts |
| People replied | Distinct non-bot GitHub logins | absolute |
| People tagged us | Distinct external logins whose replies explicitly `@mention` our login | absolute |
| Good signals | `explicit_go_ahead + positive_feedback` replies | synced first contacts and comments posted |
| Explicit go-ahead | Contacted issues with at least one current explicit invitation | first contacts |
| Needs review | Issues with current `review_reply` or `pause_repo` action | absolute queue |
| Negative signals | Reputation, policy, rejection, duplicate, fixed, or already-in-progress replies | first contacts |
| PRs raised | PR `opened_at` event in the window | absolute |
| PRs merged | PR `merged_at` event in the window | PRs raised and terminal PRs |
| Merge rate | Merged / (`merged + closed`) | terminal PRs |
| Comment-to-PR conversion | First-contacted issues that produced a PR | first contacts |
| Time to first human reply | First human reply time minus first-contact post time | p50 and p90 |
| Time to merge | Merge time minus PR open time | p50 and p90 |

Bots must always be shown separately from humans. Maintainers and other
contributors must never be merged into one responder category.

## Review dashboard

The primary review flow is:

1. Headline outcomes: comments, people, mentions, good/negative signals, PRs.
2. Action queue: pause-repo warnings, requested replies, explicit PR invitations.
3. Signal distribution: mutually exclusive conversation outcomes that reconcile
   to total first contacts, including unsynced and bot-only states.
4. Repository table: comments, replies, mentions, good/negative signals, PRs,
   merge outcomes, and most recent response.
5. Comment ledger: every outbound comment with its reply counts, latest signal,
   required action, and direct GitHub evidence link.

The iPhone layout must keep the headline and action queue scannable before long
tables. Long review tables use compact cards and must not create horizontal
overflow.

## Delivery milestones

1. Freeze and audit production revision, runtime, GitHub data, and UI.
2. Backfill versioned reply facts and validate counts against legacy snapshots.
3. Activate conservative reply actions and repository safety gates.
4. Ship outcome-first Results, Comments, and PR review screens.
5. Run migrations, backend tests, lint, types, build, PWA checks, and desktop /
   iPhone browser QA.
6. Deploy through the established branch-and-EC2 process, backfill all contacted
   issues, compare pre/post counts, and only then enable posting.
