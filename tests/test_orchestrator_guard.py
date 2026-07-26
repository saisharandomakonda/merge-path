"""Orchestrator: terminal-status guard.

Once a pipeline run reaches a terminal state (succeeded / failed /
abandoned / cancelled), re-invoking ``run_pipeline_sync(run_id)`` must NOT
re-execute the pipeline. Before this guard, stale ARQ jobs that survived
across worker reboots caused the same onboarding to run 100+ times on the
same row, draining CPU + cloning the same repo over and over.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app.db.models import LogEvent, PipelineRun, Repository, User
from app.db.session import session_scope
from app.pipeline.orchestrator import run_pipeline_sync


def _seed_terminal_run(status: str) -> int:
    s = session_scope()
    try:
        u = s.query(User).first()
        repo = Repository(
            user_id=u.id, upstream_url="https://github.com/o/r",
            upstream_owner="o", upstream_name="r",
            fork_url="https://github.com/me/r", fork_owner="me", fork_name="r",
        )
        s.add(repo)
        s.commit()
        s.refresh(repo)
        run = PipelineRun(
            repo_id=repo.id, kind="onboarding", status=status,
            stage="done", started_at=datetime.now(timezone.utc),
            finished_at=datetime.now(timezone.utc),
        )
        s.add(run)
        s.commit()
        s.refresh(run)
        return run.id
    finally:
        s.close()


def _count_log_events(run_id: int) -> int:
    s = session_scope()
    try:
        return s.query(LogEvent).filter(LogEvent.run_id == run_id).count()
    finally:
        s.close()


def test_succeeded_run_is_not_re_executed(tmp_env):
    run_id = _seed_terminal_run("succeeded")
    before = _count_log_events(run_id)
    run_pipeline_sync(run_id)
    after = _count_log_events(run_id)
    # No new log_events emitted means the pipeline body didn't execute.
    assert after == before


def test_failed_run_is_not_re_executed(tmp_env):
    run_id = _seed_terminal_run("failed")
    before = _count_log_events(run_id)
    run_pipeline_sync(run_id)
    after = _count_log_events(run_id)
    assert after == before


def test_abandoned_run_is_not_re_executed(tmp_env):
    run_id = _seed_terminal_run("abandoned")
    before = _count_log_events(run_id)
    run_pipeline_sync(run_id)
    after = _count_log_events(run_id)
    assert after == before


def test_cancelled_run_is_not_re_executed(tmp_env):
    run_id = _seed_terminal_run("cancelled")
    before = _count_log_events(run_id)
    run_pipeline_sync(run_id)
    after = _count_log_events(run_id)
    assert after == before


def test_terminal_run_status_preserved(tmp_env):
    """The guard returns early without overwriting status."""
    run_id = _seed_terminal_run("succeeded")
    run_pipeline_sync(run_id)
    s = session_scope()
    try:
        run = s.query(PipelineRun).filter(PipelineRun.id == run_id).first()
        assert run.status == "succeeded"
    finally:
        s.close()


def test_stage_hard_timeout_kills_hung_stage(monkeypatch):
    """WP2: a stage that hangs past its wall-clock limit raises StageTimeoutError."""
    import time

    from app.pipeline import orchestrator as orch

    monkeypatch.setitem(orch.STAGE_TIMEOUTS_SECONDS, "reproduce", 1)
    monkeypatch.setattr(orch, "_CANCEL_POLL_SECONDS", 0.2)
    monkeypatch.setattr(orch, "_check_cancel", lambda run_id: None)
    with pytest.raises(orch.StageTimeoutError):
        orch._run_stage_with_timeout(1, "reproduce", lambda: time.sleep(30))


def test_cancel_is_honored_mid_stage(monkeypatch):
    """WP2: Stop pressed during a long stage interrupts at the next poll point."""
    import time

    from app.pipeline import orchestrator as orch

    monkeypatch.setitem(orch.STAGE_TIMEOUTS_SECONDS, "validate", 60)
    monkeypatch.setattr(orch, "_CANCEL_POLL_SECONDS", 0.2)

    def _cancel_now(run_id):
        raise orch._Cancelled()

    monkeypatch.setattr(orch, "_check_cancel", _cancel_now)
    start = time.monotonic()
    with pytest.raises(orch._Cancelled):
        orch._run_stage_with_timeout(1, "validate", lambda: time.sleep(30))
    assert time.monotonic() - start < 5
