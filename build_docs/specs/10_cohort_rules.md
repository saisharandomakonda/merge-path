# 10 — Cohort v1: the ten repositories, and the rules for working them

**Status:** selected 2026-08-14 from live data, pinned in `docs/northstar/cohort_v1.json`.
**Depends on:** `09_paced_contribution_architecture.md` (caps, spacing, queue horizon).
**Activates:** on GitHub reinstatement, behind `paced_mode`.

---

## 1. How these ten were chosen

Scored against the 84 repositories already in the working pool, using their
live health signals plus our own engagement record.

**Two of the four intended signals turned out to be unusable.**
`maintainer_response_rate` reads 0.0 on all 84 repositories and
`external_merge_rate` reads 1.0 on all 84 — those are defaults, not
measurements, and under the original weighting every repository tied at 0.65.
Selection therefore used only fields that actually vary:

| Signal | Range across the pool | Weight in the decision |
|---|---|---|
| Median review hours | 0.1 – 291 h | Primary — a slow queue converts nothing |
| Days since last commit | 0 – 18 | Gate — anything past ~14 days was dropped |
| Open eligible issues | 4 – 152 | Supply floor — ≥ 45 to sustain a week |
| Inbound events per comment we sent | 0.1 – 68 | Best available proxy for "do they engage" |

`repo_curation.score_repo` still carries the responsiveness weighting. It is
correct for when the signals are real; **re-measure on reinstatement** and
re-run selection before trusting it. Until then this pinned list stands.

### The cohort

| # | Repository | Review | Last commit | Eligible | Sent | Inbound |
|---|---|---|---|---|---|---|
| 1 | posit-dev/py-shiny | 0.5 h | 6 d | 67 | 17 | 144 |
| 2 | rotki/rotki | 0.4 h | 4 d | 73 | 5 | 19 |
| 3 | eclipse-sumo/sumo | 19 h | 1 d | 70 | 3 | 76 |
| 4 | getsolus/packages | 8.4 h | 0 d | 80 | 8 | 46 |
| 5 | OWASP/Nest | 12.7 h | 0 d | 73 | 6 | 27 |
| 6 | milvus-io/pymilvus | 0.1 h | 9 d | 78 | 20 | 84 |
| 7 | holoviz/hvplot | 2.7 h | 14 d | 64 | 16 | 148 |
| 8 | catalyst-cooperative/pudl | 12.1 h | 4 d | 74 | 15 | 26 |
| 9 | LMFDB/lmfdb | 10 h | 1 d | 77 | 17 | 45 |
| 10 | ROCm/TheRock | 9.3 h | 1 d | 49 | 9 | 31 |

Deliberate spread: a web framework, a finance app, a traffic simulator, distro
packaging, a security org, a database client, a plotting library, an energy
data pipeline, a mathematics database, a GPU stack — 136 to 4,129 stars.
A single ecosystem going quiet cannot idle the whole cohort.

Notable exclusions are recorded in `cohort_v1.json` with reasons. Two matter:
`Scottcjn/rustchain-bounties` had the best return ratio in the entire pool (68)
and was **dropped anyway** — it is a bounty repository, and paid-task volume is
not the contribution culture this exists to build. `Priivacy-ai/spec-kitty` is
our own sandbox, not an upstream target.

---

## 2. Rules for the week

### Volume, per the paced architecture

- **≤ 72 comments/day** total (the 20-minute spacing binds before the 100 cap).
- **≤ 10 PRs/day** total, ≥ 2 hours apart.
- **≤ 25 comments/day and ≤ 10 PRs/day per repository** — unchanged from the
  existing per-repo caps, and far above what ten repos will actually need.
- Comments and PRs run on **independent clocks**; a ready PR never waits behind
  a comment's gap.

### Per-repository restraint

These are the rules that make ten repositories a relationship rather than a
target:

1. **At most 2 outstanding unanswered comments per repository.** An outstanding
   comment is one posted with no maintainer reply yet. Hit the limit and that
   repository is skipped until someone answers or the thread ages out. Already
   enforced by `max_outstanding_comments_per_repo`.
2. **One action per issue thread, ever.** No second comment on a thread we have
   already spoken in, unless a maintainer addressed us directly.
3. **Never open a competing PR** on an issue that already has a linked PR.
4. **One problem per PR.** No drive-by cleanups bundled in.
5. **Answer before asking again.** If a maintainer replied to us anywhere in a
   repository, the reply is the next action for that repository — ahead of any
   new comment or PR. This is what the follow-through queue is for.

### What may be said

- **No claim beyond recorded evidence.** If we did not run it, we do not say we
  ran it. Validation is only described where a baseline actually existed
  (`differential_validation`, `pr_writer.validation_line`).
- **One question per comment, at most.** A comment that asks three things gets
  answered zero times.
- **No AI disclosure, and no AI references** in any posted content — the
  owner's standing rule. Repositories whose CONTRIBUTING *requires* disclosure
  are skipped entirely (`repo_requires_ai_disclosure`); we do not post there at
  all rather than violate either rule.
- Comments are short, specific, and about the issue in front of us. That is a
  writing-quality bar, not an attempt to look like anything we are not.

### Invitations and replies

An "invitation" is a maintainer asking us to do something: *"PR welcome"*,
*"can you submit a fix?"*, a review request, or a direct question. These are
the highest-value events in the whole system and are handled by the
follow-through queue:

- Every invitation becomes a `FollowThroughTask` with a **24-hour SLA**
  (`follow_through_sla_hours`).
- An `open_pr` invitation promotes to a contribution run; a
  `reply_to_review` invitation promotes to an engagement run.
- If the SLA passes and we cannot deliver, the system **withdraws honestly**
  rather than going silent — a short comment saying we could not, and why.
- Promotions are gated on GitHub being readable. Blind, tasks keep their due
  dates and promote the moment access returns; nothing is dropped.

### Cohort tenure

- **Held 7 days.** No mid-week swaps — that would abandon exactly the
  conversations the cohort exists to sustain.
- At tenure end, re-score and re-select. A repository that produced no
  maintainer response in a full week of correct work is evidence about that
  repository, and it rotates out.
- Repositories outside the cohort are paused with `pause_reason =
  not_in_cohort`. They are not retired and not forgotten.

---

## 3. Expected shape of a week

Ten repositories, 72 comments/day and 10 PRs/day ceilings, 2-outstanding cap
per repository. The binding constraint is not the daily cap — it is the
outstanding-comment rule. With ten repositories at 2 outstanding each, the
system holds at most 20 unanswered comments at any moment, and only posts more
as maintainers reply.

Realistically that is **20–40 comments and 5–10 PRs a day**, rising if
maintainers engage and falling to near zero if they do not. That responsiveness
is the point: the volume is a consequence of conversations, not a target set in
advance.

Against the original north star (70–100 comments/day), this is deliberately
lower. The previous design hit that number and produced 900 comments, 190 PRs,
**zero merges**, and a restricted account.

---

## 4. Activation checklist

1. GitHub reinstates the account (`users/<account>` → 200, core limit 5000).
2. Let the 14-day recovery ramp run — 20 comments / 3 PRs a day. Paced caps
   apply on top; the tighter wins.
3. Re-measure `maintainer_response_rate` and `external_merge_rate`; confirm
   they are no longer degenerate.
4. Set `PACED_MODE=true`, deploy, confirm the deployed SHA.
5. Confirm the cohort loaded from `cohort_v1.json` and the other 74
   repositories show `pause_reason = not_in_cohort`.
6. Watch day one: no two sends of the same class closer than their floor, and
   no repository above 2 outstanding comments.
