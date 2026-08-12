"""A cohort is chosen for maintainer engagement and held for a week.

Volume mode kept 84 repositories open and rotated them faster than any
conversation could finish. Paced mode picks ten where maintainers actually
answer, and leaves them alone long enough to be answered.
"""

from __future__ import annotations

import itertools
from datetime import UTC, datetime, timedelta

import pytest

from app.config import settings
from app.db.models import Repository, RepositoryHealthSignal, SettingKV, User
from app.services.github_health import HEALTH_KEY
from app.services.repo_curation import (
    NOT_IN_COHORT_REASON,
    cohort_is_current,
    cohort_repo_ids,
    score_repo,
    select_cohort,
)

_SEQ = itertools.count()


@pytest.fixture
def paced(monkeypatch):
    monkeypatch.setattr(settings, "paced_mode", True)
    monkeypatch.setattr(settings, "paced_cohort_size", 3)
    monkeypatch.setattr(settings, "paced_cohort_tenure_days", 7)
    return settings


def _repo(db, user: User) -> Repository:
    n = next(_SEQ)
    repo = Repository(
        user_id=user.id,
        upstream_url=f"https://github.com/u/r{n}",
        upstream_owner="u",
        upstream_name=f"r{n}",
        fork_url=f"https://github.com/o/r{n}",
        fork_owner="o",
        fork_name=f"r{n}",
    )
    db.add(repo)
    db.flush()
    return repo


def _signal(db, repo: Repository, *, response=0.5, review_hours=48.0, merge=0.3, commit_days=3):
    db.add(
        RepositoryHealthSignal(
            repo_id=repo.id,
            maintainer_response_rate=response,
            median_review_hours=review_hours,
            external_merge_rate=merge,
            last_commit_at=datetime.now(UTC) - timedelta(days=commit_days),
        )
    )
    db.flush()


def test_a_responsive_repo_outscores_a_silent_one(db, paced):
    user = db.query(User).first()
    lively, silent = _repo(db, user), _repo(db, user)
    _signal(db, lively, response=0.9, review_hours=12.0, merge=0.7, commit_days=1)
    _signal(db, silent, response=0.02, review_hours=700.0, merge=0.0, commit_days=400)
    assert score_repo(db, lively) > score_repo(db, silent)


def test_an_unscanned_repo_is_not_condemned(db, paced):
    """No signal means unknown, not bad — a zero would be an unearned claim."""
    user = db.query(User).first()
    assert 0.0 < score_repo(db, _repo(db, user)) < 1.0


def test_cohort_is_capped_at_the_configured_size(db, paced):
    user = db.query(User).first()
    for _ in range(8):
        _signal(db, _repo(db, user))
    result = select_cohort(db, user)
    assert len(result["selected"]) == settings.paced_cohort_size


def test_repos_outside_the_cohort_are_paused(db, paced):
    user = db.query(User).first()
    repos = [_repo(db, user) for _ in range(6)]
    for repo in repos:
        _signal(db, repo)
    chosen = set(select_cohort(db, user)["selected"])
    for repo in repos:
        db.refresh(repo)
        if repo.id in chosen:
            assert repo.paused is False
        else:
            assert repo.paused is True
            assert repo.pause_reason == NOT_IN_COHORT_REASON


def test_the_cohort_is_held_for_its_tenure(db, paced):
    """Re-selecting mid-week would abandon the conversations it exists to keep."""
    user = db.query(User).first()
    for _ in range(6):
        _signal(db, _repo(db, user))
    first = select_cohort(db, user)["selected"]
    again = select_cohort(db, user)
    assert again["kept"] is True
    assert again["selected"] == first


def test_an_expired_cohort_is_redrawn(db, paced):
    user = db.query(User).first()
    for _ in range(6):
        _signal(db, _repo(db, user))
    select_cohort(db, user)
    stale = datetime.now(UTC) - timedelta(days=settings.paced_cohort_tenure_days + 1)
    assert cohort_is_current(db) is True
    assert cohort_is_current(db, now=stale + timedelta(days=100)) is False


def test_no_cohort_is_drawn_from_scans_that_read_nothing(db, paced):
    """The same rule that keeps retirement honest: no claims without reads."""
    user = db.query(User).first()
    for _ in range(6):
        _signal(db, _repo(db, user))
    db.add(
        SettingKV(
            key=HEALTH_KEY,
            value={"ok": False, "reason": "account_restricted", "checked_at": datetime.now(UTC).isoformat()},
        )
    )
    db.flush()
    result = select_cohort(db, user)
    assert result["skipped"] == "github_credential_rejected"
    assert cohort_repo_ids(db) == []


def test_paced_mode_off_selects_nothing(db, monkeypatch):
    monkeypatch.setattr(settings, "paced_mode", False)
    user = db.query(User).first()
    assert select_cohort(db, user)["skipped"] == "paced_mode_off"
