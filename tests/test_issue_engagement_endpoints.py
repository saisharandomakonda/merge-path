"""Endpoint tests for the comment-first issue flow: /engage, /fast-track, /retry gate."""

from __future__ import annotations

from app.db.models import Issue, PipelineRun, Repository, User
from app.db.session import session_scope


def _seed_issue(status: str = "detected"):
    s = session_scope()
    try:
        u = s.query(User).first()
        repo = Repository(
            user_id=u.id, upstream_url="https://github.com/o/r",
            upstream_owner="o", upstream_name="r",
            fork_url="https://github.com/me/r", fork_owner="me", fork_name="r",
            health_score=80, health_verdict="alive",
        )
        s.add(repo)
        s.commit()
        s.refresh(repo)
        issue = Issue(
            repo_id=repo.id, github_number=42, title="bug", body="x",
            labels=["bug"], github_state="open",
            github_url="https://github.com/o/r/issues/42",
            score=80, eligibility_verdict="eligible", status=status,
            reproducibility_confidence=0.85,
        )
        s.add(issue)
        s.commit()
        s.refresh(issue)
        return repo.id, issue.id
    finally:
        s.close()


def test_engage_on_detected_issue(client):
    repo_id, issue_id = _seed_issue("detected")
    r = client.post(f"/api/v1/issues/{issue_id}/engage")
    assert r.status_code == 202, r.text
    body = r.json()
    assert body["kind"] == "engagement"
    assert body.get("run_id")
    s = session_scope()
    try:
        run = s.query(PipelineRun).filter(PipelineRun.id == body["run_id"]).first()
        assert run is not None and run.kind == "engagement" and run.issue_id == issue_id
    finally:
        s.close()


def test_engage_rejects_non_detected(client):
    repo_id, issue_id = _seed_issue("commented")
    r = client.post(f"/api/v1/issues/{issue_id}/engage")
    assert r.status_code == 409
    assert r.json()["detail"]["error"] == "issue_not_engageable"


def test_retry_rejected_when_not_engaged(client):
    repo_id, issue_id = _seed_issue("detected")
    r = client.post(f"/api/v1/issues/{issue_id}/retry")
    assert r.status_code == 409
    assert r.json()["detail"]["error"] == "issue_not_engaged"


def test_retry_allowed_when_engaged(client):
    from app.services.mode import set_operating_mode

    repo_id, issue_id = _seed_issue("engaged")
    set_operating_mode("dev")  # fix pipeline requires dev mode
    r = client.post(f"/api/v1/issues/{issue_id}/retry")
    assert r.status_code == 202, r.text
    assert r.json()["kind"] == "issue_fix"


def test_fast_track_engages_and_queues_fix(client):
    from app.services.mode import set_operating_mode

    repo_id, issue_id = _seed_issue("detected")
    set_operating_mode("dev")
    r = client.post(f"/api/v1/issues/{issue_id}/fast-track")
    assert r.status_code == 202, r.text
    body = r.json()
    assert body["kind"] == "issue_fix"
    assert body["issue_status"] == "engaged"
    s = session_scope()
    try:
        i = s.query(Issue).filter(Issue.id == issue_id).first()
        assert i.status == "engaged"
    finally:
        s.close()
