"""WP3: pending open_pr obligations become contribution runs exactly once."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.db.models import (
    FollowThroughTask,
    Issue,
    ObservedEvent,
    PipelineRun,
    Repository,
    User,
)
from app.services.follow_through_promoter import promote_pending_follow_through


@pytest.fixture(autouse=True)
def _no_dispatch(monkeypatch):
    """The sweep is under test, not the pipeline; keep runs queued."""
    monkeypatch.setattr("app.pipeline.queue._dispatch", lambda run_id: None)


def _invitation(db, *, name: str = "invite") -> FollowThroughTask:
    user = db.query(User).first()
    repo = Repository(
        user_id=user.id,
        upstream_url=f"https://github.com/upstream/{name}",
        upstream_owner="upstream",
        upstream_name=name,
        fork_url=f"https://github.com/operator/{name}",
        fork_owner="operator",
        fork_name=name,
    )
    db.add(repo)
    db.flush()
    issue = Issue(
        repo_id=repo.id,
        github_number=7,
        title="maintainer invited a PR",
        github_state="open",
        github_url=f"https://github.com/upstream/{name}/issues/7",
    )
    db.add(issue)
    db.flush()
    event = ObservedEvent(
        source="github",
        event_type="issue_comment",
        external_id=f"evt-{name}",
        subject_external_id=f"upstream/{name}#7",
        repo_id=repo.id,
        issue_id=issue.id,
        raw_payload_redacted={"body": "PR welcome"},
        payload_hash="h" * 64,
        occurred_at=datetime.now(UTC) - timedelta(hours=1),
    )
    db.add(event)
    db.flush()
    task = FollowThroughTask(
        source_event_id=event.id,
        repo_id=repo.id,
        issue_id=issue.id,
        action_type="open_pr",
        status="pending",
        reason_codes=["github_comment:invited"],
        due_at=datetime.now(UTC) + timedelta(hours=24),
    )
    db.add(task)
    db.flush()
    return task


def test_pending_invitation_enqueues_contribution_run(db):
    task = _invitation(db)
    result = promote_pending_follow_through(db)
    assert result["promoted"] == 1
    run = db.query(PipelineRun).filter(PipelineRun.issue_id == task.issue_id).one()
    assert run.kind == "contribution"
    assert run.status == "pending"


def test_promotion_is_idempotent_while_run_is_active(db):
    _invitation(db, name="idem")
    first = promote_pending_follow_through(db)
    second = promote_pending_follow_through(db)
    assert first["promoted"] == 1
    assert second["promoted"] == 0
    assert second["skipped"] >= 1
    assert db.query(PipelineRun).filter(PipelineRun.kind == "contribution").count() == 1


def test_escalated_obligations_are_counted(db):
    task = _invitation(db, name="late")
    task.status = "escalated"
    db.flush()
    result = promote_pending_follow_through(db)
    # escalated invitations still promote (better late than silent) and are surfaced
    assert result["promoted"] == 1
    assert result["escalated_open"] >= 1


def test_reply_to_review_promotes_an_engagement_run(db):
    """G2 PR shepherd: a review comment awaiting our reply spawns the reply pipeline."""
    task = _invitation(db, name="shepherd")
    task.action_type = "reply_to_review"
    db.flush()
    result = promote_pending_follow_through(db)
    assert result["promoted"] == 1
    run = db.query(PipelineRun).filter(PipelineRun.issue_id == task.issue_id).one()
    assert run.kind == "engagement"


def test_reply_to_review_not_duplicated_while_run_active(db):
    task = _invitation(db, name="shepherd2")
    task.action_type = "reply_to_review"
    db.flush()
    assert promote_pending_follow_through(db)["promoted"] == 1
    assert promote_pending_follow_through(db)["promoted"] == 0
