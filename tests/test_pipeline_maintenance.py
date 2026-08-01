"""Pipeline recovery and working-pool maintenance tests."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from app.db.models import Issue, PipelineRun, Repository, User
from app.db.session import session_scope
from app.services import pipeline_maintenance as maintenance


def _repo(*, health: str | None = None) -> int:
    db = session_scope()
    try:
        user = db.query(User).first()
        suffix = db.query(Repository).count() + 1
        repo = Repository(
            user_id=user.id,
            upstream_url=f"https://github.com/o/r{suffix}",
            upstream_owner="o",
            upstream_name=f"r{suffix}",
            fork_url=f"https://github.com/me/r{suffix}",
            fork_owner="me",
            fork_name=f"r{suffix}",
            health_verdict=health,
        )
        db.add(repo)
        db.commit()
        return repo.id
    finally:
        db.close()


def test_startup_releases_running_and_old_pending_runs(tmp_env, monkeypatch):
    repo_id = _repo(health="alive")
    now = datetime.now(UTC)
    db = session_scope()
    try:
        running = PipelineRun(
            repo_id=repo_id,
            kind="onboarding",
            status="running",
            created_at=now,
            started_at=now,
        )
        old_pending = PipelineRun(
            repo_id=repo_id,
            kind="rescan",
            status="pending",
            created_at=now - timedelta(hours=3),
        )
        fresh_pending = PipelineRun(
            repo_id=repo_id,
            kind="rescan",
            status="pending",
            created_at=now,
        )
        db.add_all([running, old_pending, fresh_pending])
        db.commit()
        ids = running.id, old_pending.id, fresh_pending.id
    finally:
        db.close()

    monkeypatch.setattr(maintenance.settings, "stale_pending_run_hours", 2)
    result = maintenance.recover_stale_pipeline_runs_sync(startup=True)
    assert result["released"] == 2

    db = session_scope()
    try:
        running, old_pending, fresh_pending = [
            db.query(PipelineRun).filter(PipelineRun.id == run_id).one()
            for run_id in ids
        ]
        assert running.status == "failed"
        assert running.error == "worker_restart_released"
        assert old_pending.status == "failed"
        assert old_pending.error == "stale_pending_run_released"
        assert fresh_pending.status == "pending"
    finally:
        db.close()


def test_maintenance_requeues_incomplete_onboarding(tmp_env, monkeypatch):
    repo_id = _repo()
    monkeypatch.setattr(maintenance.settings, "onboarding_recovery_batch_size", 3)

    with patch.object(
        maintenance,
        "promote_pool_for_user",
        return_value={"promoted": 0, "skipped": 0, "active": 1},
    ), patch.object(maintenance, "enqueue_run", return_value=100) as enqueue, patch.object(
        maintenance,
        "record_pipeline_maintenance",
    ):
        result = maintenance.maintain_working_pool_sync()

    assert result["onboarding_queued"] == 1
    enqueue.assert_called_once_with(
        enqueue.call_args.args[0], repo_id=repo_id, kind="onboarding"
    )


def test_maintenance_rescans_old_repo_without_candidates(tmp_env, monkeypatch):
    repo_id = _repo(health="alive")
    old = datetime.now(UTC) - timedelta(days=2)
    db = session_scope()
    try:
        db.add(PipelineRun(
            repo_id=repo_id,
            kind="onboarding",
            status="succeeded",
            created_at=old,
            started_at=old,
            finished_at=old,
        ))
        db.add(Issue(
            repo_id=repo_id,
            github_number=1,
            title="filtered question",
            body="How do I configure this?",
            labels=["question"],
            github_state="open",
            github_url="https://github.com/o/r/issues/1",
            eligibility_verdict="filtered",
            status="detected",
        ))
        db.commit()
    finally:
        db.close()

    monkeypatch.setattr(maintenance.settings, "repo_rescan_interval_hours", 24)
    monkeypatch.setattr(maintenance.settings, "repo_rescan_batch_size", 2)
    with patch.object(
        maintenance,
        "promote_pool_for_user",
        return_value={"promoted": 0, "skipped": 0, "active": 1},
    ), patch.object(maintenance, "enqueue_run", return_value=101) as enqueue, patch.object(
        maintenance,
        "record_pipeline_maintenance",
    ):
        result = maintenance.maintain_working_pool_sync()

    assert result["onboarding_queued"] == 0
    assert result["rescans_queued"] == 1
    enqueue.assert_called_once_with(
        enqueue.call_args.args[0], repo_id=repo_id, kind="rescan"
    )


def test_maintenance_applies_backpressure_before_promoting(tmp_env, monkeypatch):
    repo_id = _repo(health="alive")
    db = session_scope()
    try:
        for _ in range(12):
            db.add(PipelineRun(repo_id=repo_id, kind="onboarding", status="pending"))
        db.commit()
    finally:
        db.close()

    monkeypatch.setattr(maintenance.settings, "max_concurrent_runs", 3)
    with patch.object(maintenance, "promote_pool_for_user") as promote, patch.object(
        maintenance,
        "enqueue_run",
    ) as enqueue, patch.object(maintenance, "record_pipeline_maintenance"):
        result = maintenance.maintain_working_pool_sync()

    assert result["active_pipeline_backlog"] == 12
    assert result["backlog_limit"] == 12
    promote.assert_not_called()
    enqueue.assert_not_called()


def test_supply_watchdog_forces_a_rescan_when_everything_is_idle(db, tmp_env):
    """Owner directive: the system must never sit idle waiting for a cron."""
    from datetime import UTC, datetime, timedelta

    from app.db.models import PipelineRun, Repository, User
    from app.services import pipeline_maintenance as maintenance

    user = db.query(User).first()
    repo = Repository(
        user_id=user.id,
        upstream_url="https://github.com/o/idle",
        upstream_owner="o",
        upstream_name="idle",
        fork_url="https://github.com/me/idle",
        fork_owner="me",
        fork_name="idle",
    )
    db.add(repo)
    db.flush()
    stale = datetime.now(UTC) - timedelta(hours=6)
    db.add(
        PipelineRun(
            repo_id=repo.id,
            kind="rescan",
            status="succeeded",
            created_at=stale,
            finished_at=stale,
        )
    )
    db.commit()

    result = maintenance._ensure_supply({"scheduled": 0}, already_queued=0)
    assert result["triggered"] is True
    assert repo.id in result["rescans_queued"]

    # and it stays quiet when the sweep already found work
    assert maintenance._ensure_supply({"scheduled": 3})["triggered"] is False
    assert maintenance._ensure_supply({"scheduled": 0}, already_queued=2)["triggered"] is False
    # ...and it does not re-queue a repo it just rescanned (interval floor)
    assert maintenance._ensure_supply({"scheduled": 0}, already_queued=0)["triggered"] is False
