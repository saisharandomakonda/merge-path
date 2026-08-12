# 09 — Paced Contribution Architecture

**Status:** design complete, implemented on `claude/paced-contribution-redesign`, not yet deployed.
**Supersedes for output shaping:** the volume-mode thresholds in `PRD §volume`, `docs/northstar/volume_plan.html`.
**Precondition for deployment:** GitHub reinstates the operator account. See §8.

---

## 1. Why this exists

Volume mode was tuned for one number: actions per day. It reached roughly 900
comments and 190 pull requests in a week across 84 repositories, and on
2026-08-07 the account was restricted. The restriction was not a bug in the
sender — every gate worked. It was the design working exactly as specified,
toward a specification that GitHub's anti-spam systems classify as abuse.

Three properties of volume mode caused it:

| Property | Consequence |
|---|---|
| Unbounded burst within the daily cap | 100 sends could leave in 100 minutes; secondary rate limits trip on burst, not totals |
| 84 repositories, fast rotation | No repository ever saw us twice; every comment read as a drive-by from a stranger |
| Cap chosen as a ceiling to reach | The system treated 1000/day as a target rather than a limit |

Paced mode changes all three. It is not volume mode with smaller numbers — it
is a different objective function: **conversations that land**, measured by
maintainer replies and merges, not by actions emitted.

---

## 2. Solution architecture

```mermaid
flowchart TB
    subgraph Discovery["Discovery & Curation — daily"]
        SCAN[Repository scanner<br/>health signals]
        CUR["repo_curation.select_cohort<br/>score → top 10 → hold 7 days"]
        SCAN --> CUR
    end

    subgraph Production["Production — hourly, bounded"]
        SCHED["contribution_scheduler<br/>stops at queue ceiling"]
        PIPE[Pipeline: investigate → patch → validate]
        REV[Independent review chain]
        SCHED --> PIPE --> REV
    end

    subgraph Delivery["Delivery — outbox worker, 1/min sweep"]
        CAPS["Daily caps<br/>100 comments / 10 PRs"]
        GAP["Spacing floor<br/>20 min / 120 min"]
        CRED[Credential circuit breaker]
        GW[public_action_gateway]
        CAPS --> GAP --> CRED --> GW
    end

    CUR -->|cohort repo_ids| SCHED
    REV -->|allowed proposals| Q[(Queue<br/>≤ 1 day of capacity)]
    Q --> CAPS
    GW --> GH[(GitHub)]
    GH -.->|replies, merges| SCAN

    style Q fill:#2d3748,color:#fff
    style GH fill:#1a202c,color:#fff
```

The three subsystems are decoupled by the queue. Production may stall for hours
without delivery noticing; delivery may hold for days (as it does now, under the
credential breaker) without production corrupting state.

---

## 3. Workflow architecture

```mermaid
sequenceDiagram
    participant Cron as Hourly cron
    participant Cohort as repo_curation
    participant Sched as scheduler
    participant Pipe as pipeline
    participant Q as outbox queue
    participant Out as outbox worker
    participant GH as GitHub

    Cron->>Cohort: cohort still inside tenure?
    alt tenure expired (7 days)
        Cohort->>Cohort: rescore, pick 10, pause the rest
    else still current
        Cohort-->>Cron: keep — conversations stay alive
    end

    Cron->>Sched: schedule_contributions()
    Sched->>Q: depth ≥ 82?
    alt queue full
        Q-->>Sched: idle — delivery is the bottleneck
    else room
        Sched->>Pipe: run on a cohort repo
        Pipe->>Pipe: investigate → patch → differential validation
        Pipe->>Q: proposal (after review chain allows)
    end

    loop every minute
        Out->>Q: next requested action
        Out->>Out: daily cap reached?
        Out->>Out: min gap elapsed for this class?
        alt both clear
            Out->>GH: send
            GH-->>Out: url
        else held
            Out-->>Q: leave requested, try next sweep
        end
    end
```

### The two clocks

Comments and pull requests are paced independently. A queued PR is never held
behind a comment's gap:

```mermaid
gantt
    title One day of sends (comment clock vs PR clock)
    dateFormat HH:mm
    axisFormat %H:%M
    section Comments (20 min floor)
    c1 :00:00, 5m
    c2 :00:20, 5m
    c3 :00:40, 5m
    c4 :01:00, 5m
    section Pull requests (120 min floor)
    p1 :00:05, 20m
    p2 :02:05, 20m
```

---

## 4. The numbers, and how they reconcile

Caps and gaps are configured independently, so they can disagree. The tighter
one is the real ceiling, and `pacing.daily_send_budget()` computes it:

