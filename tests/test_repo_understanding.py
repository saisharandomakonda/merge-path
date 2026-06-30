from __future__ import annotations

from datetime import UTC, datetime

from app.db.models import (
    Issue,
    PipelineRun,
    Repository,
    RepositoryHealthSignal,
    RepositoryProfile,
    RepositoryPRPatterns,
    RepositoryScan,
    RepositoryUnderstanding,
)
from app.db.session import session_scope
from app.services import repo_understanding


def _seed_repo() -> tuple[int, int]:
    s = session_scope()
    try:
        user = s.query(__import__("app.db.models", fromlist=["User"]).User).first()
        repo = Repository(
            user_id=user.id,
            upstream_url="https://github.com/org/proj",
            upstream_owner="org",
            upstream_name="proj",
            upstream_default_branch="main",
            fork_url="https://github.com/me/proj",
            fork_owner="me",
            fork_name="proj",
            language="Python",
            stars=100,
            health_score=82,
            health_verdict="alive",
        )
        s.add(repo)
        s.commit()
        s.refresh(repo)
        s.add(PipelineRun(repo_id=repo.id, kind="onboarding", status="running"))
        s.add(
            RepositoryProfile(
                repo_id=repo.id,
                summary="A focused parser library.",
                install_commands=["pip install -e ."],
                test_commands=["pytest -x"],
                lint_commands=["ruff check ."],
                build_commands=[],
                run_commands=[],
                prerequisites=["Python 3.11"],
                tech_stack=["python"],
                primary_language="python",
                contributing_rules="Run tests before PRs.",
            )
        )
        s.add(
            RepositoryScan(
                repo_id=repo.id,
                total_files=12,
                entrypoints=["src/proj/__init__.py"],
                source_dirs=["src"],
                test_files=["tests/test_parser.py"],
                config_files=["pyproject.toml"],
            )
        )
        s.add(
            RepositoryPRPatterns(
                repo_id=repo.id,
                sample_size=10,
                avg_files_changed=2.0,
                avg_loc_changed=30.0,
                pct_with_tests=0.8,
                pct_with_docs=0.1,
                common_labels=["bug"],
                title_pattern="plain",
                test_required=True,
                docs_required=False,
            )
        )
        s.add(
            RepositoryHealthSignal(
                repo_id=repo.id,
                last_commit_at=datetime.now(UTC),
                merged_pr_count_30d=7,
                median_review_hours=12.0,
                ci_pass_rate=0.9,
                external_merge_rate=0.4,
                alive_score=82,
            )
        )
        s.add(
            Issue(
                repo_id=repo.id,
                github_number=5,
                title="Parser crashes on empty input",
                body="Steps to reproduce...",
                labels=["bug"],
                github_state="open",
                score=85,
                eligibility_verdict="eligible",
                status="detected",
            )
        )
        s.commit()
        run = s.query(PipelineRun).filter(PipelineRun.repo_id == repo.id).first()
        return repo.id, run.id
    finally:
        s.close()


def test_repo_understanding_builds_structured_payload(tmp_env, monkeypatch):
    repo_id, run_id = _seed_repo()

    def fake_get_file(self, full_name, path):
        if path == "CONTRIBUTING.md":
            return "Run tests and keep PRs focused."
        if path == "LICENSE":
            return "MIT"
        return None

    monkeypatch.setattr("app.services.github_client.GitHubClient.get_file", fake_get_file)

    repo_understanding.build(repo_id, run_id)

    s = session_scope()
    try:
        row = (
            s.query(RepositoryUnderstanding)
            .filter(RepositoryUnderstanding.repo_id == repo_id)
            .first()
        )
        assert row is not None
        assert row.structured["identity"]["full_name"] == "org/proj"
        assert row.structured["commands"]["test"] == ["pytest -x"]
        assert row.structured["issue_landscape"]["total_detected"] == 1
        assert "CONTRIBUTING.md" in row.structured["contribution_policy"]["files_present"]
        assert "# Repo Understanding: org/proj" in row.markdown_summary
    finally:
        s.close()


def test_repo_understanding_endpoint_returns_payload(client, monkeypatch):
    repo_id, run_id = _seed_repo()

    def fake_get_file(self, full_name, path):
        if path == "CONTRIBUTING.md":
            return "Run tests and keep PRs focused."
        return None

    monkeypatch.setattr("app.services.github_client.GitHubClient.get_file", fake_get_file)
    repo_understanding.build(repo_id, run_id)

    response = client.get(f"/api/v1/repos/{repo_id}/understanding")

    assert response.status_code == 200
    payload = response.json()
    assert payload["structured"]["identity"]["full_name"] == "org/proj"
    assert payload["markdown_summary"].startswith("# Repo Understanding: org/proj")
    assert payload["confidence"] is not None
