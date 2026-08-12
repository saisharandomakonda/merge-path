"""Keeping the observation log from becoming the outage.

``observed_events`` is append-only by design: each poll writes a new row and
marks the previous one for that subject ``is_current = False``. That is correct
for issue comments, reviews and merges — a few thousand rows that traction math
reads and that are worth keeping.

CI is different in kind. Every poll of every open pull request writes another
``ci_run`` row and supersedes the last, so the table grows with polling
frequency rather than with anything that happened. On 2026-08-12 that reached
323,345 ``ci_run`` rows out of 327,844 total — 98.6% of the table, in a 1.2 GB
database — of which only a handful were current. The cost was not disk: writes
began contending, and engagement runs started dying on
``database is locked`` after waiting out the full 30-second ``busy_timeout``.
Successful runs fell from ~50/hour to zero.

Age-based retention would not have helped: only 4,734 rows were older than
thirty days. The bloat is *superseded rows inside the window*, so that is what
this prunes — and only for ``ci_run``, whose superseded rows no reader ever
queries (every consumer filters ``is_current.is_(True)``). Nothing that carries
outcome meaning is touched.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import ObservedEvent
from app.utils.logging import get_logger

_log = get_logger(__name__)

# Only event types whose superseded rows are pure polling exhaust. Everything
# else in observed_events is an outcome and is kept regardless of age.
_PRUNABLE_EVENT_TYPES = ("ci_run",)


def _held_by_a_promise() -> Any:
    """Filter excluding events a follow-through task still hangs off.

    ``OutcomeLabel`` and ``FollowThroughTask`` both hold the event under
    ``ondelete="RESTRICT"``, but they mean different things here.

    A label is not evidence that an event matters: the observer classifies
    *every* event it records, so ``outcome_labels`` is a second copy of the
    same exhaust — 327,844 rows against 327,844 events on 2026-08-12, of which
    323,345 described superseded CI polls. Its only reader joins on
    ``is_current``, exactly as the event's readers do, so a label on a
    superseded row is as unread as the row. The pair is pruned together.

    A follow-through task is the opposite: it is a promise the system made off
    the back of that observation, and it must outlive any retention policy.
    """
    from sqlalchemy import exists, select

    from app.db.models import FollowThroughTask

    return ~exists(
        select(1).where(FollowThroughTask.source_event_id == ObservedEvent.id)
    )


# One sweep's worth of rows, and the size of each DELETE inside it. Both are
# small on purpose. A 20,000-row delete was tried first and lost the lock race
# against the live workers — the cleanup reproduced the contention it exists to
# remove. Small statements interleave with ordinary traffic instead.
_SWEEP_LIMIT = 2_000
_DELETE_CHUNK = 250


def prune_superseded_events(
    db: Session, *, now: datetime | None = None, limit: int = _SWEEP_LIMIT
) -> dict[str, Any]:
    """Delete superseded CI observations older than the retention window.

    Bounded per sweep, and chunked within it: the whole point is to give the
    write lock back between statements so live work is never blocked.
    """
    now = now or datetime.now(UTC)
    cutoff = now - timedelta(days=settings.ci_event_retention_days)

    doomed = (
        db.query(ObservedEvent.id)
        .filter(
            ObservedEvent.event_type.in_(_PRUNABLE_EVENT_TYPES),
            ObservedEvent.is_current.is_(False),
            ObservedEvent.last_seen_at < cutoff,
            _held_by_a_promise(),
        )
        .order_by(ObservedEvent.id.asc())
        .limit(limit)
        .all()
    )
    ids = [row[0] for row in doomed]
    if not ids:
        return {"deleted": 0, "remaining": 0}

    from app.db.models import OutcomeLabel

    deleted = 0
    labels_deleted = 0
    for start in range(0, len(ids), _DELETE_CHUNK):
        chunk = ids[start : start + _DELETE_CHUNK]
        # Child first: the label holds the event under RESTRICT, so the pair
        # has to go in that order or the delete is refused.
        labels_deleted += (
            db.query(OutcomeLabel)
            .filter(OutcomeLabel.observed_event_id.in_(chunk))
            .delete(synchronize_session=False)
        )
        deleted += (
            db.query(ObservedEvent)
            .filter(ObservedEvent.id.in_(chunk))
            .delete(synchronize_session=False)
        )
        # Commit per chunk so the write lock is released between statements
        # rather than held for the whole sweep.
        db.commit()
    # The bulk delete skips the identity map for speed, which leaves the caller
    # holding objects that no longer exist. Expiring makes the session tell the
    # truth on next access instead of serving a deleted row from cache.
    db.expire_all()

    remaining = (
        db.query(ObservedEvent)
        .filter(
            ObservedEvent.event_type.in_(_PRUNABLE_EVENT_TYPES),
            ObservedEvent.is_current.is_(False),
            ObservedEvent.last_seen_at < cutoff,
            _held_by_a_promise(),
        )
        .count()
    )
    _log.info(
        "pruned %d superseded ci observations (%d labels), %d still queued",
        deleted,
        labels_deleted,
        remaining,
    )
    return {"deleted": deleted, "labels_deleted": labels_deleted, "remaining": remaining}


def prune_superseded_events_sync() -> dict[str, Any]:
    """Cron entrypoint: own session, own commit."""
    from app.db.session import session_scope

    db = session_scope()
    try:
        result = prune_superseded_events(db)
        db.commit()
        return result
    except Exception as exc:
        db.rollback()
        _log.warning("event prune failed: %s", type(exc).__name__)
        return {"deleted": 0, "error": type(exc).__name__}
    finally:
        db.close()


async def prune_events_job(ctx: dict[str, Any]) -> dict[str, Any]:
    """ARQ entry point. Offloaded: a sync body would block arq's event loop."""
    from app.pipeline.queue import offload

    return await offload(prune_superseded_events_sync)
