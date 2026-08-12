"""Daily caps bound the total; spacing bounds the burst.

The 2026-08-07 restriction followed a week whose peak hours mattered more than
its totals, so paced mode holds a floor on the interval between sends.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.config import settings
from app.db.models import PublicAction
from app.services.pacing import (
    daily_send_budget,
    minutes_until_clear,
    queue_depth_target,
    spacing_hold,
)


@pytest.fixture
def paced(monkeypatch):
    monkeypatch.setattr(settings, "paced_mode", True)
    monkeypatch.setattr(settings, "paced_comment_min_gap_minutes", 20)
    monkeypatch.setattr(settings, "paced_pr_min_gap_minutes", 120)
    monkeypatch.setattr(settings, "paced_daily_comment_cap", 100)
    monkeypatch.setattr(settings, "paced_daily_pr_cap", 10)
    return settings


def _proposal_id(db) -> int:
    """A real proposal row: public_actions.proposal_id is NOT NULL."""
    from tests.test_action_ledger import _ledger_context

    _repo, _issue, _pb, _policy, _evidence, proposal = _ledger_context(db)
    return proposal.id


def _sent(db, action_type: str, *, minutes_ago: int) -> PublicAction:
    row = PublicAction(
        proposal_id=_proposal_id(db),
        action_type=action_type,
        status="succeeded",
        executed_at=datetime.now(UTC) - timedelta(minutes=minutes_ago),
    )
    db.add(row)
    db.flush()
    return row


def test_no_spacing_when_paced_mode_is_off(db):
    _sent(db, "comment", minutes_ago=1)
    assert minutes_until_clear(db, "comment") == 0


def test_first_send_of_the_day_is_never_held(db, paced):
    assert minutes_until_clear(db, "comment") == 0


def test_a_recent_comment_holds_the_next_one(db, paced):
    _sent(db, "comment", minutes_ago=5)
    assert minutes_until_clear(db, "comment") > 0


def test_the_gap_clears_once_it_has_elapsed(db, paced):
    _sent(db, "comment", minutes_ago=25)
    assert minutes_until_clear(db, "comment") == 0


def test_comments_and_pull_requests_run_on_independent_clocks(db, paced):
    """A queued PR must not wait behind a comment's gap."""
    _sent(db, "comment", minutes_ago=1)
    assert minutes_until_clear(db, "open_pr") == 0
    assert minutes_until_clear(db, "comment") > 0


def test_pull_requests_hold_the_longer_gap(db, paced):
    _sent(db, "open_pr", minutes_ago=30)
    assert minutes_until_clear(db, "open_pr") > 0
    _sent(db, "open_pr", minutes_ago=121)
    # The most recent send still governs; 30 minutes ago is inside the 2h floor.
    assert minutes_until_clear(db, "open_pr") > 0


def test_a_failed_attempt_does_not_reset_the_clock(db, paced):
    """A failure cost the maintainer nothing, so it must not delay real work."""
    db.add(
        PublicAction(
            proposal_id=None,
            action_type="comment",
            status="failed",
            executed_at=datetime.now(UTC),
        )
    )
    db.flush()
    assert minutes_until_clear(db, "comment") == 0


def test_spacing_hold_names_the_wait(db, paced):
    _sent(db, "comment", minutes_ago=2)
    action = PublicAction(proposal_id=None, action_type="comment", status="requested")
    db.add(action)
    db.flush()
    hold = spacing_hold(db, action)
    assert hold is not None and hold.startswith("comment_min_gap:")


def test_the_tighter_of_cap_and_gap_wins(db, paced):
    """A 20-minute gap allows 72 comments a day, under the cap of 100."""
    comments, prs = daily_send_budget()
    assert comments == 72
    assert prs == 10


def test_queue_is_bounded_to_one_horizon_of_sends(db, paced, monkeypatch):
    monkeypatch.setattr(settings, "paced_queue_horizon_hours", 24)
    assert queue_depth_target() == 82  # 72 comments + 10 PRs
