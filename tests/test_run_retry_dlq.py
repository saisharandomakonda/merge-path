"""WP2: transiently failed runs back off and retry; the rest dead-letter."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.db.models import PipelineRun, Repository, User
from app.db.session import session_scope
from app.pipeline.orchestrator import _MAX_RUN_ATTEMPTS, _schedule_retry_or_dead_letter
from app.services import pipeline_maintenance as pm


def _run(db, *, error: str, attempts: int = 0) -> PipelineRun:
    user = db.query(User).first()
    repo = Repository(
        user_id=user.id,
        upstream_url="https://github.com/upstream/dlq",
        upstream_owner="upstream",
        upstream_name="dlq",
        fork_url="https://github.com/operator/dlq",
        fork_owner="operator",
        fork_name="dlq",
    )
    db.add(repo)
    db.flush()
    run = PipelineRun(repo_id=repo.id, kind="onboarding", status="failed", error=error)
    run.attempt_count = attempts
    db.add(run)
    db.flush()
    return run


def test_transient_failure_schedules_backoff(db):
    run = _run(db, error="stage validate exceeded 900s hard timeout")
    _schedule_retry_or_dead_letter(run)
    assert run.attempt_count == 1
    assert run.next_retry_at is not None
    assert not run.dead_lettered


def test_non_transient_failure_dead_letters(db):
    run = _run(db, error="AssertionError: impossible state")
    _schedule_retry_or_dead_letter(run)
    assert run.dead_lettered
    assert run.next_retry_at is None


def test_exhausted_attempts_dead_letter(db):
    run = _run(db, error="connection reset by peer", attempts=_MAX_RUN_ATTEMPTS - 1)
    _schedule_retry_or_dead_letter(run)
    assert run.dead_lettered


def test_sweep_redispatches_due_runs(db, monkeypatch, tmp_env):
    dispatched: list[int] = []
    monkeypatch.setattr("app.pipeline.queue._dispatch", lambda run_id: dispatched.append(run_id))
    s = session_scope()
    try:
        user = s.query(User).first()
        repo = Repository(
            user_id=user.id,
            upstream_url="https://github.com/upstream/sweep",
            upstream_owner="upstream",
            upstream_name="sweep",
            fork_url="https://github.com/operator/sweep",
            fork_owner="operator",
            fork_name="sweep",
        )
        s.add(repo)
        s.flush()
        run = PipelineRun(repo_id=repo.id, kind="onboarding", status="failed", error="timeout")
        run.attempt_count = 1
        run.next_retry_at = datetime.now(UTC) - timedelta(minutes=1)
        s.add(run)
        s.commit()
        run_id = run.id
    finally:
        s.close()

    assert pm.retry_due_failed_runs_sync() == 1
    assert dispatched == [run_id]
    s = session_scope()
    try:
        refreshed = s.query(PipelineRun).filter(PipelineRun.id == run_id).one()
        assert refreshed.status == "pending"
        assert refreshed.next_retry_at is None
    finally:
        s.close()
