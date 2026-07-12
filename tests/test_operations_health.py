"""Operational dashboard health tests."""

from __future__ import annotations

from datetime import UTC, datetime

from app.db.models import Issue, IssueComment, Repository, User
from app.db.session import session_scope
from app.services.operations_health import (
    record_engagement_sweep,
    record_worker_heartbeat_sync,
)


def test_operations_health_is_critical_without_worker_heartbeat(client):
    response = client.get("/api/v1/operations/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "critical"
    assert body["worker"]["healthy"] is False


def test_operations_health_reports_moving_engagement_flow(client):
    db = session_scope()
    try:
        user = db.query(User).first()
        repo = Repository(
            user_id=user.id,
            upstream_url="https://github.com/o/r",
            upstream_owner="o",
            upstream_name="r",
            fork_url="https://github.com/me/r",
            fork_owner="me",
            fork_name="r",
            health_verdict="alive",
        )
        db.add(repo)
        db.commit()
        issue = Issue(
            repo_id=repo.id,
            github_number=1,
            title="Crash with missing config",
            body="Steps to reproduce: run with a missing config. Actual: ValueError.",
            labels=["bug"],
            github_state="open",
            github_url="https://github.com/o/r/issues/1",
            score=80,
            eligibility_verdict="eligible",
            status="detected",
        )
        db.add(issue)
        db.commit()
        db.add(IssueComment(
            issue_id=issue.id,
            kind="first_contact",
            status="posted",
            posted_text="Reproduced with a missing config.",
            posted_url="https://github.com/o/r/issues/1#issuecomment-1",
            github_comment_id=1,
            posted_at=datetime.now(UTC),
        ))
        db.commit()
    finally:
        db.close()

    record_worker_heartbeat_sync()
    record_engagement_sweep({"checked": 1, "queued": 1, "blocked_reasons": {}})

    response = client.get("/api/v1/operations/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "healthy"
    assert body["worker"]["healthy"] is True
    assert body["repositories"]["ready"] == 1
    assert body["engagement"]["usable_candidates"] == 1
    assert body["engagement"]["comments_last_24h"] == 1
    assert body["engagement"]["last_sweep"]["result"]["queued"] == 1
