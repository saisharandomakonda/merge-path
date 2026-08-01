# Working pool rotation (2026-08-01)

The architecture's working pool: a bounded set of repositories the system is
actively contributing to, refilled from a discovery pool as slots free up.

## What was built vs what was missing

| Piece | Status |
|-------|--------|
| Discovery finds repos → `discovered_repositories` (status `pool`) | built (fixed 2026-07-30) |
| Promotion forks a candidate → `repositories`, queues onboarding | built (fixed 2026-07-30) |
| Working pool has a size cap (`active_cap`) | built |
| **Retire a repo once its issues are used up** | **missing** |
| **Refill the freed slot immediately** | **missing** |
| **Bring a rested repo back when it has new issues** | **missing** |

The pool could only ever grow. A repo whose eligible issues were all consumed
stayed "active" forever, holding a slot and producing nothing — which is
exactly how all 30 repos went dry at once and the system idled.

## Design: rotation, not just filling

One organ, `working_pool.rotate_working_pool()`, runs inside the existing
5-minute maintenance sweep and does four things in order:

1. **Retire the exhausted.** A repo is exhausted when *all* hold:
   - its index is fresh (a rescan finished within `pool_index_freshness_minutes`),
     so we never retire a repo merely because we have not looked lately;
   - the scheduler finds no candidate — no fresh eligible issue and no
     reproduced issue left to retry;
   - nothing is in flight for it, and we have no open PR of ours there
     (we do not walk away from work a maintainer may still reply to).
   → `paused = true`, `pause_reason = exhausted_no_eligible_issues`,
     `cooldown_until = now + pool_exhausted_cooldown_hours`.
   Paused repos are still observed, so replies and reviews keep flowing.

2. **Revive the rested.** A repo paused as exhausted whose cooldown has
   expired is un-paused and immediately queued for a rescan — upstream files
   new issues continuously, so exhaustion is temporary by nature.

3. **Refill freed slots.** Promote from the discovery pool up to `active_cap`
   (forking through the gateway, as already implemented).

4. **Restock the shelf.** If the discovery pool is empty, run discovery right
   away instead of waiting for the next 4×/day cron.

## Why this is the real fix for idleness
The never-idle watchdog (built earlier today) forces a rescan when the system
starves. Rotation removes the cause: dead repos leave, fresh repos arrive, and
the pool stays made of repositories that actually have work.

## Definition of done
Unit tests for retire / revive / refill / restock; deployed; the pool shows
repos moving between active and resting on its own, with no human input.
