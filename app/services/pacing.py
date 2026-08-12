"""How far apart two sends must be.

Daily caps bound the total; they say nothing about shape. A hundred comments
is a hundred comments whether they leave over sixteen hours or in ninety
seconds, and only one of those shapes survives contact with GitHub — secondary
rate limits trip on burst, and the 2026-08-07 restriction followed a week whose
*peak* hours mattered more than its totals.

So paced mode adds the second dimension: a floor on the interval between
consecutive sends of the same class. Comments wait
``paced_comment_min_gap_minutes`` apart, pull requests
``paced_pr_min_gap_minutes``. The two classes are independent — a queued PR is
never held behind a comment's gap, and vice versa.

The floor is deliberately measured from the last *successful* send. A failed
attempt cost the maintainer nothing and reset nothing, so it must not push the
next real send further out.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import PublicAction
from app.utils.logging import get_logger

_log = get_logger(__name__)

# Kept in step with action_executor._COMMENT_TYPES; anything that is not a pull
# request is paced on the comment clock.
PR_ACTION_TYPE = "open_pr"


def gap_minutes_for(action_type: str) -> int:
    """The minimum interval, in minutes, between two sends of this class."""
    if not settings.paced_mode:
        return 0
    if action_type == PR_ACTION_TYPE:
        return settings.paced_pr_min_gap_minutes
    return settings.paced_comment_min_gap_minutes


def last_send_at(db: Session, action_type: str) -> datetime | None:
    """When we last successfully sent something of this class."""
    q = db.query(PublicAction).filter(PublicAction.status == "succeeded")
    if action_type == PR_ACTION_TYPE:
        q = q.filter(PublicAction.action_type == PR_ACTION_TYPE)
    else:
        q = q.filter(PublicAction.action_type != PR_ACTION_TYPE)
    row = q.order_by(PublicAction.executed_at.desc()).first()
    if row is None or row.executed_at is None:
        return None
    stamp = row.executed_at
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=UTC)


def minutes_until_clear(db: Session, action_type: str, *, now: datetime | None = None) -> int:
    """Minutes left on this class's spacing floor. 0 means send now.

    Returns 0 whenever paced mode is off, so the classic path is untouched.
    """
    gap = gap_minutes_for(action_type)
    if gap <= 0:
        return 0
    previous = last_send_at(db, action_type)
    if previous is None:
        return 0
    now = now or datetime.now(UTC)
    elapsed = now - previous
    if elapsed >= timedelta(minutes=gap):
        return 0
    remaining = timedelta(minutes=gap) - elapsed
    return max(1, int(remaining.total_seconds() // 60) + 1)


def spacing_hold(db: Session, action: PublicAction, *, now: datetime | None = None) -> str | None:
    """``None`` when this action may go out, else a reason naming the wait.

    A hold is not a failure. The action stays ``requested`` and the outbox
    picks it up on a later sweep, exactly as it does for a daily cap.
    """
    waiting = minutes_until_clear(db, action.action_type, now=now)
    if waiting <= 0:
        return None
    kind = "pr" if action.action_type == PR_ACTION_TYPE else "comment"
    return f"{kind}_min_gap:{waiting}m"


def daily_send_budget() -> tuple[int, int]:
    """(comments, pull requests) the spacing floors physically allow per day.

    Caps and gaps are configured independently, so they can disagree: a 20-minute
    comment gap permits at most 72 comments a day, which is below the 100 cap.
    Whichever is tighter is the real ceiling, and the doctor reports it so the
    shortfall reads as design rather than as a fault.
    """
    if not settings.paced_mode:
        return settings.daily_comment_cap, settings.daily_pr_cap
    minutes = 24 * 60
    comment_gap = max(1, settings.paced_comment_min_gap_minutes)
    pr_gap = max(1, settings.paced_pr_min_gap_minutes)
    return (
        min(settings.paced_daily_comment_cap, minutes // comment_gap),
        min(settings.paced_daily_pr_cap, minutes // pr_gap),
    )


def queue_depth_target() -> int:
    """How many approved-but-unsent actions are worth holding.

    Anything beyond one horizon's send capacity is memory spent on work that
    will expire before its turn comes.
    """
    if not settings.paced_mode:
        return settings.max_unsent_backlog
    comments, prs = daily_send_budget()
    horizon = max(1, settings.paced_queue_horizon_hours) / 24
    return max(1, int((comments + prs) * horizon))
