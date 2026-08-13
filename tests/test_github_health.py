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


def test_recovery_is_stamped_when_access_returns(db, monkeypatch):
    """The not-ok -> ok transition starts the ramp clock."""
    from app.services.github_health import RECOVERED_AT_KEY, in_recovery_ramp

    _seed(db, ok=False, age_minutes=120)  # stale, so the probe runs

    class _Client:
        def credential_health(self):
            return {"ok": True, "reason": None, "limit": 5000, "remaining": 4999}

    monkeypatch.setattr(
        "app.services.github_client.GitHubClient.for_user", classmethod(lambda cls, u: _Client())
    )
    assert credential_ok(db) is True
    row = db.query(SettingKV).filter(SettingKV.key == RECOVERED_AT_KEY).first()
    assert row is not None and row.value.get("at")
    assert in_recovery_ramp(db) is True


def test_ramp_caps_bind_the_outbox_after_recovery(db):
    """Resuming at the volume that caused the restriction would re-trip it."""
    from app.config import settings
    from app.services.action_executor import _effective_caps
    from app.services.github_health import RECOVERED_AT_KEY

    # No recovery stamp: normal caps apply.
    assert _effective_caps(db) == (settings.daily_comment_cap, settings.daily_pr_cap)

    db.add(SettingKV(key=RECOVERED_AT_KEY, value={"at": datetime.now(UTC).isoformat()}))
    db.flush()
    comment_cap, pr_cap = _effective_caps(db)
    assert comment_cap == settings.recovery_daily_comment_cap
    assert pr_cap == settings.recovery_daily_pr_cap


def test_ramp_expires_after_the_window(db):
    from app.config import settings
    from app.services.github_health import RECOVERED_AT_KEY, in_recovery_ramp

    old = datetime.now(UTC) - timedelta(days=settings.recovery_ramp_days + 1)
    db.add(SettingKV(key=RECOVERED_AT_KEY, value={"at": old.isoformat()}))
    db.flush()
    assert in_recovery_ramp(db) is False


def test_ramp_can_be_disabled_by_config(db, monkeypatch):
    from app.config import settings
    from app.services.github_health import RECOVERED_AT_KEY, in_recovery_ramp

    db.add(SettingKV(key=RECOVERED_AT_KEY, value={"at": datetime.now(UTC).isoformat()}))
    db.flush()
    monkeypatch.setattr(settings, "recovery_ramp_days", 0)
    assert in_recovery_ramp(db) is False


def test_the_outbox_holds_everything_while_the_account_is_restricted(db, monkeypatch):
    """A shadow-banned post is thrown-away work that worsens the appeal record."""
    from app.services import action_executor
    from app.services.action_executor import execute_requested_actions

    _seed(db, ok=False)

    def _boom(*a, **k):
        raise AssertionError("gateway must not be called while the credential is rejected")

    monkeypatch.setattr(action_executor, "execute_public_action", _boom)
    result = execute_requested_actions(db, limit=5)
    assert result["executed"] == []
    assert result.get("credential_rejected") is True


def test_the_supply_watchdog_stops_when_github_rejects_us(db):
    """Blind rescans only queue runs that abandon at preflight.

    Worse, the watchdog queues them in one burst: on 2026-08-12 ~150 doomed
    runs an hour opened write transactions at the same instant and lost the
    lock race against real work.
    """
    from app.services.pipeline_maintenance import _ensure_supply

    _seed(db, ok=False)
    db.commit()
    result = _ensure_supply({"scheduled": 0})
    assert result["triggered"] is False
    assert result["reason"] == "github_credential_rejected"


def test_the_supply_watchdog_still_runs_when_github_is_healthy(db):
    """The gate must close only on a definite rejection, never by default."""
    from app.services.pipeline_maintenance import _ensure_supply

    _seed(db, ok=True)
    db.commit()
    result = _ensure_supply({"scheduled": 0})
    assert result.get("reason") != "github_credential_rejected"


def test_the_onboarding_stage_does_not_spawn_doomed_engagement_runs(db):
    """The hourly cron is gated, but the rescan stage calls this directly.

    On 2026-08-12 the rescans that succeeded kept queuing 130 engagement runs
    an hour, every one abandoning at preflight on a rejected credential.
    """
    from app.services.engagement_poller import kickoff_for_repo

    user = db.query(User).first()
    repo = Repository(
        user_id=user.id,
        upstream_url="https://github.com/u/doomed",
        upstream_owner="u",
        upstream_name="doomed",
        fork_url="https://github.com/o/doomed",
        fork_owner="o",
        fork_name="doomed",
    )
    db.add(repo)
    db.flush()

    _seed(db, ok=False)
    diagnostics: dict = {}
    repo_id = repo.id
    db.commit()
    queued = kickoff_for_repo(repo_id, diagnostics=diagnostics)
    assert queued == 0
    assert diagnostics["outcome"] == "github_credential_rejected"


def test_follow_through_does_not_promote_runs_that_can_only_abandon(db):
    """The task is fulfilled by observed GitHub truth, so a blind promotion
    loops forever: run abandons at preflight, task stays pending, promoted
    again next sweep. ~130 doomed runs an hour on 2026-08-12."""
    from app.services.follow_through_promoter import promote_pending_follow_through

    _seed(db, ok=False)
    result = promote_pending_follow_through(db)
    assert result["promoted"] == []
    assert result["blocked"] == "github_credential_rejected"


def test_the_outcome_observer_stops_when_github_rejects_us(db):
    """Observation is pure GitHub reads; blind it walks every tracked issue
    and PR only to log a failure for each — dozens a minute, saturating the
    worker until real runs died at their 30s stage budget."""
    from app.services.outcome_observer import sync_outcome_observer_sync

    _seed(db, ok=False)
    db.commit()
    totals = sync_outcome_observer_sync()
    assert totals["repos"] == 0
    assert totals["failed"] == 0
