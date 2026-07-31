"""M4 outcome observer, immutable fact history, and follow-through coverage."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.db.models import (
    FollowThroughTask,
    Issue,
    IssueComment,
    ObservedEvent,
    OutcomeLabel,
    PullRequest,
    Repository,
    User,
)
from app.services.outcome_observer import (
    build_outcome_dashboard,
    observe_repository_outcomes,
    reconcile_follow_through_tasks,
    record_observed_event,
)


class ReadOnlyGitHub:
    """Small read-only GitHub fixture; mutation methods intentionally do not exist."""

    def __init__(self, comments: dict[int, list[dict]], now: datetime) -> None:
        self.comments = comments
        self.now = now
        self.read_calls: list[str] = []

    def list_issue_comments(self, _full: str, number: int) -> list[dict]:
        self.read_calls.append(f"issue:{number}")
        return self.comments.get(number, [])

    def get_pull(self, _full: str, number: int) -> dict:
        self.read_calls.append(f"pull:{number}")
        return {
            "number": number,
            "html_url": f"https://github.com/acme/outcomes/pull/{number}",
            "state": "open",
            "merged": False,
            "updated_at": self.now.isoformat(),
            "labels": [{"name": "bug"}],
            "requested_reviewers": [{"login": "maintainer"}],
        }

    def list_pull_comments(self, _full: str, number: int) -> list[dict]:
        self.read_calls.append(f"pull-comments:{number}")
        return []

    def list_pull_reviews(self, _full: str, number: int) -> list[dict]:
        self.read_calls.append(f"reviews:{number}")
        return [
            {
                "id": 90_000 + number,
                "html_url": f"https://github.com/acme/outcomes/pull/{number}#review",
                "state": "CHANGES_REQUESTED",
                "body": "Please add a focused regression test.",
                "submitted_at": self.now.isoformat(),
                "user": {"login": "maintainer", "type": "User"},
            }
        ]

    def list_workflow_runs(self, _full: str, *, count: int) -> list[dict]:
        self.read_calls.append(f"ci:{count}")
        return [
            {"id": 7001, "name": "test", "conclusion": "success", "updated_at": self.now.isoformat()},
            {"id": 7002, "name": "lint", "conclusion": "failure", "updated_at": self.now.isoformat()},
        ]


def _seed_repo(db, *, now: datetime) -> tuple[User, Repository, Issue, Issue, PullRequest]:
    user = db.query(User).first()
    assert user is not None
    user.github_username = "mergepath-bot"
    repo = Repository(
        user_id=user.id,
        upstream_url="https://github.com/acme/outcomes",
        upstream_owner="acme",
        upstream_name="outcomes",
        fork_url="https://github.com/operator/outcomes",
        fork_owner="operator",
        fork_name="outcomes",
    )
    db.add(repo)
    db.flush()
    overdue_issue = Issue(repo_id=repo.id, github_number=11, title="Needs a small fix", github_state="open")
    fulfilled_issue = Issue(repo_id=repo.id, github_number=12, title="Ready for a PR", github_state="open")
    db.add_all([overdue_issue, fulfilled_issue])
    db.flush()
    db.add(
        IssueComment(
            issue_id=overdue_issue.id,
            kind="first_contact",
            status="posted",
            posted_at=now - timedelta(days=3),
        )
    )
    db.add(
        IssueComment(
            issue_id=fulfilled_issue.id,
            kind="first_contact",
            status="posted",
            posted_at=now - timedelta(hours=3),
        )
    )
    pr = PullRequest(
        repo_id=repo.id,
        issue_id=fulfilled_issue.id,
        upstream_pr_number=88,
        upstream_url="https://github.com/acme/outcomes/pull/88",
        status="open",
        opened_at=now - timedelta(hours=1),
    )
    db.add(pr)
    db.flush()
    return user, repo, overdue_issue, fulfilled_issue, pr


def _github_comment(comment_id: int, body: str, when: datetime, *, bot: bool = False) -> dict:
    return {
        "id": comment_id,
        "html_url": f"https://github.com/acme/outcomes/issues/11#issuecomment-{comment_id}",
        "body": body,
        "created_at": when.isoformat(),
        "updated_at": when.isoformat(),
        "author_association": "NONE" if bot else "MEMBER",
        "user": {"login": "ci[bot]" if bot else "maintainer", "type": "Bot" if bot else "User"},
    }


def test_observer_records_immutable_facts_labels_and_follow_through(db):
    now = datetime.now(UTC)
    user, repo, overdue_issue, fulfilled_issue, _pr = _seed_repo(db, now=now)
    github = ReadOnlyGitHub(
        {
            overdue_issue.github_number: [
                _github_comment(101, "Please send a PR for this.", now - timedelta(days=2)),
                _github_comment(102, "Automated status update", now - timedelta(days=2), bot=True),
            ],
            fulfilled_issue.github_number: [
                _github_comment(201, "Please send a PR.", now - timedelta(hours=2)),
            ],
        },
        now,
    )

    result = observe_repository_outcomes(db, repo=repo, user=user, github=github)  # type: ignore[arg-type]
    task_counts = reconcile_follow_through_tasks(db, now=now)
    db.commit()

    assert result["failed"] == 0
    assert result["events"] >= 8
    assert "issue:11" in github.read_calls and "reviews:88" in github.read_calls
    assert db.query(ObservedEvent).filter(ObservedEvent.event_type == "ci_run").count() == 2
    assert db.query(OutcomeLabel).filter(OutcomeLabel.label == "ci_failed").count() == 1
    assert db.query(OutcomeLabel).filter(OutcomeLabel.label == "changes_requested").count() == 1
    assert db.query(OutcomeLabel).filter(OutcomeLabel.label == "bot").count() == 1

    tasks = db.query(FollowThroughTask).order_by(FollowThroughTask.id.asc()).all()
    by_issue = {task.issue_id: task for task in tasks if task.action_type == "open_pr"}
    assert by_issue[overdue_issue.id].status == "escalated"
    assert by_issue[fulfilled_issue.id].status == "fulfilled"
    assert task_counts["escalated"] >= 1

    dashboard = build_outcome_dashboard(db, user_id=user.id, days=30)
    assert dashboard["observation"]["ci_passed"] == 1
    assert dashboard["observation"]["ci_failed"] == 1
    assert dashboard["observation"]["changes_requested"] == 1
    assert dashboard["observation"]["current_facts"] == (
        db.query(ObservedEvent).filter(ObservedEvent.repo_id == repo.id, ObservedEvent.is_current.is_(True)).count()
    )
    assert dashboard["follow_through"]["escalated"] >= 1
    assert any(row["evidence_url"] for row in dashboard["recent_facts"])


def test_edited_and_deleted_github_facts_keep_history_and_current_semantics(db):
    now = datetime.now(UTC)
    _user, repo, issue, _fulfilled_issue, _pr = _seed_repo(db, now=now)
    first = record_observed_event(
        db,
        source="github",
        event_type="issue_comment",
        subject_external_id="issue-comment:401",
        raw_payload={"html_url": "https://github.com/acme/outcomes/issues/11#issuecomment-401", "body_excerpt": "original"},
        occurred_at=now - timedelta(hours=2),
        repo_id=repo.id,
        issue_id=issue.id,
    )
    replacement = record_observed_event(
        db,
        source="github",
        event_type="issue_comment",
        subject_external_id="issue-comment:401",
        raw_payload={"html_url": "https://github.com/acme/outcomes/issues/11#issuecomment-401", "body_excerpt": "edited"},
        occurred_at=now - timedelta(hours=1),
        repo_id=repo.id,
        issue_id=issue.id,
    )
    db.commit()

    assert first.id != replacement.id
    assert first.raw_payload_redacted["body_excerpt"] == "original"
    assert first.is_current is False
    assert replacement.is_current is True

    first.raw_payload_redacted = {"body_excerpt": "rewritten"}
    with pytest.raises(RuntimeError, match="append-only"):
        db.flush()
    db.rollback()

    replacement = db.get(ObservedEvent, replacement.id)
    assert replacement is not None
    replacement.is_current = False
    replacement.last_seen_at = now
    db.commit()
    assert db.get(ObservedEvent, replacement.id).raw_payload_redacted["body_excerpt"] == "edited"


def test_generic_invitation_without_our_prior_contact_never_creates_a_task(db):
    """Threads we never acted on are skipped entirely (API quota: observing
    every indexed issue at 30 volume-mode repos exhausted the REST budget on
    2026-07-31). No observation and, above all, no follow-through task."""
    now = datetime.now(UTC)
    user, repo, overdue_issue, _fulfilled_issue, _pr = _seed_repo(db, now=now)
    db.query(IssueComment).filter(IssueComment.issue_id == overdue_issue.id).delete()
    github = ReadOnlyGitHub(
        {overdue_issue.github_number: [_github_comment(301, "Please send a PR.", now)]},
        now,
    )

    observe_repository_outcomes(db, repo=repo, user=user, github=github)  # type: ignore[arg-type]

    observed = (
        db.query(ObservedEvent)
        .filter(ObservedEvent.subject_external_id == "issue-comment:301")
        .first()
    )
    assert observed is None
    assert db.query(FollowThroughTask).filter(FollowThroughTask.issue_id == overdue_issue.id).count() == 0


def test_outcomes_endpoint_exposes_real_empty_state_without_mock_data(client):
    response = client.get("/api/v1/outcomes?days=30")

    assert response.status_code == 200
    body = response.json()
    assert body["observation"]["current_facts"] == 0
    assert body["observation"]["reviews_approved"] == 0
    assert body["observation"]["changes_requested"] == 0
    assert body["follow_through"]["items"] == []
