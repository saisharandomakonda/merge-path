# Feedback-loop audit + plan (2026-08-01)

Question: does the system detect replies, mentions, PR reviews, and maintainer
review on our own PRs?

## What already exists

| Layer | File | Status |
|-------|------|--------|
| ① Event ingress — polls GitHub notifications every 5 min, stores cursor | `event_ingress.py` | works |
| ③ Reply classifier — maintainer stance, negative/stop signals ("stop spamming") | `reply_signals.py`, `engagement_poller.poll_one_issue` | works |
| ⑧ Outcome corpus — observes issue comments, PR comments, PR reviews, review requests, PR state, CI | `outcome_observer.py` | works |
| ⑦ Follow-through — turns maintainer invitations/review requests into runs | `follow_through_promoter.py` | works |

So the machinery is built. But three wires are cut, and the net effect is that
**a maintainer reviewing our PR right now would be invisible to the system.**

## The three gaps

**G1 — our PRs are not in the observed set.** The gateway opens the PR on GitHub
but never writes the number/URL back to the `pull_requests` row, and the observer
skips any PR with `upstream_pr_number is None`. Every review, review comment, and
merge on PR #3006/#3054 is therefore unseen. This one gap also explains the
dashboard reporting "PRs opened: 0".

**G2 — PR-thread notifications are dropped.** Ingress resolves a notification
subject only against `issues.github_number`. A reply on our *pull request*
matches nothing and is counted as "untracked", so the 5-minute fast path never
fires for PR conversations — the only coverage is the hourly sweep, which G1
disables anyway.

**G3 — no moderation signal.** Nothing checks whether a comment we posted still
exists. If a maintainer deletes it or GitHub hides it as spam, the system never
learns, and the outcome corpus keeps treating it as a live contribution.

## Plan (north-star aligned, no new organs)

1. **G1 — gateway write-back.** On a successful `open_pr`, the Public Action
   Gateway stamps the `pull_requests` row (number, URL, `opened_at`, state)
   inside the same transaction as the receipt. Keeps the single-writer rule:
   the gateway remains the only component that records external truth.
2. **G2 — one observation path, two triggers.** Extract the PR half of
   `observe_repository_outcomes` into `observe_pull_request(...)`. The hourly
   sweep calls it; event ingress calls the *same* function when a notification
   resolves to one of our PRs. No second code path (spec 08).
3. **G3 — comment health check.** The observer re-reads each comment we posted
   in the last 7 days; a 404 becomes an immutable `our_comment_removed`
   observation labelled for the operator. Bounded per sweep to protect the REST
   quota.
4. **Surface it.** New read-only endpoints `/pulse/summary` and
   `/pulse/comments` expose posted work *and* what came back — replies,
   mentions, reviews, removals — over 1h / 5h / 24h / 7d windows, feeding the
   new installable Pulse dashboard.

## Definition of done
Tests for each gap; deployed; a maintainer reply on a tracked PR produces an
observation within one ingress cycle (5 min), and the Pulse summary counts it.
