from __future__ import annotations

from app.config import settings
from app.db.models import Issue, IssueInvestigation, PipelineRun, Repository, RepositoryUnderstanding, User
from app.db.session import session_scope
from app.services import issue_investigation


def _seed(
    *,
    title="Parser crashes",
    body=None,
    labels=None,
    confidence=0.85,
    create_files=True,
    verified_reproduction=True,
):
    s = session_scope()
    try:
        user = s.query(User).first()
        repo = Repository(
            user_id=user.id,
            upstream_url="https://github.com/demoorg/demo",
            upstream_owner="demoorg",
            upstream_name="demo",
            fork_url="https://github.com/me/demo",
            fork_owner="me",
            fork_name="demo",
        )
        s.add(repo)
        s.commit()
        s.refresh(repo)
        if create_files:
            repo_dir = settings.repos_dir / str(repo.id)
            repo_dir.mkdir(parents=True, exist_ok=True)
            (repo_dir / "parser.py").write_text(
                "def parse(value):\n    return value[0]\n",
                encoding="utf-8",
            )
        s.add(
            RepositoryUnderstanding(
                repo_id=repo.id,
                structured={
                    "identity": {"full_name": "demoorg/demo"},
                    "commands": {"test": ["pytest -x"]},
                    "risk_flags": [],
                },
                markdown_summary="# Repo Understanding: demoorg/demo\n",
                confidence=0.8,
            )
        )
        issue = Issue(
            repo_id=repo.id,
            github_number=7,
            title=title,
            body=body
            or (
                "Steps to reproduce: call parse('') with an empty string. "
                "Expected a clean empty result. Actual behavior is an IndexError from parser."
            ),
            labels=labels or ["bug"],
            github_state="open",
            github_url="https://github.com/demoorg/demo/issues/7",
            score=80,
            eligibility_verdict="eligible",
            status="reproduced",
            reproducibility_confidence=confidence,
            repro_checks={
                "file_hint": "parser.py:parse",
                "source": "targeted_reproduction",
                "verified_reproduction": verified_reproduction,
            },
        )
        s.add(issue)
        s.commit()
        s.refresh(issue)
        run = PipelineRun(repo_id=repo.id, issue_id=issue.id, kind="engagement", status="running")
        s.add(run)
        s.commit()
        s.refresh(run)
        return repo.id, issue.id, run.id
    finally:
        s.close()


def _gh_issue(**overrides):
    data = {"state": "open", "locked": False, "assignees": [], "labels": [{"name": "bug"}]}
    data.update(overrides)
    return data


def test_issue_investigation_allows_comment(tmp_env, monkeypatch):
    repo_id, issue_id, run_id = _seed()
    monkeypatch.setattr(
        "app.services.github_client.GitHubClient.get_issue",
        lambda self, full_name, number: _gh_issue(),
    )
    monkeypatch.setattr(
        "app.services.github_client.GitHubClient.list_issue_comments",
        lambda self, full_name, number: [],
    )

    ok = issue_investigation.build(repo_id, issue_id, run_id=run_id)

    assert ok is True
    s = session_scope()
    try:
        row = s.query(IssueInvestigation).filter(IssueInvestigation.issue_id == issue_id).first()
        assert row is not None
        assert row.decision == "comment"
        assert row.decision_reason == "enough_evidence_for_first_contact"
        assert row.structured["evidence"]["candidate_files"][0]["path"] == "parser.py"
    finally:
        s.close()


def test_issue_investigation_skips_assigned_issue(tmp_env, monkeypatch):
    repo_id, issue_id, run_id = _seed()
    monkeypatch.setattr(
        "app.services.github_client.GitHubClient.get_issue",
        lambda self, full_name, number: _gh_issue(assignees=[{"login": "someone"}]),
    )
    monkeypatch.setattr(
        "app.services.github_client.GitHubClient.list_issue_comments",
        lambda self, full_name, number: [],
    )

    ok = issue_investigation.build(repo_id, issue_id, run_id=run_id)

    assert ok is False
    s = session_scope()
    try:
        row = s.query(IssueInvestigation).filter(IssueInvestigation.issue_id == issue_id).first()
        assert row.decision == "skip"
        assert row.decision_reason == "issue_assigned"
    finally:
        s.close()


def test_issue_investigation_endpoint(client, monkeypatch):
    repo_id, issue_id, run_id = _seed()
    monkeypatch.setattr(
        "app.services.github_client.GitHubClient.get_issue",
        lambda self, full_name, number: _gh_issue(),
    )
    monkeypatch.setattr(
        "app.services.github_client.GitHubClient.list_issue_comments",
        lambda self, full_name, number: [],
    )
    issue_investigation.build(repo_id, issue_id, run_id=run_id)

    response = client.get(f"/api/v1/issues/{issue_id}/investigations")

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 1
    assert body["items"][0]["decision"] == "comment"


def test_issue_investigation_keeps_weak_unverified_analysis_private(tmp_env, monkeypatch):
    repo_id, issue_id, run_id = _seed(create_files=False, verified_reproduction=False)
    monkeypatch.setattr(
        "app.services.github_client.GitHubClient.get_issue",
        lambda self, full_name, number: _gh_issue(),
    )
    monkeypatch.setattr(
        "app.services.github_client.GitHubClient.list_issue_comments",
        lambda self, full_name, number: [],
    )
    monkeypatch.setattr(
        "app.services.issue_evidence._ensure_local_repo",
        lambda repo, run_id: (None, {"available": False, "reason": "test_no_repo"}),
    )
    monkeypatch.setattr(
        "app.services.github_client.GitHubClient.get_file",
        lambda self, full_name, path: None,
    )

    # Volume mode (default): partial evidence becomes an honest comment path.
    ok = issue_investigation.build(repo_id, issue_id, run_id=run_id)

    assert ok is True
    s = session_scope()
    try:
        row = s.query(IssueInvestigation).filter(IssueInvestigation.issue_id == issue_id).first()
        assert row.decision == "comment"
        assert row.decision_reason == "partial_evidence_report"
        assert row.structured["public_comment_gate"]["allowed"] is False
    finally:
        s.close()


def test_weak_unverified_analysis_stays_private_outside_volume_mode(tmp_env, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "volume_mode", False)
    repo_id, issue_id, run_id = _seed(create_files=False, verified_reproduction=False)
    monkeypatch.setattr(
        "app.services.github_client.GitHubClient.get_issue",
        lambda self, full_name, number: _gh_issue(),
    )
    monkeypatch.setattr(
        "app.services.github_client.GitHubClient.list_issue_comments",
        lambda self, full_name, number: [],
    )
    monkeypatch.setattr(
        "app.services.issue_evidence._ensure_local_repo",
        lambda repo, run_id: (None, {"available": False, "reason": "test_no_repo"}),
    )
    monkeypatch.setattr(
        "app.services.github_client.GitHubClient.get_file",
        lambda self, full_name, path: None,
    )

    ok = issue_investigation.build(repo_id, issue_id, run_id=run_id)

    assert ok is False
    s = session_scope()
    try:
        row = s.query(IssueInvestigation).filter(IssueInvestigation.issue_id == issue_id).first()
        assert row.decision == "skip"
        assert row.decision_reason == "no_verified_public_value"
    finally:
        s.close()
