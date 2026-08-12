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


def test_a_labelled_event_is_kept(db):
    """RESTRICT is the schema saying this observation became an outcome."""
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
    assert prune_superseded_events(db)["deleted"] == 0
    assert db.get(ObservedEvent, event.id) is not None


def test_one_referenced_row_does_not_fail_the_whole_sweep(db):
    """Filtering beats catching: a 20k sweep must not die on one live row."""
    from app.db.models import OutcomeLabel

    kept = _event(db)
    db.add(
        OutcomeLabel(
            observed_event_id=kept.id,
            taxonomy_version="v1",
            classifier_version="v1",
            label="ci_failed",
        )
    )
    prunable = [_event(db) for _ in range(3)]
    db.flush()
    doomed_ids = [row.id for row in prunable]
    kept_id = kept.id
    assert prune_superseded_events(db)["deleted"] == 3
    live = {
        row[0]
        for row in db.query(ObservedEvent.id).filter(
            ObservedEvent.id.in_([kept_id, *doomed_ids])
        )
    }
    assert live == {kept_id}
