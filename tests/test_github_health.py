"""A credential GitHub will not accept must stop work, not corrode state.

Run blind on 2026-08-07 the system recorded 3,129 failed runs against 70
successes and retired 37 repositories as `exhausted_no_eligible_issues` — a
verdict about upstream reached from scans that read nothing.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.db.models import Repository, SettingKV, User
from app.services.github_health import HEALTH_KEY, credential_ok


def _seed(db, *, ok: bool, age_minutes: int = 0) -> None:
    db.add(
        SettingKV(
            key=HEALTH_KEY,
            value={
                "ok": ok,
                "reason": None if ok else "pat_invalid",
                "checked_at": (
                    datetime.now(UTC) - timedelta(minutes=age_minutes)
                ).isoformat(),
            },
        )
    )
    db.flush()


def test_a_fresh_healthy_cache_is_trusted(db):
    _seed(db, ok=True)
    assert credential_ok(db) is True


def test_a_fresh_rejected_cache_stops_work(db):
    _seed(db, ok=False)
    assert credential_ok(db) is False


def test_a_stale_cache_is_ignored(db, monkeypatch):
    """A dead token that was later replaced must not stay 'dead' forever."""
    _seed(db, ok=False, age_minutes=120)

    class _Client:
        def credential_health(self):
            return {"ok": True, "reason": None, "limit": 5000, "remaining": 4999}

    monkeypatch.setattr(
        "app.services.github_client.GitHubClient.for_user", classmethod(lambda cls, u: _Client())
    )
    assert credential_ok(db) is True


def test_a_broken_probe_fails_open(db, monkeypatch):
    """Our own bug must not become a second outage on top of the first."""

    def _boom(cls, user):
        raise RuntimeError("probe exploded")

    monkeypatch.setattr(
        "app.services.github_client.GitHubClient.for_user", classmethod(_boom)
    )
    assert credential_ok(db) is True


def test_scheduler_stops_when_github_rejects_us(db):
    from app.services.contribution_scheduler import schedule_contributions

    _seed(db, ok=False)
    result = schedule_contributions(db)
    assert result["scheduled"] == 0
    assert result.get("skipped_no_github") is True


def test_pool_is_not_retired_on_scans_that_read_nothing(db):
    from app.services.working_pool import retire_exhausted_repos

    user = db.query(User).first()
    repo = Repository(
        user_id=user.id,
        upstream_url="https://github.com/u/blind",
        upstream_owner="u",
        upstream_name="blind",
        fork_url="https://github.com/o/blind",
        fork_owner="o",
        fork_name="blind",
    )
    db.add(repo)
    db.flush()

    _seed(db, ok=False)
    assert retire_exhausted_repos(db) == []
    db.refresh(repo)
    assert repo.paused is False, "a repo must never be retired from an unreadable scan"


def test_engagement_also_stops_when_github_rejects_us(db):
    """Engagement reads issues before deciding anything; blind it only churns."""
    from app.services.engagement_poller import kickoff_engagement_for_all_repos_sync

    _seed(db, ok=False)
    db.commit()
    result = kickoff_engagement_for_all_repos_sync()
    assert result["queued"] == 0
    assert result["blocked_reasons"] == {"github_credential_rejected": 1}
