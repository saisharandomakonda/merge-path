"""Polling exhaust must not become write contention.

On 2026-08-12 ``observed_events`` held 323,345 ``ci_run`` rows out of 327,844
in a 1.2 GB database. Engagement runs began failing on ``database is locked``
after waiting out the full 30-second busy_timeout, and successful runs fell
from ~50/hour to zero.
"""

from __future__ import annotations

import itertools
from datetime import UTC, datetime, timedelta

from app.config import settings
from app.db.models import ObservedEvent
from app.services.db_retention import prune_superseded_events

_SEQ = itertools.count()


def _event(db, *, event_type="ci_run", is_current=False, days_old=30) -> ObservedEvent:
    n = next(_SEQ)
    stamp = datetime.now(UTC) - timedelta(days=days_old)
    row = ObservedEvent(
        source="github",
        event_type=event_type,
        external_id=f"ext-{n}",
        subject_external_id=f"subject-{n % 3}",
        raw_payload_redacted={},
        payload_hash=f"{n:064d}",
        occurred_at=stamp,
        first_seen_at=stamp,
        last_seen_at=stamp,
        is_current=is_current,
    )
    db.add(row)
    db.flush()
    return row


def test_superseded_ci_rows_are_pruned(db):
    for _ in range(5):
        _event(db)
    assert prune_superseded_events(db)["deleted"] == 5


def test_current_rows_are_never_pruned(db):
    """The current row is the live CI state; it is what every reader queries."""
    live = _event(db, is_current=True)
    prune_superseded_events(db)
    assert db.get(ObservedEvent, live.id) is not None


def test_outcome_events_are_never_pruned(db):
    """Comments, reviews and merges carry traction meaning at any age."""
    kept = [
        _event(db, event_type="issue_comment", days_old=400),
        _event(db, event_type="pr_review", days_old=400),
        _event(db, event_type="pull_state", days_old=400),
    ]
    assert prune_superseded_events(db)["deleted"] == 0
    for row in kept:
        assert db.get(ObservedEvent, row.id) is not None


def test_rows_inside_the_window_are_kept(db):
    fresh = _event(db, days_old=0)
    assert prune_superseded_events(db)["deleted"] == 0
    assert db.get(ObservedEvent, fresh.id) is not None


def test_a_sweep_is_bounded_and_reports_what_is_left(db):
    """A single 300k-row delete would hold the lock as long as the contention."""
    for _ in range(6):
        _event(db)
    result = prune_superseded_events(db, limit=4)
    assert result["deleted"] == 4
    assert result["remaining"] == 2


def test_retention_window_is_configurable(db, monkeypatch):
    _event(db, days_old=3)
    monkeypatch.setattr(settings, "ci_event_retention_days", 30)
    assert prune_superseded_events(db)["deleted"] == 0
    monkeypatch.setattr(settings, "ci_event_retention_days", 2)
    assert prune_superseded_events(db)["deleted"] == 1


def test_a_label_is_pruned_with_its_event(db):
    """The observer labels every event, so labels are the same exhaust."""
    from app.db.models import OutcomeLabel

    event = _event(db)
    db.add(
        OutcomeLabel(
            observed_event_id=event.id,
            taxonomy_version="v1",
            classifier_version="v1",
            label="ci_failed",
        )
    )
    db.flush()
    result = prune_superseded_events(db)
    assert result["deleted"] == 1
    assert result["labels_deleted"] == 1
    assert db.query(OutcomeLabel).count() == 0


def test_an_event_a_promise_hangs_off_is_kept(db):
    """A follow-through is a commitment we made; it outlives any retention."""
    from app.db.models import FollowThroughTask, Repository, User

    user = db.query(User).first()
    repo = Repository(
        user_id=user.id,
        upstream_url="https://github.com/u/promise",
        upstream_owner="u",
        upstream_name="promise",
        fork_url="https://github.com/o/promise",
        fork_owner="o",
        fork_name="promise",
    )
    db.add(repo)
    db.flush()
    held, prunable = _event(db), _event(db)
    db.add(
        FollowThroughTask(
            source_event_id=held.id,
            repo_id=repo.id,
            action_type="reply_to_review",
            status="pending",
            due_at=datetime.now(UTC) + timedelta(days=1),
        )
    )
    db.flush()
    held_id, prunable_id = held.id, prunable.id
    assert prune_superseded_events(db)["deleted"] == 1
    live = {
        row[0]
        for row in db.query(ObservedEvent.id).filter(
            ObservedEvent.id.in_([held_id, prunable_id])
        )
    }
    assert live == {held_id}
