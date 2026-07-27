"""G1: the system picks its own contribution targets, within strict caps."""

from __future__ import annotations

import pytest

from app.config import settings
from app.db.models import Issue, PipelineRun, PullRequest, Repository, User
from app.services.contribution_scheduler import schedule_contributions


@pytest.fixture(autouse=True)
def _no_dispatch(monkeypatch):
    monkeypatch.setattr("app.pipeline.queue._dispatch", lambda run_id: None)


def _repo_with_issue(db, name, *, score=80.0, verdict="eligible", status="detected",
                     state="open", paused=False):
    user = db.query(User).first()
    repo = Repository(
        user_id=user.id,
        upstream_url=f"https://github.com/u/{name}",
        upstream_owner="u", upstream_name=name,
        fork_url=f"https://github.com/o/{name}",
        fork_owner="o", fork_name=name,
        paused=paused,
    )
    db.add(repo)
    db.flush()
    issue = Issue(
        repo_id=repo.id, github_number=1, title=name, github_state=state,
        github_url=f"https://github.com/u/{name}/issues/1",
        eligibility_verdict=verdict, status=status, score=score,
    )
    db.add(issue)
    db.flush()
    return repo, issue


def test_eligible_issue_gets_scheduled(db):
    repo, issue = _repo_with_issue(db, "auto1")
    result = schedule_contributions(db)
    assert result["scheduled"] == 1
    run = db.query(PipelineRun).one()
    assert run.kind == "contribution" and run.issue_id == issue.id


def test_round_robin_one_run_per_repo_per_sweep(db):
    _repo_with_issue(db, "rr1")
    _repo_with_issue(db, "rr2")
    result = schedule_contributions(db)
    assert result["scheduled"] == 2
    repos_hit = {r.repo_id for r in db.query(PipelineRun).all()}
    assert len(repos_hit) == 2


def test_global_budget_is_respected(db, monkeypatch):
    monkeypatch.setattr(settings, "max_inflight_contributions", 1)
    _repo_with_issue(db, "b1")
    _repo_with_issue(db, "b2")
    assert schedule_contributions(db)["scheduled"] == 1
    assert schedule_contributions(db)["scheduled"] == 0  # budget consumed


def test_busy_issue_and_paused_repo_are_skipped(db):
    repo, issue = _repo_with_issue(db, "busy")
    db.add(PipelineRun(repo_id=repo.id, issue_id=issue.id, kind="contribution", status="running"))
    _repo_with_issue(db, "asleep", paused=True)
    db.flush()
    assert schedule_contributions(db)["scheduled"] == 0


def test_issue_with_opened_pr_is_never_rescheduled(db):
    from datetime import UTC, datetime

    repo, issue = _repo_with_issue(db, "shipped")
    db.add(PullRequest(repo_id=repo.id, issue_id=issue.id, status="open",
                       opened_at=datetime.now(UTC)))
    db.flush()
    assert schedule_contributions(db)["scheduled"] == 0


def test_ineligible_or_closed_issues_ignored(db):
    _repo_with_issue(db, "inel", verdict="filtered")
    _repo_with_issue(db, "closed", state="closed")
    _repo_with_issue(db, "already", status="proposal_ready")
    assert schedule_contributions(db)["scheduled"] == 0