| Setting | Value | Implied ceiling |
|---|---|---|
| `paced_daily_comment_cap` | 100 | 100/day |
| `paced_comment_min_gap_minutes` | 20 | 1440 ÷ 20 = **72/day** |
| `paced_daily_pr_cap` | 10 | **10/day** |
| `paced_pr_min_gap_minutes` | 120 | 1440 ÷ 120 = 12/day |

**Effective ceiling: 72 comments/day, 10 PRs/day.** The comment cap of 100 is
never reachable at a 20-minute gap; this is reported by the autonomy doctor so
the shortfall reads as design, not as a fault. To actually reach 100, the gap
would have to drop to 14 minutes — not recommended.

Against the original north star (70–100 comments/day), 72 sits at the bottom of
the band. That is the intended trade.

---

## 5. Cohort selection

Repositories are scored **only on whether a human is likely to respond**, from
health signals the scanner already collects — selection costs no extra GitHub
quota.

| Signal | Weight | Rationale |
|---|---|---|
| `maintainer_response_rate` | 0.35 | Every other property is worthless if nobody answers |
| `median_review_hours` | 0.25 | Full marks ≤ 24h, zero ≥ 14 days |
| `external_merge_rate` | 0.25 | Do outside contributors' PRs actually land? |
| `last_commit_at` | 0.15 | Full marks ≤ 7 days, zero ≥ 180 days |

Two deliberate refusals in the scoring:

- **An unscanned repository scores 0.35, not 0.0.** A zero would be a claim we
  have not earned. It sits mid-pack until the scanner has seen it.
- **No cohort is drawn while the credential is rejected.** A cohort is a claim
  about upstream; drawing one from scans that read nothing is the same error
  that wrongly retired 37 repositories on 2026-08-07.

Tenure is 7 days. Re-selecting mid-week would abandon exactly the conversations
the cohort exists to sustain.

---

## 6. Memory and compute budget

The queue is bounded to **one horizon of send capacity** —
`(72 + 10) × (24h / 24h) = 82 proposals` — rather than the fixed 200 of volume
mode. Above that the scheduler idles, because the bottleneck is delivery, not
analysis.

This is the single largest compute saving in the redesign. Volume mode ran
~2,700 pipeline runs a day to feed a sender that could deliver a fraction of
them; the surplus expired unsent after burning Codex time on each. Paced mode
produces roughly what it can send.

| | Volume mode | Paced mode |
|---|---|---|
| Active repositories | 84 | 10 |
| Queue ceiling | 200 | 82 |
| Pipeline runs/day | ~2,700 | ~120 |
| Codex invocations/day | ~2,700 | ~120 |
| Sends/day | up to 1000 | ≤ 82 |
| Wasted (expired) proposals | majority | near zero |

Compute drops roughly 95%, and the hourly cron replaces continuous scheduling
pressure.

---

## 7. What this design deliberately does not do

Recorded here because it was asked for and declined, and because a future
reader will otherwise assume it was an oversight:

- **No second account.** Running this pipeline on a different account's token
  while the first is restricted is ban evasion. It links by IP, device and
  behaviour, and forfeits the appeal.
- **No detection-evasion styling.** Comments are written to be clear, specific
  and short because that is good writing and maintainers deserve it — not
  tuned to defeat automation detection. Content that would only be acceptable
  if nobody knew what produced it should not be sent at all.
- **No AI-disclosure injection either way.** Repositories whose CONTRIBUTING
  requires AI disclosure remain skipped entirely
  (`repo_requires_ai_disclosure`), as in volume mode.

The honest version of "sound human" is: say something a human would find worth
reading. That is a content-quality requirement, and it is satisfied by the
existing evidence floor — no claims beyond recorded evidence, one problem per
PR, validation only claimed where a baseline actually ran.

---

## 8. Deployment

Paced mode ships **off** (`paced_mode: bool = False`), so merging it changes
nothing about current behaviour.

Enabling sequence, after GitHub reinstates the account:

1. Confirm reinstatement: `users/<account>` returns 200 and the core rate limit
   reads 5000.
2. Let the recovery ramp run first — `github:recovered_at` binds 20 comments /
   3 PRs per day for 14 days. Paced caps apply *on top of* the ramp; the
   tighter wins, so the first fortnight runs at ramp volume regardless.
3. Set `PACED_MODE=true` in `.env`, deploy with `scripts/deploy_dev.sh`,
   confirm the deployed SHA.
4. Verify the cohort drew 10 repositories and the other repositories show
   `pause_reason = not_in_cohort`.
5. Watch the first day: expect ≤ 72 comments and ≤ 10 PRs, with no two sends of
   the same class closer than their floor.

A separate AWS deployment is **not** required and is not recommended. A second
environment posting from a second identity is the ban-evasion pattern under a
different name; the same box running paced mode on the reinstated account is
both simpler and defensible.
